# load_ipdo_posto.py
# ------------------------------------------------------------
# Loader de IPDO para urca.ipdo_posto (Azure/Local) - SINGLE FILE
# - Recebe JSON do webhook (URL do .xlsm + data)
# - Baixa e lê o Excel (colunas K:V; linhas 1132..1332)
# - Aplica aliases (opcional; pode embutir alguns abaixo)
# - Casa com urca.nome_posto usando nome/nome_decomp normalizados
# - Extrai 'data' do payload e grava (append + upsert por dia)
# - Salva 'nome_decomp' também (cria a coluna se faltar)
#
# Modo mais simples: apertar RUN no VSCode (usa TEST_JSON embutido).
# Outros modos:
#   python load_ipdo_posto.py --webhook-json payload.json
#   type payload.json | python load_ipdo_posto.py --webhook-stdin
#
# Requisitos:
#   pip install pandas openpyxl SQLAlchemy pyodbc requests
#   Defina URCA_CONNECTION_STRING no ambiente (ou crie config.py com CONNECTION_STRING_URCA)
# ------------------------------------------------------------

from __future__ import annotations

import argparse
import io
import json
import os
import re
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any, List, Optional, Set, Tuple

import pandas as pd
import requests
from sqlalchemy import create_engine, text
from sqlalchemy.types import Date as SA_Date


# ======================== CONFIG BÁSICA ========================

# Faixa do IPDO no Excel (fixo)
START_ROW = 1132            # 1-based
END_ROW   = 1332            # 1-based (inclusive)
USECOLS   = "K:V"

# Tabelas
TARGET_SCHEMA = "urca"
TARGET_TABLE  = "ipdo_posto"

NOME_POSTO_SCHEMA = "urca"
NOME_POSTO_TABLE  = "nome_posto"

# Colunas do bloco K..V (M é a 3ª: 'nome')
COLS_KV   = ["K", "L", "nome", "N", "O", "Afluência", "Defluência", "Nível", "S", "Volume", "U", "Vertimento"]
COLS_DROP = ["K", "L", "N", "O", "S", "U"]  # removidas antes de gravar

# JSON de teste embutido (usado ao rodar sem argumentos)
TEST_JSON = r'{"nome":"IPDO Edit\u00e1vel","processo":"Opera\u00e7\u00e3o em Tempo Real","dataProduto":"02/09/2025","macroProcesso":"Opera\u00e7\u00e3o do Sistema","periodicidade":"2025-09-02T00:00:00","periodicidadeFinal":"2025-09-02T23:59:59","url":"https://apps08.ons.org.br/ONS.Sintegre.Proxy/webhook?token=eyJ0eXAiOiJKV1QiLCJhbGciOiJIUzI1NiJ9.eyJVUkwiOiJodHRwczovL3NpbnRlZ3JlLm9ucy5vcmcuYnIvc2l0ZXMvNy8zOS9Qcm9kdXRvcy8xNTYvSVBETy0wMi0wOS0yMDI1Lnhsc20iLCJ1c2VybmFtZSI6ImVyaW5hbGRvIiwibm9tZVByb2R1dG8iOiJJUERPIEVkaXTDoXZlbCIsIklzRmlsZSI6IlRydWUiLCJpc3MiOiJodHRwOi8vbG9jYWwub25zLm9yZy5iciIsImF1ZCI6Imh0dHA6Ly9sb2NhbC5vbnMub3JnLmJyIiwiZXhwIjoxNzU2OTg3OTc0LCJuYmYiOjE3NTY5MDEzMzR9.qdhsPAT2PrDp8Q3ypxSDTbYPrv1qAz04UDhLBUxop3s"}'

# Se quiser já embutir alguns aliases (nome IPDO -> nome canônico do banco), edite aqui:
EMBEDDED_ALIASES: dict[str, str] = {
    # "I. Solteira": "ILHA SOLTEIRA",
    # "S. do Facão": "S. FACÃO",
    # "Peixe Angical": "PEIXE ANGIC",
    # ...
}


# ======================== HELPERS ========================

