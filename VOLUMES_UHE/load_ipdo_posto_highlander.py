# load_ipdo_posto.py
#
# Regras:
# - Ler SOMENTE linhas 1132..1223 e colunas K..V (M = 'nome' do posto)
# - Aplicar aliases (JSON): nome do IPDO -> nome canônico (igual ao de urca.nome_posto)
# - Casar com urca.nome_posto usando nome e nome_decomp (normalizados) para obter cod_posto
# - Extrair data do nome do arquivo (DD-MM-YYYY) e gravar em coluna 'data'
# - Gravar em urca.ipdo_posto; upsert apaga apenas (cod_posto, data) do dia do arquivo
# - Relatórios:
#     • matched_preview.csv         -> linhas do IPDO que casaram com o banco
#     • unmatched_ipdo_preview.csv  -> IPDO (pós-alias) que não casou
#     • unmatched_db_preview.csv    -> banco (nome_posto) sem match no arquivo do dia
#
from __future__ import annotations

import argparse
import json
import math
import os
import re
import sys
import unicodedata
from dataclasses import dataclass
from datetime import date
from typing import Optional, List, Tuple

import pandas as pd
from sqlalchemy import create_engine, text
from sqlalchemy.types import Date as SA_Date
import importlib

# ========================= CONFIG VS CODE =========================
VSCODE_DEFAULTS = {
    "EXCEL_PATH":  r"C:\Users\FelipeTartaroPereira\Documents\LIPE\VOLUMES_UHE\IPDO-28-08-2025.xlsm",
    "ALIASES_PATH": r"C:\Users\FelipeTartaroPereira\Documents\LIPE\VOLUMES_UHE\aliases_ipdo_to_db.json",
    "SHEET_NAME": "auto",
    "START_ROW": 1132,        # 1-based
    "END_ROW": 1223,          # 1-based (inclusive)
    "USECOLS": "K:V",
    "APPEND": True,           # True = append; False = replace
    "UPSERT": True,           # com append: deleta (cod_posto, data) do dia do arquivo
}

# =============================== TABELAS ===============================
TARGET_SCHEMA = "urca"
TARGET_TABLE  = "ipdo_posto"

NOME_POSTO_SCHEMA = "urca"
NOME_POSTO_TABLE  = "nome_posto"  # origem de (cod_posto, nome[, nome_decomp])

# 12 colunas K..V; M é a 3ª posição (nome)
COLS_KV = ["K", "L", "nome", "N", "O", "Afluência", "Defluência", "Nível", "S", "Volume", "U", "Vertimento"]
COLS_DROP = ["K", "L", "N", "O", "S", "U"]  # descartar antes de gravar (se aplicável)


# =============================== HELPERS ===============================
def normalize_name(s: str) -> str:
    """Acento-insensitive, case-insensitive, remove pontuação e espaços duplicados."""
    if s is None or (isinstance(s, float) and math.isnan(s)):
        return ""
    if not isinstance(s, str):
        s = str(s)
    s = s.strip()
    s = unicodedata.normalize("NFKD", s).encode("ASCII", "ignore").decode("ASCII")
    s = s.upper()
    s = re.sub(r"[^A-Z0-9 ]+", " ", s)
    s = " ".join(s.split())
    return s


def is_blank_or_nan(s) -> bool:
    """Detecta vazio, NaN real e strings como 'nan', 'none', 'null', '.' etc."""
    if s is None:
        return True
    if isinstance(s, float) and math.isnan(s):
        return True
    s = str(s).strip()
    return s == "" or s.lower() in {"nan", "none", "null", "nat", "na"} or s == "."


def extract_date_from_filename(path: str) -> Optional[date]:
    """
    Extrai data do basename do arquivo no formato DD-MM-YYYY (aceita -, _, . como separadores).
    Ex.: IPDO-28-08-2025.xlsm -> 2025-08-28
    """
    base = os.path.basename(path)
    m = re.search(r"(\d{2})[-_.](\d{2})[-_.](\d{4})", base)
    if not m:
        return None
    d, mth, y = int(m.group(1)), int(m.group(2)), int(m.group(3))
    try:
        return date(y, mth, d)
    except ValueError:
        return None


