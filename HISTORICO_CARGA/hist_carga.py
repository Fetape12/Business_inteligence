import io
import zipfile
from datetime import datetime
import warnings

import pandas as pd
import requests
from sqlalchemy import create_engine, text, types as satypes

warnings.simplefilter("ignore", UserWarning)

# ================== CONFIG ================== #
# Conexão Azure SQL
USER_DATABASE = "dbmasteruser"
PASS_DATABASE = "=-k]d<xyGQQZl08C_PSLPw+ZQVl|*.]4"
HOST_DATABASE = "urca-ti.database.windows.net"
PORT = "1433"
DATABASE_NAME = "urca"

CONNECTION_STRING_URCA = (
    f"mssql+pyodbc://{USER_DATABASE}:{PASS_DATABASE}"
    f"@{HOST_DATABASE}:{PORT}/{DATABASE_NAME}?driver=ODBC+Driver+17+for+SQL+Server"
)

SCHEMA = "urca"
TABLE = "historico_carga"
CHUNKSIZE = 10_000

# Toggle: rodar a etapa de seed via ONS (depois da primeira carga, pode pôr False)
RUN_SEED_FROM_WEB = True

# Mapeamentos
SUBSISTEMA_MAP_STR2ID = {"N": 4, "NE": 3, "S": 2, "SE": 1}
ID_TO_NOM_IPDO = {1: "SE", 2: "S", 3: "NE", 4: "N"}
TOTAL_ID = 5
TOTAL_NOM = "SIN"

DTYPES_SQL = {
    "id_subsistema": satypes.Integer(),
    "nom_subsistema": satypes.NVARCHAR(length=100),
    "din_instante": satypes.DateTime(),
    "val_cargaenergiamwmed": satypes.DECIMAL(18, 3),
}

# CKAN API (ONS)
CKAN_PACKAGE_SHOW = "https://dados.ons.org.br/api/3/action/package_show?id=carga-mensal"


# ================== HELPERS ================== #
def parse_decimal_br(x):
    """Converte '1.234,56' → 1234.56; mantém números se já forem numéricos."""
    if pd.isna(x):
        return None
    if isinstance(x, (int, float)):
        return float(x)
    s = str(x).strip()
    if not s:
        return None
    s = s.replace(".", "").replace(",", ".")
    try:
        return float(s)
    except Exception:
        return None


def month_end(ts: pd.Timestamp) -> pd.Timestamp:
    """Último dia do mês (00:00:00)."""
    return (pd.Timestamp(ts).to_period("M").to_timestamp("M")).normalize()


def next_month(ts: pd.Timestamp) -> pd.Timestamp:
    """Primeiro dia do mês seguinte (00:00:00)."""
    return (pd.Timestamp(ts) + pd.offsets.MonthBegin(1)).normalize()


def add_total_row(df: pd.DataFrame) -> pd.DataFrame:
    """
    Recebe DF com colunas:
      ['id_subsistema', 'nom_subsistema', 'din_instante', 'val_cargaenergiamwmed']
    Retorna DF concatenando o id_subsistema TOTAL_ID (soma por mês dos 4).
    """
    total = (
        df.groupby("din_instante", as_index=False)["val_cargaenergiamwmed"]
          .sum()
          .assign(id_subsistema=TOTAL_ID, nom_subsistema=TOTAL_NOM)
          .loc[:, ["id_subsistema", "nom_subsistema", "din_instante", "val_cargaenergiamwmed"]]
    )
    return (
        pd.concat([df, total], ignore_index=True)
          .sort_values(["din_instante", "id_subsistema"])
          .reset_index(drop=True)
    )


# ================== COLETA VIA API CKAN (ONS) ================== #
def get_resource_url_from_ckan() -> str:
    """
    Usa a API CKAN para obter a lista de resources do dataset 'carga-mensal'
    e seleciona um link priorizando XLSX > CSV > ZIP.
    """
    r = requests.get(CKAN_PACKAGE_SHOW, timeout=60)
    r.raise_for_status()
    data = r.json()
    if not data.get("success"):
        raise RuntimeError("API CKAN retornou 'success=False'.")

    resources = data["result"].get("resources", [])
    if not resources:
        raise RuntimeError("Nenhum resource encontrado na API CKAN para 'carga-mensal'.")

    # Prioridade por formato/extensão
    def score(res):
        url = (res.get("url") or "").lower()
        fmt = (res.get("format") or "").lower()
        # define prioridade
        if url.endswith((".xlsx", ".xls")) or fmt in ("xlsx", "xls", "excel"):
            return 0
        if url.endswith(".csv") or fmt == "csv":
            return 1
        if url.endswith(".zip") or fmt == "zip":
            return 2
        return 3  # outros por último

    resources_sorted = sorted(resources, key=score)
    url = resources_sorted[0].get("url")
    if not url:
        raise RuntimeError("Não foi possível obter a URL do resource na API CKAN.")
    return url