def normalize_name(s: Any) -> str:
    import math, unicodedata, re as _re
    if s is None or (isinstance(s, float) and math.isnan(s)):
        return ""
    if not isinstance(s, str):
        s = str(s)
    s = s.strip()
    s = unicodedata.normalize("NFKD", s).encode("ASCII", "ignore").decode("ASCII")
    s = s.upper()
    s = _re.sub(r"[^A-Z0-9 ]+", " ", s)
    return " ".join(s.split())

def is_blank_or_nan(s: Any) -> bool:
    import math
    if s is None:
        return True
    if isinstance(s, float) and math.isnan(s):
        return True
    s = str(s).strip()
    return s == "" or s.lower() in {"nan", "none", "null", "nat", "na"} or s == "."

def parse_dd_mm_yyyy(s: str) -> Optional[date]:
    try:
        return datetime.strptime(s.strip(), "%d/%m/%Y").date()
    except Exception:
        return None

def parse_iso_datetime(s: str) -> Optional[date]:
    try:
        return datetime.fromisoformat(s.strip()).date()
    except Exception:
        return None

def extract_date_from_filename(name_or_url: str) -> Optional[date]:
    m = re.search(r"(\d{2})[-_.](\d{2})[-_.](\d{4})", name_or_url or "")
    if not m:
        return None
    d, mth, y = int(m.group(1)), int(m.group(2)), int(m.group(3))
    try:
        return date(y, mth, d)
    except ValueError:
        return None

def get_connection_string() -> str:
    env = os.getenv("URCA_CONNECTION_STRING")
    if env and env.strip():
        return env.strip()
    # fallback para config.py
    try:
        import importlib
        cfg = importlib.import_module("config")
        return cfg.CONNECTION_STRING_URCA
    except Exception as e:
        raise RuntimeError("Defina URCA_CONNECTION_STRING no ambiente ou crie config.py com CONNECTION_STRING_URCA.") from e

def qname(schema: str, table: str, conn) -> str:
    return f"[{schema}].[{table}]" if conn.dialect.name == "mssql" else f'"{schema}"."{table}"'

def table_exists(conn, schema: str, table: str) -> bool:
    if conn.dialect.name == "mssql":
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
    if conn.dialect.name == "mssql":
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


# ======================== CLASSES ========================

@dataclass
class WebhookPayload:
    url: str
    file_date: date

    @staticmethod
    def from_json(payload_str: str) -> "WebhookPayload":
        obj = json.loads(payload_str)
        if "url" not in obj or not obj["url"]:
            raise ValueError("Payload não contém 'url'.")
        d = parse_dd_mm_yyyy(obj.get("dataProduto", "")) \
            or parse_iso_datetime(obj.get("periodicidade", "")) \
            or extract_date_from_filename(obj.get("url", ""))
        if not d:
            raise ValueError("Não foi possível inferir a data a partir do payload/URL.")
        return WebhookPayload(url=obj["url"], file_date=d)


class Downloader:
    @staticmethod
    def get_bytes(url: str, timeout: int = 60) -> io.BytesIO:
        headers = {"User-Agent": "urca-ipdo-loader/1.0"}
        r = requests.get(url, headers=headers, timeout=timeout)
        r.raise_for_status()
        return io.BytesIO(r.content)