def _import_config_module():
    try:
        return importlib.import_module("config")
    except Exception:
        print("[erro] Não consegui importar 'config'. Crie um config.py com CONNECTION_STRING_URCA.", file=sys.stderr)
        raise


def qname(schema: str, table: str, conn) -> str:
    d = conn.dialect.name
    if d == "mssql":
        return f"[{schema}].[{table}]"
    else:
        return f'"{schema}"."{table}"'


def table_exists(conn, schema: str, table: str) -> bool:
    d = conn.dialect.name
    if d == "mssql":
        sql = text("""
            SELECT 1
            FROM sys.tables t
            JOIN sys.schemas s ON t.schema_id = s.schema_id
            WHERE s.name = :schema AND t.name = :table
        """)
    else:
        sql = text("""
            SELECT 1
            FROM information_schema.tables
            WHERE table_schema = :schema AND table_name = :table
            LIMIT 1
        """)
    return conn.execute(sql, {"schema": schema, "table": table}).first() is not None


def column_exists(conn, schema: str, table: str, column: str) -> bool:
    d = conn.dialect.name
    if d == "mssql":
        sql = text("""
            SELECT 1
            FROM sys.columns c
            JOIN sys.tables t   ON c.object_id = t.object_id
            JOIN sys.schemas s  ON t.schema_id = s.schema_id
            WHERE s.name = :schema AND t.name = :table AND c.name = :column
        """)
    else:
        sql = text("""
            SELECT 1
            FROM information_schema.columns
            WHERE table_schema = :schema AND table_name = :table AND column_name = :column
            LIMIT 1
        """)
    return conn.execute(sql, {"schema": schema, "table": table, "column": column}).first() is not None


def ensure_date_column(conn) -> None:
    """Se a tabela existir e faltar a coluna 'data', cria (DATE NULL)."""
    if table_exists(conn, TARGET_SCHEMA, TARGET_TABLE) and not column_exists(conn, TARGET_SCHEMA, TARGET_TABLE, "data"):
        full = qname(TARGET_SCHEMA, TARGET_TABLE, conn)
        d = conn.dialect.name
        if d == "mssql":
            conn.execute(text(f"ALTER TABLE {full} ADD [data] DATE NULL;"))
        else:
            conn.execute(text(f'ALTER TABLE {full} ADD COLUMN "data" DATE;'))
        print("[info] Coluna 'data' criada na tabela destino.")


def load_aliases_map(path: str) -> dict[str, str]:
    try:
        with open(path, "r", encoding="utf-8") as f:
            raw = json.load(f)
    except FileNotFoundError:
        print(f"[info] Arquivo de aliases não encontrado: {path} (seguindo sem aliases)")
        return {}
    except Exception as e:
        print(f"[warn] Falha ao ler aliases em {path}: {e} (seguindo sem aliases)")
        return {}

    aliases: dict[str, str] = {}
    for ipdo_name, canonical_db_name in raw.items():
        key = normalize_name(ipdo_name)
        aliases[key] = str(canonical_db_name).strip()
        # não normalizo o valor (canônico) porque ele deve existir no banco *como está* (ou em nome_decomp)
    return aliases


# ============================ EXCEL UTILS ============================
def _resolve_sheet_name(xls: pd.ExcelFile, sheet_name: str | int | None) -> List[str]:
    names = xls.sheet_names
    if sheet_name == "auto":
        return names
    if isinstance(sheet_name, int):
        if 0 <= sheet_name < len(names):
            return [names[sheet_name]]
        return names
    if isinstance(sheet_name, str):
        if sheet_name in names:
            return [sheet_name]
        return names
    return [names[0]]


def _read_fixed_block(
    xls: pd.ExcelFile,
    sheet: str,
    usecols: str,
    start_row_1b: int,
    end_row_1b: int
) -> pd.DataFrame:
    nrows = max(0, end_row_1b - start_row_1b + 1)
    if nrows <= 0:
        return pd.DataFrame()

    try:
        df = pd.read_excel(
            xls,
            sheet_name=sheet,
            usecols=usecols,
            header=None,
            skiprows=start_row_1b - 1,
            nrows=nrows,
            engine="openpyxl",
            dtype=str,  # manter strings (mas vamos limpar 'nan' texto já já)
        )
    except Exception as e:
        print(f"[warn] Aba '{sheet}' ignorada (usecols/linhas inválidos?): {e}")
        return pd.DataFrame()

    if df.empty or df.shape[1] != len(COLS_KV):
        return pd.DataFrame()

    # Converte cabeçalho e remove "nan" textual em todas as colunas
    df.columns = COLS_KV
    df = df.applymap(lambda x: None if is_blank_or_nan(x) else str(x).strip())
    return df


