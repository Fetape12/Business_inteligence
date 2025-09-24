# utils.py
from __future__ import annotations

import json
import os
import re
from datetime import date, datetime
from typing import Any, Optional

import pandas as pd
from sqlalchemy import text


# ------------ Normalização / parsing de datas ------------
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


# ------------ Conexão / helpers de banco ------------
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

def ensure_column(conn, schema: str, table: str, column: str, ddl: str) -> None:
    if table_exists(conn, schema, table) and not column_exists(conn, schema, table, column):
        full = qname(schema, table, conn)
        conn.execute(text(f"ALTER TABLE {full} ADD {ddl};"))

def ensure_indices(conn, schema: str, table: str) -> None:
    full = qname(schema, table, conn)
    try:
        if conn.dialect.name == "mssql":
            conn.execute(text(f"""
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = 'idx_{table}_data' AND object_id = OBJECT_ID('{schema}.{table}'))
    CREATE INDEX idx_{table}_data ON {full} ([data]);
"""))
            conn.execute(text(f"""
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = 'idx_{table}_cod_posto_data' AND object_id = OBJECT_ID('{schema}.{table}'))
    CREATE INDEX idx_{table}_cod_posto_data ON {full} (cod_posto, [data]);
"""))
        else:
            conn.execute(text(f'CREATE INDEX IF NOT EXISTS idx_{table}_data ON {full} ("data");'))
            conn.execute(text(f'CREATE INDEX IF NOT EXISTS idx_{table}_cod_posto_data ON {full} (cod_posto, "data");'))
    except Exception:
        pass


# ------------ Limpeza/numéricos ------------
def clean_vertimento_column(df: pd.DataFrame) -> None:
    if "Vertimento" not in df.columns:
        return
    s = df["Vertimento"].astype(str).str.replace("\u2212", "-", regex=False)
    num = s.str.extract(r"([-+]?\d+(?:[.,]\d+)?)", expand=False).str.replace(",", ".", regex=False)
    df["Vertimento"] = pd.to_numeric(num, errors="coerce")

def to_numeric_metrics(df: pd.DataFrame, metric_cols: list[str]) -> None:
    for c in metric_cols:
        if c in df.columns:
            df[c] = pd.to_numeric(df[c], errors="coerce")


# ------------ CSV debug ------------
def save_csv(path: str, df: pd.DataFrame, cols: list[str] | None = None) -> None:
    try:
        if cols:
            cols = [c for c in cols if c in df.columns]
            df = df[cols]
        df.to_csv(path, index=False, encoding="utf-8-sig")
        print(f"[info] Salvo: {path}")
    except Exception:
        pass


# ------------ Aliases ------------
class Aliases:
    """Mapeia nome do IPDO -> nome canônico (igual ao do banco)."""
    def __init__(self, embedded: dict[str, str] | None = None, file_path: str | None = None):
        self.map: dict[str, str] = {}
        # embutidos
        if embedded:
            for k, v in embedded.items():
                self.map[normalize_name(k)] = str(v).strip()
        # arquivo externo
        if file_path:
            try:
                with open(file_path, "r", encoding="utf-8") as f:
                    raw = json.load(f)
                for k, v in raw.items():
                    self.map[normalize_name(k)] = str(v).strip()
            except FileNotFoundError:
                print(f"[info] Arquivo de aliases não encontrado: {file_path} (seguindo com embutidos)")
            except Exception as e:
                print(f"[warn] Falha ao ler aliases em {file_path}: {e}")
        if self.map:
            print(f"[info] Aliases carregados: {len(self.map)}")

    def apply(self, name: str) -> str:
        return self.map.get(normalize_name(name), name)