class ExcelReader:
    @staticmethod
    def _resolve_sheet_name(xls: pd.ExcelFile, sheet_name: str | int | None) -> List[str]:
        names = xls.sheet_names
        if sheet_name == "auto":
            return names
        if isinstance(sheet_name, int) and 0 <= sheet_name < len(names):
            return [sheet_name]
        if isinstance(sheet_name, str) and sheet_name in names:
            return [sheet_name]
        return names

    @staticmethod
    def _read_block(xls: pd.ExcelFile, sheet: str, usecols: str, start_row_1b: int, end_row_1b: int) -> pd.DataFrame:
        nrows = max(0, end_row_1b - start_row_1b + 1)
        if nrows <= 0:
            return pd.DataFrame()
        try:
            df = pd.read_excel(
                xls, sheet_name=sheet, usecols=usecols, header=None,
                skiprows=start_row_1b - 1, nrows=nrows, engine="openpyxl", dtype=str
            )
        except Exception as e:
            print(f"[warn] Falha lendo aba '{sheet}': {e}")
            return pd.DataFrame()
        if df.empty or df.shape[1] != len(COLS_KV):
            return pd.DataFrame()
        df.columns = COLS_KV
        df = df.applymap(lambda x: None if is_blank_or_nan(x) else str(x).strip())
        print(f"[debug] Aba '{sheet}': linhas={df.shape[0]} | nomes!=NULL={int(df['nome'].notna().sum())}")
        return df

    @staticmethod
    def read_any_sheet(excel_source: Any, sheet_name: str | int | None, usecols: str, start_row: int, end_row: int) -> Tuple[pd.DataFrame, str]:
        xls = pd.ExcelFile(excel_source, engine="openpyxl")
        best_df = pd.DataFrame()
        best_sheet = ""
        best_score = -1
        for sh in ExcelReader._resolve_sheet_name(xls, sheet_name):
            df = ExcelReader._read_block(xls, sh, usecols, start_row, end_row)
            if df.empty:
                continue
            nomes = df["nome"]
            score = int(nomes.notna().sum()) - int(nomes.fillna("").str.upper().str.contains(r"\bTOTAL\b", na=False).sum())
            print(f"[debug] Aba '{sh}': score={score}")
            if score > best_score:
                best_df, best_sheet, best_score = df.copy(), sh, score
        return best_df, best_sheet


class Aliases:
    def __init__(self, embedded: dict[str, str] | None = None):
        self.map: dict[str, str] = {}
        embedded = embedded or {}
        # normaliza chaves do embutido
        for k, v in embedded.items():
            self.map[normalize_name(k)] = str(v).strip()
        if self.map:
            print(f"[info] Aliases embutidos: {len(self.map)}")

    def apply(self, name: str) -> str:
        return self.map.get(normalize_name(name), name)


class NameMatcher:
    def __init__(self, conn):
        try:
            df = pd.read_sql(text(f'SELECT cod_posto, nome, nome_decomp FROM "{NOME_POSTO_SCHEMA}"."{NOME_POSTO_TABLE}"'), con=conn)
        except Exception:
            df = pd.read_sql(text(f'SELECT cod_posto, nome FROM "{NOME_POSTO_SCHEMA}"."{NOME_POSTO_TABLE}"'), con=conn)
            df["nome_decomp"] = None
        if df.empty:
            raise RuntimeError("urca.nome_posto está vazia ou inacessível.")
        self.df_nome = df
        rows = []
        for _, r in df.iterrows():
            for col in ("nome", "nome_decomp"):
                val = r.get(col)
                if pd.notna(val) and str(val).strip():
                    rows.append({"cod_posto": int(r["cod_posto"]), "nome_norm": normalize_name(val)})
        self.df_keys = pd.DataFrame(rows).drop_duplicates(subset=["nome_norm"])
        print(f"[ok] Chaves de match (nome + nome_decomp): {len(self.df_keys)}")

    def match(self, df_block: pd.DataFrame) -> Tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
        merged = df_block.merge(self.df_keys, on="nome_norm", how="left")
        df_unmatched_ipdo = merged[merged["cod_posto"].isna()].copy()
        matched = merged[~merged["cod_posto"].isna()].copy()
        if not matched.empty:
            matched = matched.merge(
                self.df_nome[["cod_posto", "nome", "nome_decomp"]].rename(columns={"nome": "nome_db"}),
                on="cod_posto", how="left"
            )
        matched_set: Set[int] = set(matched["cod_posto"].unique().tolist()) if not matched.empty else set()
        df_unmatched_db = self.df_nome[~self.df_nome["cod_posto"].isin(matched_set)].copy()
        return matched, df_unmatched_ipdo, df_unmatched_db