def read_ipdo_fixed_block_any_sheet(
    excel_path: str,
    sheet_name: str | int | None,
    usecols: str,
    start_row: int,
    end_row: int
) -> Tuple[pd.DataFrame, str]:
    xls = pd.ExcelFile(excel_path, engine="openpyxl")
    candidates = _resolve_sheet_name(xls, sheet_name)

    best_df = pd.DataFrame()
    best_sheet = ""
    best_score = -1

    for sh in candidates:
        df = _read_fixed_block(xls, sh, usecols, start_row, end_row)
        if df.empty:
            continue
        nomes = df["nome"].astype(object)
        # score = qtd de nomes não vazios - linhas com 'TOTAL'
        n_valid = int((~nomes.apply(is_blank_or_nan)).sum())
        n_total_lines = int(pd.Series(nomes).fillna("").str.upper().str.contains(r"\bTOTAL\b", na=False).sum())
        score = n_valid - n_total_lines
        if score > best_score:
            best_score = score
            best_df = df.copy()
            best_sheet = sh

    return best_df, best_sheet


# ================================ CORE ================================
@dataclass
class LoadParams:
    excel_path: str
    aliases_path: str
    sheet_name: Optional[str | int]
    start_row: int
    end_row: int
    usecols: str
    replace_table: bool
    upsert_by_codp: bool