def download_ons_monthly() -> pd.DataFrame:
    """
    Baixa o dataset de Carga Mensal via API CKAN, lê XLSX/CSV/ZIP em memória,
    e retorna DataFrame com colunas:
      id_subsistema, nom_subsistema, din_instante, val_cargaenergiamwmed
    """
    print(">> [SEED] Consultando API CKAN da ONS ...")
    file_url = get_resource_url_from_ckan()
    print(f">> Resource selecionado: {file_url}")

    f = requests.get(file_url, timeout=180)
    f.raise_for_status()
    content = io.BytesIO(f.content)

    # Se vier ZIP, abre e pega o primeiro legível (xlsx/csv)
    if file_url.lower().endswith(".zip"):
        with zipfile.ZipFile(content) as zf:
            names = zf.namelist()
            pri = sorted(
                names,
                key=lambda n: (0 if n.lower().endswith((".xlsx", ".xls")) else
                               1 if n.lower().endswith(".csv") else 2, n)
            )
            if not pri:
                raise RuntimeError("ZIP não contém XLSX/CSV.")
            with zf.open(pri[0]) as fh:
                raw = fh.read()
                content = io.BytesIO(raw)
                print(f">> ZIP contém: usando '{pri[0]}'")

    # Tenta XLSX/XLS, senão CSV
    try:
        df = pd.read_excel(content, sheet_name=0)
    except Exception:
        content.seek(0)
        df = pd.read_csv(content, sep=None, engine="python", encoding="latin1")

    # Normaliza colunas
    df.columns = [c.strip().lower() for c in df.columns]

    # candidatos
    value_candidates = [
        "val_cargaenergiamwmed", "carga_mwmed", "carga (mwmed)",
        "carga", "valor", "mwmed"
    ]
    date_candidates = [
        "din_instante", "data", "mes", "referencia",
        "competencia", "mes_ano", "mesano", "mes ano"
    ]
    id_candidates = ["id_subsistema", "id", "codigo", "sigla", "subsistema", "submercado"]
    name_candidates = ["nom_subsistema", "subsistema", "submercado", "nome", "descricao"]

    value_col = next((c for c in value_candidates if c in df.columns), None)
    if value_col is None:
        numeric_cols = [c for c in df.columns if pd.api.types.is_numeric_dtype(df[c])]
        if numeric_cols:
            value_col = numeric_cols[-1]
        else:
            raise RuntimeError("Não encontrei coluna numérica de carga mensal.")

    date_col = next((c for c in date_candidates if c in df.columns), None)
    if date_col is None:
        raise RuntimeError("Não encontrei coluna de data/competência.")

    id_col = next((c for c in id_candidates if c in df.columns), None)
    name_col = next((c for c in name_candidates if c in df.columns), None)

    use_cols = {date_col: "din_instante", value_col: "val_cargaenergiamwmed"}
    if id_col:
        use_cols[id_col] = "id_subsistema_raw"
    if name_col:
        use_cols[name_col] = "nom_subsistema_raw"

    df = df[list(use_cols.keys())].rename(columns=use_cols)

    # datas
    def _parse_date_any(x):
        if pd.isna(x):
            return pd.NaT
        s = str(x).strip()
        if not s:
            return pd.NaT
        for fmt in ("%d/%m/%Y", "%d-%m-%Y", "%Y-%m-%d", "%m/%Y", "%m-%Y", "%Y/%m"):
            try:
                return pd.Timestamp(datetime.strptime(s, fmt))
            except Exception:
                pass
        return pd.to_datetime(s, dayfirst=True, errors="coerce")

    df["din_instante"] = df["din_instante"].apply(_parse_date_any)
    df["din_instante"] = df["din_instante"].apply(lambda x: month_end(x) if pd.notna(x) else pd.NaT)

    # valor decimal
    if not pd.api.types.is_numeric_dtype(df["val_cargaenergiamwmed"]):
        df["val_cargaenergiamwmed"] = df["val_cargaenergiamwmed"].apply(parse_decimal_br)

    # mapear id/nome
    def _to_id(v_sigla, v_nome):
        if v_sigla is not None and not pd.isna(v_sigla):
            s = str(v_sigla).strip().upper()
            if s in SUBSISTEMA_MAP_STR2ID:
                return SUBSISTEMA_MAP_STR2ID[s]
            if s.isdigit():
                return int(s)
        if v_nome is not None and not pd.isna(v_nome):
            s = str(v_nome).strip().upper()
            if "SUDESTE" in s or s == "SE":
                return 1
            if s == "SUL" or s == "S":
                return 2
            if "NORDESTE" in s or s == "NE":
                return 3
            if "NORTE" in s or s == "N":
                return 4
        return None

    df["id_subsistema"] = df.apply(
        lambda r: _to_id(r.get("id_subsistema_raw"), r.get("nom_subsistema_raw")), axis=1
    )

    def _to_nom(v_id):
        return {1: "SE", 2: "S", 3: "NE", 4: "N"}.get(v_id, None)

    df["nom_subsistema"] = df["id_subsistema"].apply(_to_nom)

    # limpar
    df = df.dropna(subset=["id_subsistema", "din_instante", "val_cargaenergiamwmed"])
    df["id_subsistema"] = df["id_subsistema"].astype(int)
    df["val_cargaenergiamwmed"] = df["val_cargaenergiamwmed"].astype(float).round(3)

    df = df[["id_subsistema", "nom_subsistema", "din_instante", "val_cargaenergiamwmed"]]
    df = (
        df.groupby(["id_subsistema", "nom_subsistema", "din_instante"], as_index=False)
          .agg(val_cargaenergiamwmed=("val_cargaenergiamwmed", "mean"))
          .sort_values(["din_instante", "id_subsistema"])
          .reset_index(drop=True)
    )
    print(f">> Coletados {len(df)} registros mensais (ONS via API).")
    return df