class DatabaseWriter:
    def __init__(self):
        self.conn_str = get_connection_string()

    @staticmethod
    def _ensure_columns(conn) -> None:
        if table_exists(conn, TARGET_SCHEMA, TARGET_TABLE) and not column_exists(conn, TARGET_SCHEMA, TARGET_TABLE, "data"):
            full = qname(TARGET_SCHEMA, TARGET_TABLE, conn)
            if conn.dialect.name == "mssql":
                conn.execute(text(f"ALTER TABLE {full} ADD [data] DATE NULL;"))
            else:
                conn.execute(text(f'ALTER TABLE {full} ADD COLUMN "data" DATE;'))
        if table_exists(conn, TARGET_SCHEMA, TARGET_TABLE) and not column_exists(conn, TARGET_SCHEMA, TARGET_TABLE, "nome_decomp"):
            full = qname(TARGET_SCHEMA, TARGET_TABLE, conn)
            if conn.dialect.name == "mssql":
                conn.execute(text(f"ALTER TABLE {full} ADD [nome_decomp] NVARCHAR(255) NULL;"))
            else:
                conn.execute(text(f'ALTER TABLE {full} ADD COLUMN "nome_decomp" TEXT;'))

    def upsert_and_insert(self, df_out: pd.DataFrame, file_date: date, replace_table: bool = False, upsert: bool = True) -> None:
        with create_engine(self.conn_str).begin() as conn:
            self._ensure_columns(conn)
            full = qname(TARGET_SCHEMA, TARGET_TABLE, conn)

            if replace_table:
                print(f"[info] Substituindo {full} ...")
                df_out.to_sql(TARGET_TABLE, con=conn, schema=TARGET_SCHEMA, if_exists="replace", index=False, dtype={"data": SA_Date()})
            else:
                if upsert and not df_out.empty and table_exists(conn, TARGET_SCHEMA, TARGET_TABLE):
                    cods = ", ".join(str(int(x)) for x in sorted(df_out["cod_posto"].unique()))
                    if conn.dialect.name == "mssql":
                        conn.execute(text(f"DELETE FROM {full} WHERE [data] = :d AND cod_posto IN ({cods})"), {"d": file_date})
                    else:
                        conn.execute(text(f"DELETE FROM {full} WHERE \"data\" = :d AND cod_posto IN ({cods})"), {"d": file_date})
                print(f"[info] Gravando (append) em {full} ...")
                df_out.to_sql(TARGET_TABLE, con=conn, schema=TARGET_SCHEMA, if_exists="append", index=False, dtype={"data": SA_Date()})

            # índices (best-effort)
            try:
                if conn.dialect.name == "mssql":
                    conn.execute(text(f"""
IF NOT EXISTS (
    SELECT 1 FROM sys.indexes 
    WHERE name = 'idx_{TARGET_TABLE}_data' 
      AND object_id = OBJECT_ID('{TARGET_SCHEMA}.{TARGET_TABLE}')
)
    CREATE INDEX idx_{TARGET_TABLE}_data ON {full} ([data]);
"""))
                    conn.execute(text(f"""
IF NOT EXISTS (
    SELECT 1 FROM sys.indexes 
    WHERE name = 'idx_{TARGET_TABLE}_cod_posto_data' 
      AND object_id = OBJECT_ID('{TARGET_SCHEMA}.{TARGET_TABLE}')
)
    CREATE INDEX idx_{TARGET_TABLE}_cod_posto_data ON {full} (cod_posto, [data]);
"""))
                else:
                    conn.execute(text(f'CREATE INDEX IF NOT EXISTS idx_{TARGET_TABLE}_data ON {full} ("data");'))
                    conn.execute(text(f'CREATE INDEX IF NOT EXISTS idx_{TARGET_TABLE}_cod_posto_data ON {full} (cod_posto, "data");'))
            except Exception:
                pass