def load_ipdo_posto(
    excel_path: str,
    aliases_path: str,
    sheet_name: Optional[str | int],
    start_row: int,
    end_row: int,
    usecols: str,
    replace_table: bool,
    upsert_by_codp: bool,
) -> None:

    print("=" * 80)
    print(f"[info] Excel: {excel_path!r} | sheet: {sheet_name} | rows: {start_row}-{end_row} | usecols: {usecols}")

    # Data do arquivo
    file_date = extract_date_from_filename(excel_path)
    if not file_date:
        raise RuntimeError("Não consegui extrair a data do nome do arquivo (esperado DD-MM-YYYY). Ex.: IPDO-28-08-2025.xlsm")
    print(f"[ok] Data extraída do arquivo: {file_date.isoformat()}")

    cfg = _import_config_module()
    aliases = load_aliases_map(aliases_path)
    print(f"[info] Aliases lidos: {len(aliases)} do arquivo: {aliases_path}")
    if aliases:
        some = list(aliases.items())[:5]
        print("[debug] Amostra de aliases:", some)

    with create_engine(cfg.CONNECTION_STRING_URCA).begin() as conn:
        # Garantir coluna 'data' se a tabela já existir (SQL Server / Postgres)
        ensure_date_column(conn)

        # 1) urca.nome_posto -> construir chaves com nome e (se existir) nome_decomp
        print("[info] Lendo urca.nome_posto ...")
        try:
            df_nome = pd.read_sql(
                text(f'SELECT cod_posto, nome, nome_decomp FROM "{NOME_POSTO_SCHEMA}"."{NOME_POSTO_TABLE}"'),
                con=conn
            )
        except Exception:
            df_nome = pd.read_sql(
                text(f'SELECT cod_posto, nome FROM "{NOME_POSTO_SCHEMA}"."{NOME_POSTO_TABLE}"'),
                con=conn
            )
            df_nome["nome_decomp"] = None

        if df_nome.empty:
            raise RuntimeError("urca.nome_posto está vazia ou inacessível.")

        # Para o unmatched do banco:
        df_nome["nome_norm_canon"] = df_nome["nome"].apply(normalize_name)
        total_postos = len(df_nome)

        # Chaves de match (nome + nome_decomp)
        records = []
        for _, r in df_nome.iterrows():
            for col in ("nome", "nome_decomp"):
                val = r.get(col)
                if pd.notna(val) and str(val).strip():
                    records.append({"cod_posto": int(r["cod_posto"]), "nome_norm": normalize_name(val)})
        df_chaves = pd.DataFrame(records).drop_duplicates(subset=["nome_norm"])
        print(f"[ok] Chaves de match (nome + nome_decomp): {len(df_chaves)}")

        # Validação dos VALORES do JSON contra as chaves
        if aliases:
            vals = pd.Series(list(aliases.values()), name="alias_value")
            vals_norm = vals.apply(normalize_name)
            ok = vals_norm.isin(df_chaves["nome_norm"])
            if not ok.all():
                faltando = vals[~ok]
                print("[warn] Aliases cujo VALOR não existe em urca.nome_posto (nome/nome_decomp):")
                print(faltando.head(20).to_string(index=False))

        # 2) Excel
        print("[info] Lendo K:V e linhas fixas ...")
        df_block, used_sheet = read_ipdo_fixed_block_any_sheet(
            excel_path=excel_path,
            sheet_name=sheet_name,
            usecols=usecols,
            start_row=start_row,
            end_row=end_row,
        )
        if df_block.empty:
            raise RuntimeError("Não encontrei dados no intervalo K:V e linhas solicitadas em nenhuma aba compatível.")
        print(f"[ok] Aba escolhida: '{used_sheet}' (linhas {start_row}-{end_row})")

        # Limpeza de nomes: remove TOTAL e linhas sem nome
        def clean_name(val):
            if is_blank_or_nan(val):
                return None
            s = str(val).strip()
            if s.upper().find("TOTAL") >= 0:
                return None
            return s

        df_block["nome"] = df_block["nome"].apply(clean_name)
        df_block = df_block[df_block["nome"].notna()].copy()

        # Aplica aliases
        if aliases:
            df_block["nome_mapeado"] = df_block["nome"].apply(lambda x: aliases.get(normalize_name(x), x))
        else:
            df_block["nome_mapeado"] = df_block["nome"]
        aplicados = int((df_block["nome_mapeado"] != df_block["nome"]).sum())
        print(f"[info] Aliases aplicados: {aplicados}")

        df_block["nome_norm"] = df_block["nome_mapeado"].apply(normalize_name)

        # 3) Match com urca.nome_posto (nome + nome_decomp)
        df = df_block.merge(df_chaves, on="nome_norm", how="left")

        # ---------- UNMATCHED DO IPDO ----------
        df_unmatched_ipdo = df[df["cod_posto"].isna()].copy()
        if not df_unmatched_ipdo.empty:
            dbg = df_unmatched_ipdo[["nome", "nome_mapeado"]].copy()
            dbg["nome_norm"] = dbg["nome_mapeado"].apply(normalize_name)
            print(f"[warn] {len(df_unmatched_ipdo)} linhas do IPDO não casaram. Top 10:")
            print(dbg.head(10).to_string(index=False))
            try:
                cols_preview = ["nome", "nome_mapeado"] + [c for c in COLS_KV if c != "nome"]
                df_unmatched_ipdo[cols_preview].to_csv("unmatched_ipdo_preview.csv", index=False, encoding="utf-8-sig")
                print("[info] Salvei 'unmatched_ipdo_preview.csv'.")
            except Exception:
                pass

        # ---------- MATCHED (para relatório) ----------
        df_matched = df[~df["cod_posto"].isna()].copy()
        if not df_matched.empty:
            try:
                preview_cols = ["cod_posto", "nome", "nome_mapeado", "nome_norm"] + [c for c in COLS_KV if c != "nome"]
                df_matched[preview_cols].to_csv("matched_preview.csv", index=False, encoding="utf-8-sig")
                print(f"[info] Salvei 'matched_preview.csv' com {len(df_matched)} linhas casadas.")
            except Exception:
                pass

        # Mantém só casados para carregamento
        df = df_matched.copy()
        df["cod_posto"] = df["cod_posto"].astype(int)

        # ---------- UNMATCHED DO BANCO ----------
        matched_cod_set = set(df["cod_posto"].unique().tolist())
        df_unmatched_db = df_nome[~df_nome["cod_posto"].isin(matched_cod_set)].copy()
        if not df_unmatched_db.empty:
            print(f"[warn] {len(df_unmatched_db)} postos do banco não receberam match neste arquivo.")
            try:
                df_unmatched_db[["cod_posto", "nome", "nome_decomp"]].sort_values("nome").to_csv(
                    "unmatched_db_preview.csv", index=False, encoding="utf-8-sig"
                )
                print("[info] Salvei 'unmatched_db_preview.csv'.")
            except Exception:
                pass

        # Cobertura (resumo)
        print(f"[info] Cobertura: IPDO casados = {len(matched_cod_set)} de {total_postos} postos do banco "
              f"({len(df_unmatched_db)} sem match).")

        # --- limpar coluna 'Vertimento': extrair só o número ---
        if "Vertimento" in df.columns:
            s = df["Vertimento"].astype(str)
            s = s.str.replace("\u2212", "-", regex=False)  # subtração unicode → hífen
            num = s.str.extract(r"([-+]?\d+(?:[.,]\d+)?)", expand=False)
            num = num.str.replace(",", ".", regex=False)
            df["Vertimento"] = pd.to_numeric(num, errors="coerce")

        # Métricas
        metric_cols: List[str] = [c for c in COLS_KV if c != "nome"]
        for c in metric_cols:
            if c in df.columns:
                df[c] = pd.to_numeric(df[c], errors="coerce")

        # Saída: inclui 'data'
        out_cols = ["cod_posto", "nome_mapeado"] + [c for c in metric_cols if c in df.columns]
        df_out = df[out_cols].rename(columns={"nome_mapeado": "nome"}).copy()
        df_out.insert(1, "data", pd.to_datetime(file_date))  # posicao 1 = após cod_posto

        # Remover linhas totalmente vazias nas métricas
        only_metrics = [c for c in df_out.columns if c not in ("cod_posto", "nome", "data")]
        if only_metrics:
            df_out = df_out.dropna(subset=only_metrics, how="all")

        # Drop opcionais de colunas
        if COLS_DROP:
            df_out = df_out.drop(columns=COLS_DROP, errors="ignore")

        print(f"[ok] Linhas a gravar: {len(df_out)}")

        # 4) Escrita / Upsert (por dia)
        full_table = qname(TARGET_SCHEMA, TARGET_TABLE, conn)
        if replace_table:
            print(f"[info] Substituindo {full_table} ...")
            df_out.to_sql(
                TARGET_TABLE, con=conn, schema=TARGET_SCHEMA,
                if_exists="replace", index=False, dtype={"data": SA_Date()}
            )
        else:
            # upsert (somente o dia do arquivo)
            if upsert_by_codp and not df_out.empty and table_exists(conn, TARGET_SCHEMA, TARGET_TABLE):
                cod_list = sorted(df_out["cod_posto"].unique().tolist())
                if cod_list:
                    cods = ", ".join([str(int(x)) for x in cod_list])
                    if conn.dialect.name == "mssql":
                        conn.execute(
                            text(f"DELETE FROM {full_table} WHERE [data] = :d AND cod_posto IN ({cods})"),
                            {"d": file_date}
                        )
                    else:
                        conn.execute(
                            text(f"DELETE FROM {full_table} WHERE \"data\" = :d AND cod_posto IN ({cods})"),
                            {"d": file_date}
                        )
            elif upsert_by_codp:
                print(f"[info] Tabela {full_table} não existe (ou sem linhas). Pulando DELETE do upsert.")

            print(f"[info] Gravando (append) em {full_table} ...")
            df_out.to_sql(
                TARGET_TABLE, con=conn, schema=TARGET_SCHEMA,
                if_exists="append", index=False, dtype={"data": SA_Date()}
            )

        # Índices opcionais
        try:
            if conn.dialect.name == "mssql":
                conn.execute(text(f"""
IF NOT EXISTS (
    SELECT 1 FROM sys.indexes 
    WHERE name = 'idx_{TARGET_TABLE}_data' 
      AND object_id = OBJECT_ID('{TARGET_SCHEMA}.{TARGET_TABLE}')
)
    CREATE INDEX idx_{TARGET_TABLE}_data ON {full_table} ([data]);
"""))
                conn.execute(text(f"""
IF NOT EXISTS (
    SELECT 1 FROM sys.indexes 
    WHERE name = 'idx_{TARGET_TABLE}_cod_posto_data' 
      AND object_id = OBJECT_ID('{TARGET_SCHEMA}.{TARGET_TABLE}')
)
    CREATE INDEX idx_{TARGET_TABLE}_cod_posto_data ON {full_table} (cod_posto, [data]);
"""))
            else:
                conn.execute(text(f'CREATE INDEX IF NOT EXISTS idx_{TARGET_TABLE}_data ON {full_table} ("data");'))
                conn.execute(text(f'CREATE INDEX IF NOT EXISTS idx_{TARGET_TABLE}_cod_posto_data ON {full_table} (cod_posto, "data");'))
        except Exception:
            pass

        print(f"[sucesso] Tabela escrita: {full_table}")
        print("=" * 80)


