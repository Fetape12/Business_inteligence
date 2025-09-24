# -*- coding: utf-8 -*-
"""
Requisitos:
    pip install pandas requests openpyxl sqlalchemy pyodbc  (ou driver que você usa)
Config:
    module 'config' deve expor CONNECTION_STRING_URCA (SQL Server / outro dialeto)
"""

from io import BytesIO
from decimal import Decimal, ROUND_HALF_UP
from datetime import datetime
import pandas as pd
import requests
from sqlalchemy import create_engine, text
from sqlalchemy.exc import IntegrityError
import config

# =======================
# Constantes de domínio
# =======================
USINA_NOME = "Cuiabá"
USINA_ID_IPDO = 8  # urca.exportacao_programacao_diaria.id_usina
ONS_DATASET_URL = (
    "https://ons-aws-prod-opendata.s3.amazonaws.com/dataset/geracao_termica_despacho_2_ho/"
    "GERACAO_TERMICA_DESPACHO-2_{ano}_{mes}.xlsx"
)


# =========================================================
# 1) ONS (verificado): baixar mês corrente e filtrar Cuiabá
# =========================================================
def baixar_df_verificado_mes_corrente() -> pd.DataFrame:
    hoje = datetime.now()
    url = ONS_DATASET_URL.format(ano=hoje.year, mes=f"{hoje.month:02d}")
    print(f"[ONS] Baixando: {url}")
    resp = requests.get(url, timeout=60)
    resp.raise_for_status()

    df = pd.read_excel(BytesIO(resp.content), engine="openpyxl")
    if df.empty:
        print("⚠️ Planilha vazia do ONS.")
        return pd.DataFrame(columns=["data", "hora", "usina", "geracao"])

    colmap = {
        "din_instante": "din_instante",
        "nom_usina": "usina",
        "val_verifgeracao": "geracao",
    }
    faltando = [c for c in colmap if c not in df.columns]
    if faltando:
        raise RuntimeError(f"Colunas ausentes no XLS do ONS: {faltando}")

    df = df[list(colmap.keys())].rename(columns=colmap)

    # Filtra usina
    df = df[df["usina"] == USINA_NOME].copy()
    if df.empty:
        print(f"⚠️ Nenhum dado para {USINA_NOME} no XLS do ONS.")
        return pd.DataFrame(columns=["data", "hora", "usina", "geracao"])

    # Converte timestamp com tolerância (ex: dd-mm-yy HH:MM:SS)
    df["din_instante"] = pd.to_datetime(df["din_instante"], dayfirst=True, errors="coerce")
    df = df.dropna(subset=["din_instante"]).copy()

    # Quebra em data/hora
    df["data"] = df["din_instante"].dt.date
    df["hora"] = df["din_instante"].dt.hour
    df["usina"] = df["usina"].astype(str).str.strip()

    df = df.sort_values(["data", "hora"]).reset_index(drop=True)
    df = df[["data", "hora", "usina", "geracao"]].copy()
    return df