class Pipeline:
    def __init__(self, aliases: Aliases, sheet: str | int | None, start_row: int, end_row: int, usecols: str,
                 replace: bool, upsert: bool, debug: bool):
        self.aliases = aliases
        self.sheet = sheet
        self.start_row = start_row
        self.end_row = end_row
        self.usecols = usecols
        self.replace = replace
        self.upsert = upsert
        self.debug = debug

    @staticmethod
    def _clean_vertimento(df: pd.DataFrame) -> None:
        if "Vertimento" not in df.columns:
            return
        s = df["Vertimento"].astype(str).str.replace("\u2212", "-", regex=False)
        num = s.str.extract(r"([-+]?\d+(?:[.,]\d+)?)", expand=False).str.replace(",", ".", regex=False)
        df["Vertimento"] = pd.to_numeric(num, errors="coerce")

    @staticmethod
    def _to_numeric_metrics(df: pd.DataFrame) -> None:
        for c in [c for c in COLS_KV if c != "nome"]:
            if c in df.columns:
                df[c] = pd.to_numeric(df[c], errors="coerce")

    @staticmethod
    def _save_csv(path: str, df: pd.DataFrame, cols: Optional[List[str]] = None) -> None:
        try:
            (df[cols] if cols else df).to_csv(path, index=False, encoding="utf-8-sig")
            print(f"[info] Salvo: {path}")
        except Exception:
            pass

    def run(self, excel_source: Any, file_date: date) -> None:
        print("=" * 80)
        print(f"[info] Data do IPDO: {file_date.isoformat()} | Linhas {self.start_row}-{self.end_row} | Colunas {self.usecols}")

        # Lê Excel
        df_block, used_sheet = ExcelReader.read_any_sheet(excel_source, self.sheet, self.usecols, self.start_row, self.end_row)
        if df_block.empty:
            raise RuntimeError("Bloco K:V nas linhas especificadas não encontrado.")
        print(f"[ok] Aba escolhida: {used_sheet}")

        if self.debug:
            self._save_csv("debug_ipdo_lido.csv", df_block)

        # Limpa e aplica aliases
        def clean_name(v):
            if is_blank_or_nan(v):
                return None
            s = str(v).strip()
            return None if "TOTAL" in s.upper() else s

        df_block["nome"] = df_block["nome"].apply(clean_name)
        df_block = df_block[df_block["nome"].notna()].copy()
        df_block["nome_mapeado"] = df_block["nome"].apply(self.aliases.apply)
        df_block["nome_norm"] = df_block["nome_mapeado"].apply(normalize_name)

        if self.debug:
            self._save_csv("debug_ipdo_pre_merge.csv", df_block)

        # Casa com banco
        writer = DatabaseWriter()
        with create_engine(writer.conn_str).begin() as conn:
            matcher = NameMatcher(conn)
            matched, um_ipdo, um_db = matcher.match(df_block)

        if not um_ipdo.empty:
            self._save_csv("unmatched_ipdo_preview.csv", um_ipdo, ["nome", "nome_mapeado", "nome_norm"] + [c for c in COLS_KV if c != "nome"])
            print(f"[warn] IPDO sem match: {len(um_ipdo)}")
        if not um_db.empty:
            self._save_csv("unmatched_db_preview.csv", um_db[["cod_posto", "nome", "nome_decomp"]].sort_values("nome"))

        if not matched.empty and self.debug:
            self._save_csv(
                "matched_preview.csv",
                matched[["cod_posto", "nome", "nome_mapeado", "nome_norm", "nome_db", "nome_decomp"] + [c for c in COLS_KV if c != "nome"]]
            )

        if matched.empty:
            print("[warn] Nenhuma linha casada; nada será gravado.")
            print("=" * 80)
            return

        # Limpa métricas e monta saída
        self._clean_vertimento(matched)
        self._to_numeric_metrics(matched)

        metric_cols = [c for c in COLS_KV if c != "nome" and c in matched.columns]
        df_out = matched[["cod_posto", "nome_mapeado", "nome_decomp"] + metric_cols].rename(columns={"nome_mapeado": "nome"}).copy()
        df_out.insert(1, "data", pd.to_datetime(file_date))

        keep_metrics = [c for c in df_out.columns if c not in ("cod_posto", "nome", "nome_decomp", "data")]
        if keep_metrics:
            df_out = df_out.dropna(subset=keep_metrics, how="all")
        if COLS_DROP:
            df_out = df_out.drop(columns=COLS_DROP, errors="ignore")

        print(f"[ok] Linhas a gravar: {len(df_out)}")
        writer.upsert_and_insert(df_out, file_date, replace_table=self.replace, upsert=self.upsert)
        print(f"[sucesso] Tabela escrita: {TARGET_SCHEMA}.{TARGET_TABLE}")
        print("=" * 80)