# ============================== CLI (opcional) ================================
@dataclass
class LoadParams:
    excel_path: str
    aliases_path: str
    sheet_name: Optional[str | int]
    start_row: int
    end_row: int
    usecols: str
    replace_table: bool
    upsert_by_codp: bool


def parse_args(argv: Optional[list[str]] = None) -> LoadParams:
    p = argparse.ArgumentParser(description="Carrega IPDO (K:V, linhas 1132..1223), aplica aliases e grava data do arquivo.")
    p.add_argument("--excel", dest="excel_path", help="Caminho do arquivo .xlsm/.xlsx.")
    p.add_argument("--aliases", dest="aliases_path", help="Caminho do JSON de aliases (IPDO->nome canônico).")
    p.add_argument("--sheet", dest="sheet_name", default="auto", help="Nome/índice da aba (ex.: 0) ou 'auto'.")
    p.add_argument("--start-row", dest="start_row", type=int, default=1132, help="Linha inicial (1-based).")
    p.add_argument("--end-row", dest="end_row", type=int, default=1223, help="Linha final (1-based, inclusive).")
    p.add_argument("--usecols", dest="usecols", default="K:V", help="Intervalo de colunas (fixo: 'K:V').")
    p.add_argument("--append", dest="append", action="store_true", help="Acrescenta (não substitui) a tabela destino.")
    p.add_argument("--upsert", dest="upsert", action="store_true", help="(com append) apaga (cod_posto, data) do dia do arquivo.")
    args = p.parse_args(argv)

    sheet = args.sheet_name
    if isinstance(sheet, str) and sheet.isdigit():
        sheet = int(sheet)

    return LoadParams(
        excel_path=args.excel_path,
        aliases_path=args.aliases_path,
        sheet_name=sheet,
        start_row=args.start_row,
        end_row=args.end_row,
        usecols=args.usecols,
        replace_table=(not args.append),
        upsert_by_codp=args.upsert,
    )