# =========================================================
# 2) IPDO: ler semihorário e converter para horário (média)
#    - patamar 1,2 -> hora 0; 3,4 -> 1; ... 47,48 -> 23
#    - remove overlap com as horas já trazidas do ONS no dia inicial
# =========================================================
def carregar_ipdo_horario(conn, data_inicial, hora_inicial) -> pd.DataFrame:
    """
    Busca IPDO a partir de data_inicial (inclusive), converte para horário e
    remove horas <= hora_inicial no dia inicial (evita sobreposição com ONS).
    """
    print(f"[IPDO] Carregando (id_usina={USINA_ID_IPDO}) desde {data_inicial}...")
    sql = text("""
        SELECT 
            CAST([data] AS date)        AS data,
            CAST([patamar] AS int)      AS patamar,
            CAST([geracao_programada] AS float) AS geracao_programada
        FROM urca.exportacao_programacao_diaria
        WHERE id_usina = :id_usina
          AND CAST([data] AS date) >= :dini
    """)
    rows = conn.execute(sql, {"id_usina": USINA_ID_IPDO, "dini": data_inicial}).fetchall()
    if not rows:
        print("⚠️ Nenhum IPDO encontrado após a data informada.")
        return pd.DataFrame(columns=["data", "hora", "usina", "geracao"])

    ipdo = pd.DataFrame(rows, columns=["data", "patamar", "geracao_programada"])

    # Converte semihora -> hora (0-23)
    ipdo["hora"] = ((ipdo["patamar"] - 1) // 2).astype(int)

    # Média por (data, hora)
    ipdo_h = (
        ipdo.groupby(["data", "hora"], as_index=False)["geracao_programada"]
        .mean()
        .rename(columns={"geracao_programada": "geracao"})
    )
    ipdo_h["usina"] = USINA_NOME

    # Remove sobreposição no dia inicial (horas já cobertas pelo ONS)
    mask_overlap = (ipdo_h["data"] == data_inicial) & (ipdo_h["hora"] <= hora_inicial)
    antes = len(ipdo_h)
    ipdo_h = ipdo_h[~mask_overlap].copy()
    removidas = antes - len(ipdo_h)
    if removidas > 0:
        print(f"[IPDO] Removidas {removidas} horas sobrepostas no dia inicial.")

    if not ipdo_h.empty:
        dmin, dmax = ipdo_h["data"].min(), ipdo_h["data"].max()
        print(f"[IPDO] Cobertura horária (sem overlap): {dmin} → {dmax} | linhas={len(ipdo_h)}")
    else:
        print("[IPDO] Sem horas após remover overlap.")

    return ipdo_h[["data", "hora", "usina", "geracao"]]


# =========================================================
# 3) Limpeza: apaga no banco as chaves (data,hora,usina)
#    que serão substituídas (determinístico, sem sobrescrever)
# =========================================================
def limpar_existentes_para_substituir(conn, df_keys: pd.DataFrame) -> int:
    """
    Apaga de urca.geracao_term_horaria todas as linhas que tenham (data,hora,usina)
    presentes em df_keys. Usa temp table (#keys) para DELETE com JOIN.
    """
    if df_keys.empty:
        print("🧯 Nada a limpar (df_keys vazio).")
        return 0

    req = {"data", "hora", "usina"}
    if not req.issubset(df_keys.columns):
        raise ValueError(f"df_keys precisa conter colunas {req}")

    # Temp table na mesma conexão/tx
    conn.execute(text("IF OBJECT_ID('tempdb..#keys') IS NOT NULL DROP TABLE #keys;"))
    conn.execute(text("""
        CREATE TABLE #keys (
            [data] date NOT NULL,
            [hora] int NOT NULL,
            [usina] nvarchar(200) NOT NULL
        );
    """))

    # Inserir chaves em lotes
    registros = (
        df_keys[["data", "hora", "usina"]]
        .drop_duplicates()
        .assign(hora=lambda d: d["hora"].astype(int))
        .to_dict(orient="records")
    )
    insert_stmt = text("INSERT INTO #keys ([data],[hora],[usina]) VALUES (:data,:hora,:usina)")
    CHUNK = 1000
    for i in range(0, len(registros), CHUNK):
        conn.execute(insert_stmt, registros[i:i+CHUNK])

    # Delete com join
    delete_stmt = text("""
        DELETE T
        FROM urca.geracao_term_horaria AS T
        INNER JOIN #keys AS K
            ON  T.[data]  = K.[data]
            AND T.[hora]  = K.[hora]
            AND T.[usina] = K.[usina];
    """)
    res = conn.execute(delete_stmt)
    conn.execute(text("DROP TABLE #keys;"))
    apagados = res.rowcount or 0
    print(f"🧯 Registros antigos removidos: {apagados}")
    return apagados


# =========================================================
# 4) Inserção com arredondamento (2 casas) e dedup defensivo
# =========================================================
def inserir_no_banco(conn, df_final: pd.DataFrame) -> int:
    if df_final.empty:
        print("⚠️ DataFrame final vazio. Nada a inserir.")
        return 0

    # Normaliza 'geracao' para 2 casas decimais
    df = df_final.copy()
    df["geracao"] = df["geracao"].apply(
        lambda x: float(Decimal(str(x)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))
    )
    df["hora"] = df["hora"].astype(int)
    df["usina"] = df["usina"].astype(str)

    insert_sql = text("""
        INSERT INTO urca.geracao_term_horaria ([data], [hora], [usina], [geracao])
        VALUES (:data, :hora, :usina, :geracao)
    """)

    # Inserção em lotes (executes many)
    registros = df[["data", "hora", "usina", "geracao"]].to_dict(orient="records")
    CHUNK = 1000
    inseridos = 0
    for i in range(0, len(registros), CHUNK):
        lote = registros[i:i+CHUNK]
        try:
            conn.execute(insert_sql, lote)
            inseridos += len(lote)
            print(f"   ... {inseridos} inseridos")
        except IntegrityError:
            # Em raro caso de corrida, faz fallback por linha
            for r in lote:
                try:
                    conn.execute(insert_sql, r)
                    inseridos += 1
                except IntegrityError:
                    pass  # outro processo inseriu

    # Dedup defensivo
    dedup_sql = text("""
        WITH d AS (
            SELECT *,
                   ROW_NUMBER() OVER (
                       PARTITION BY [data],[hora],[usina],[geracao]
                       ORDER BY (SELECT NULL)
                   ) AS rn
            FROM urca.geracao_term_horaria
        )
        DELETE FROM d WHERE rn > 1;
    """)
    res = conn.execute(dedup_sql)
    print(f"🧽 Duplicatas removidas no banco: {res.rowcount or 0}")

    return inseridos


# =========================================================
# 5) Pipeline principal
# =========================================================
def main():
    # 5.1 ONS (verificado)
    df_ver = baixar_df_verificado_mes_corrente()

    if df_ver.empty:
        # Sem verificado do ONS: usa só IPDO a partir de hoje (pega tudo do dia)
        data_inicial = datetime.now().date()
        hora_inicial = -1
        print(f"⚠️ Sem ONS mês corrente. Usando apenas IPDO a partir de {data_inicial}.")
        ultima_obs_log = "—"
    else:
        # Última observação do ONS
        df_ver = df_ver.sort_values(["data", "hora"]).reset_index(drop=True)
        ultima = df_ver.iloc[-1]
        data_inicial = ultima["data"]
        hora_inicial = int(ultima["hora"])
        ultima_obs_log = f"{data_inicial} {hora_inicial:02d}h {ultima['geracao']:.3f} MW"
        print(f"🔎 Última ONS: data={data_inicial} hora={hora_inicial:02d}h geracao={ultima['geracao']:.3f}")

    # 5.2 Banco
    engine = create_engine(config.CONNECTION_STRING_URCA)
    with engine.begin() as conn:
        # 5.3 IPDO convertido para horário (sem overlap)
        df_ipdo_h = carregar_ipdo_horario(conn, data_inicial, hora_inicial)

        # 5.4 Monta dataset final: ONS + IPDO
        df_base = df_ver.copy()
        df_final = pd.concat([df_base, df_ipdo_h], ignore_index=True)
        # Remove duplicatas exatas em memória
        df_final = (
            df_final.drop_duplicates(subset=["data", "hora", "usina", "geracao"])
            .sort_values(["data", "hora"])
            .reset_index(drop=True)
        )

        # Logs de alcance
        if not df_final.empty:
            d_end = df_final["data"].max()
            h_end = int(df_final.loc[df_final["data"] == d_end, "hora"].max())
            print(f"📅 Alcance final (ONS + IPDO): {d_end} {h_end:02d}h")
        print(f"📊 Para inserir: total={len(df_final)} | ONS={len(df_base)} | IPDO+={len(df_ipdo_h)}")
        print(f"📝 Última ONS (referência): {ultima_obs_log}")

        # 5.5 LIMPEZA: apaga exatamente as chaves que serão regravadas (determinístico)
        if not df_final.empty:
            limpar_existentes_para_substituir(conn, df_final[["data", "hora", "usina"]])

        # 5.6 Inserção
        inseridos = inserir_no_banco(conn, df_final)
        print(f"✅ Inserção concluída: {inseridos} novos registros adicionados.")


if __name__ == "__main__":
    main()