# ======================== CLI / MAIN ========================

def parse_args(argv: Optional[list[str]] = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Loader IPDO para urca.ipdo_posto (Azure/Local).")
    src = p.add_mutually_exclusive_group(required=False)
    src.add_argument("--webhook-json", help="Caminho para arquivo JSON do webhook.")
    src.add_argument("--webhook-stdin", action="store_true", help="Lê JSON do webhook do STDIN.")
    src.add_argument("--excel", help="(Legado) Caminho local para .xlsm/.xlsx (infere data do nome).")

    p.add_argument("--sheet", default="auto", help="Nome/índice da aba (ex.: 0) ou 'auto'.")
    p.add_argument("--start-row", type=int, default=START_ROW)
    p.add_argument("--end-row", type=int, default=END_ROW)
    p.add_argument("--usecols", default=USECOLS)
    p.add_argument("--replace", action="store_true", help="Substitui a tabela destino.")
    p.add_argument("--no-upsert", action="store_true", help="Não faz upsert por dia (apenas append).")
    p.add_argument("--debug", action="store_true", help="Gera CSVs de diagnóstico.")
    p.add_argument("--no-embedded", action="store_true", help="Não usar JSON embutido quando rodar sem argumentos.")
    return p.parse_args(argv)

def main():
    args = parse_args()

    # Se rodar SEM args e não pedir --no-embedded, usamos o TEST_JSON embutido (modo VSCode/Run).
    if len(os.sys.argv) == 1 and not args.no_embedded:
        print("[info] Rodando com JSON embutido (modo VSCode/Run).")
        payload = WebhookPayload.from_json(TEST_JSON)
        bio = Downloader.get_bytes(payload.url)
        pipe = Pipeline(
            aliases=Aliases(EMBEDDED_ALIASES),
            sheet="auto",
            start_row=START_ROW,
            end_row=END_ROW,
            usecols=USECOLS,
            replace=False,
            upsert=True,
            debug=True,   # já gera CSVs de debug
        )
        pipe.run(excel_source=io.BytesIO(bio.getvalue()), file_date=payload.file_date)
        return

    # Se passou args, segue o fluxo normal:
    sheet = int(args.sheet) if isinstance(args.sheet, str) and args.sheet.isdigit() else args.sheet
    pipe = Pipeline(
        aliases=Aliases(EMBEDDED_ALIASES),
        sheet=sheet,
        start_row=args.start_row,
        end_row=args.end_row,
        usecols=args.usecols,
        replace=args.replace,
        upsert=(not args.no_upsert),
        debug=args.debug
    )

    if args.webhook_json:
        with open(args.webhook_json, "r", encoding="utf-8") as f:
            payload = WebhookPayload.from_json(f.read())
        bio = Downloader.get_bytes(payload.url)
        pipe.run(excel_source=io.BytesIO(bio.getvalue()), file_date=payload.file_date)
        return

    if args.webhook_stdin:
        payload = WebhookPayload.from_json(input())
        bio = Downloader.get_bytes(payload.url)
        pipe.run(excel_source=io.BytesIO(bio.getvalue()), file_date=payload.file_date)
        return

    if args.excel:
        fd = extract_date_from_filename(args.excel)
        if not fd:
            raise RuntimeError("Arquivo local sem data no nome (DD-MM-YYYY). Use --webhook-json/--webhook-stdin ou rodar sem args.")
        pipe.run(excel_source=args.excel, file_date=fd)
        return

    # Fallback: se passou args não relacionados à fonte, tenta STDIN
    print("[info] Lendo payload JSON do STDIN...")
    payload = WebhookPayload.from_json(input())
    bio = Downloader.get_bytes(payload.url)
    pipe.run(excel_source=io.BytesIO(bio.getvalue()), file_date=payload.file_date)

if __name__ == "__main__":
    main()