# =============================== ENTRYPOINT ===============================
def _run_with_vscode_defaults() -> None:
    params = LoadParams(
        excel_path=VSCODE_DEFAULTS["EXCEL_PATH"],
        aliases_path=VSCODE_DEFAULTS["ALIASES_PATH"],
        sheet_name=VSCODE_DEFAULTS["SHEET_NAME"],
        start_row=VSCODE_DEFAULTS["START_ROW"],
        end_row=VSCODE_DEFAULTS["END_ROW"],
        usecols=VSCODE_DEFAULTS["USECOLS"],
        replace_table=(not VSCODE_DEFAULTS["APPEND"]),
        upsert_by_codp=VSCODE_DEFAULTS["UPSERT"],
    )
    load_ipdo_posto(
        excel_path=params.excel_path,
        aliases_path=params.aliases_path,
        sheet_name=params.sheet_name,
        start_row=params.start_row,
        end_row=params.end_row,
        usecols=params.usecols,
        replace_table=params.replace_table,
        upsert_by_codp=params.upsert_by_codp,
    )


if __name__ == "__main__":
    if len(sys.argv) > 1 and any(a.startswith("--") for a in sys.argv[1:]):
        params = parse_args()
        excel   = params.excel_path   or VSCODE_DEFAULTS["EXCEL_PATH"]
        aliases = params.aliases_path or VSCODE_DEFAULTS["ALIASES_PATH"]
        load_ipdo_posto(
            excel_path=excel,
            aliases_path=aliases,
            sheet_name=params.sheet_name,
            start_row=params.start_row,
            end_row=params.end_row,
            usecols=params.usecols,
            replace_table=params.replace_table,
            upsert_by_codp=params.upsert_by_codp,
        )
    else:
        print("[info] Executando com defaults do VSCode (sem CLI args).")
        _run_with_vscode_defaults()