# ================== PIPE 1: SEED VIA WEB (ONS) ================== #
def seed_from_web(engine):
    print(">> [SEED] Baixando Carga Mensal (ONS via API) e gravando em urca.historico_carga ...")
    df = download_ons_monthly()
    df = add_total_row(df)

    with engine.begin() as conn:
        df.to_sql(
            TABLE,
            con=conn,
            schema=SCHEMA,
            if_exists="replace",  # seed inicial sobrescreve
            index=False,
            dtype=DTYPES_SQL,
            chunksize=CHUNKSIZE,
        )
    meses = df["din_instante"].dt.strftime("%Y-%m").unique().tolist()
    print(f"✅ Seed concluído ({len(df)} linhas). Meses: {', '.join(meses)}")


# ================== PIPE 2: ATUALIZAÇÃO VIA IPDO (MÊS PARCIAL) ================== #
def update_from_ipdo(engine):
    print(">> [IPDO] Atualizando meses (média diária→mensal), incluindo mês parcial e TOTAL...")
    with engine.begin() as conn:
        last_row = conn.execute(
            text(f"SELECT MAX(din_instante) AS max_dt FROM [{SCHEMA}].[{TABLE}]")
        ).fetchone()
        max_hist = last_row[0] if last_row else None

    today = pd.Timestamp.today().normalize()
    end_date = today

    if max_hist is None:
        with engine.begin() as conn:
            min_ipdo_row = conn.execute(text("SELECT MIN([data]) FROM [urca].[ipdo]")).fetchone()
        if not min_ipdo_row or not min_ipdo_row[0]:
            print("Não há dados no [urca].[ipdo]. Nada a atualizar.")
            return
        start_date = pd.Timestamp(min_ipdo_row[0]).normalize()
    else:
        start_date = next_month(pd.Timestamp(max_hist))

    if start_date > end_date:
        print("Já está atualizado até o mês corrente. Nada a fazer.")
        return

    with engine.begin() as conn:
        df_ipdo = pd.read_sql_query(
            text("""
                SELECT 
                    CAST([regiao] AS INT)            AS id_subsistema,
                    CAST([data]   AS DATETIME)       AS data,
                    CAST([carga_realizada] AS FLOAT) AS carga_realizada
                FROM [urca].[ipdo]
                WHERE [data] >= :start_date AND [data] <= :end_date
                  AND [regiao] IN (1,2,3,4)
            """),
            conn,
            params={"start_date": start_date, "end_date": end_date},
        )

    if df_ipdo.empty:
        print("Nenhum dado diário no IPDO para o intervalo. Nada a fazer.")
        return

    df_ipdo["data"] = pd.to_datetime(df_ipdo["data"])
    df_ipdo["month_end"] = df_ipdo["data"].apply(month_end)

    df_month = (
        df_ipdo.groupby(["id_subsistema", "month_end"], as_index=False)
               .agg(val_cargaenergiamwmed=("carga_realizada", "mean"))
    )
    df_month["val_cargaenergiamwmed"] = df_month["val_cargaenergiamwmed"].round(3)
    df_month["nom_subsistema"] = df_month["id_subsistema"].map(ID_TO_NOM_IPDO)
    df_month = df_month.rename(columns={"month_end": "din_instante"})
    df_month = df_month[["id_subsistema", "nom_subsistema", "din_instante", "val_cargaenergiamwmed"]]
    df_month = add_total_row(df_month)

    min_month = df_month["din_instante"].min()
    max_month = df_month["din_instante"].max()

    with engine.begin() as conn:
        conn.execute(
            text(f"""
                DELETE FROM [{SCHEMA}].[{TABLE}]
                WHERE [din_instante] BETWEEN :min_month AND :max_month
                  AND [id_subsistema] IN (1,2,3,4,5);
            """),
            {"min_month": min_month, "max_month": max_month},
        )
        df_month.to_sql(
            TABLE,
            con=conn,
            schema=SCHEMA,
            if_exists="append",
            index=False,
            dtype=DTYPES_SQL,
            chunksize=CHUNKSIZE,
        )

    meses = df_month["din_instante"].dt.strftime("%Y-%m").unique().tolist()
    print(f"IPDO atualizado. Meses: {', '.join(meses)} | linhas inseridas: {len(df_month)}")


# ================== MAIN ================== #
def main():
    engine = create_engine(CONNECTION_STRING_URCA, fast_executemany=True)
    if RUN_SEED_FROM_WEB:
        seed_from_web(engine)
    update_from_ipdo(engine)
    print("Processo concluído.")


if __name__ == "__main__":
    main()
