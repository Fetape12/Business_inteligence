
from __future__ import annotations

from dataclasses import dataclass
from typing import Optional, List, Set, Tuple, Any
from datetime import date  # <-- ADICIONE ISSO

import pandas as pd
from sqlalchemy import create_engine, text
from sqlalchemy.types import Date as SA_Date


from excel_reader import read_ipdo_fixed_block_any_sheet
from utils import (
    normalize_name, is_blank_or_nan, get_connection_string, qname,
    table_exists, column_exists, ensure_column, ensure_indices,
    clean_vertimento_column, to_numeric_metrics, save_csv, Aliases
)

# Configurações e constantes do pipeline IPDO

# Faixa do IPDO no Excel (fixo)
START_ROW = 1132            # 1-based
END_ROW   = 1332            # 1-based (inclusive)
USECOLS   = "K:V"

# Tabelas
TARGET_SCHEMA = "urca"
TARGET_TABLE  = "ipdo_posto"

NOME_POSTO_SCHEMA = "urca"
NOME_POSTO_TABLE  = "nome_posto"  # origem de (cod_posto, nome[, nome_decomp])

# Colunas do bloco K..V (M = posição 3 => 'nome')
COLS_KV   = ["K", "L", "nome", "N", "O", "Afluência", "Defluência", "Nível", "S", "Volume", "U", "Vertimento"]
COLS_DROP = ["K", "L", "N", "O", "S", "U"]  # removidas antes de gravar

# Gera CSVs de diagnóstico
DEBUG_DUMPS = False

# Caminho do JSON de aliases (se quiser usar arquivo externo)
# Dica: você também pode usar apenas os EMBEDDED_ALIASES no pipeline/run
DEFAULT_ALIASES_PATH = "aliases_ipdo_to_db.json"


@dataclass
class LoadParams:
    excel_source: Any                 # path local OU BytesIO
    file_date: date                   # <-- CAMPO CORRETAMENTE TIPADO
    aliases_path: Optional[str] = DEFAULT_ALIASES_PATH
    embedded_aliases: Optional[dict] = None
    sheet_name: Optional[str | int] = "auto"
    start_row: int = START_ROW
    end_row: int = END_ROW
    usecols: str = USECOLS
    replace_table: bool = False
    upsert_by_day: bool = True
    debug: bool = DEBUG_DUMPS



class NameMatcher:
    def __init__(self, conn):
        # Lê nome_posto (nome e nome_decomp) e constrói chaves normalizadas
        try:
            df = pd.read_sql(
                text(f'SELECT cod_posto, nome, nome_decomp FROM "{NOME_POSTO_SCHEMA}"."{NOME_POSTO_TABLE}"'),
                con=conn
            )
        except Exception:
            df = pd.read_sql(
                text(f'SELECT cod_posto, nome FROM "{NOME_POSTO_SCHEMA}"."{NOME_POSTO_TABLE}"'),
                con=conn
            )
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


def _ensure_destination_columns(conn) -> None:
    # Garante colunas 'data' e 'nome_decomp' na tabela destino
    ensure_column(conn, TARGET_SCHEMA, TARGET_TABLE, "data",
                  "[data] DATE NULL" if conn.dialect.name == "mssql" else '"data" DATE')
    ensure_column(conn, TARGET_SCHEMA, TARGET_TABLE, "nome_decomp",
                  "[nome_decomp] NVARCHAR(255) NULL" if conn.dialect.name == "mssql" else '"nome_decomp" TEXT')


def load_ipdo_posto(params: LoadParams) -> None:
    print("=" * 80)
    print(f"[info] Data do IPDO: {params.file_date} | Linhas {params.start_row}-{params.end_row} | Colunas {params.usecols}")

    # 1) Ler Excel (blocão K:V)
    df_block, used_sheet = read_ipdo_fixed_block_any_sheet(
        excel_source=params.excel_source,
        sheet_name=params.sheet_name,
        usecols=params.usecols,
        start_row=params.start_row,
        end_row=params.end_row,
    )
    if df_block.empty:
        raise RuntimeError("Bloco K:V nas linhas especificadas não encontrado.")
    print(f"[ok] Aba escolhida: {used_sheet}")

    if params.debug:
        save_csv("debug_ipdo_lido.csv", df_block)

    # 2) Limpar nomes (não filtra aqui além de TOTAL)
    def clean_name(v):
        if is_blank_or_nan(v):
            return None
        s = str(v).strip()
        return None if "TOTAL" in s.upper() else s

    df_block["nome"] = df_block["nome"].apply(clean_name)
    df_block = df_block[df_block["nome"].notna()].copy()

    # 3) Aliases
    aliases = Aliases(embedded=params.embedded_aliases, file_path=params.aliases_path)
    df_block["nome_mapeado"] = df_block["nome"].apply(aliases.apply)
    df_block["nome_norm"] = df_block["nome_mapeado"].apply(normalize_name)

    if params.debug:
        save_csv("debug_ipdo_pre_merge.csv", df_block)

    # 4) Match com banco
    conn_str = get_connection_string()
    with create_engine(conn_str).begin() as conn:
        matcher = NameMatcher(conn)
        matched, um_ipdo, um_db = matcher.match(df_block)

        if not um_ipdo.empty:
            save_csv("unmatched_ipdo_preview.csv",
                     um_ipdo, ["nome", "nome_mapeado", "nome_norm"] + [c for c in COLS_KV if c != "nome"])
            print(f"[warn] IPDO sem match: {len(um_ipdo)}")
        if not um_db.empty:
            save_csv("unmatched_db_preview.csv", um_db[["cod_posto", "nome", "nome_decomp"]].sort_values("nome"))

        if matched.empty:
            print("[warn] Nenhuma linha casada; nada será gravado.")
            print("=" * 80)
            return

        if params.debug:
            save_csv(
                "matched_preview.csv",
                matched[["cod_posto", "nome", "nome_mapeado", "nome_norm", "nome_db", "nome_decomp"] + [c for c in COLS_KV if c != "nome"]]
            )

        # 5) Limpar métricas
        clean_vertimento_column(matched)
        metric_cols = [c for c in COLS_KV if c != "nome" and c in matched.columns]
        to_numeric_metrics(matched, metric_cols)

        # 6) Monta saída
        df_out = matched[["cod_posto", "nome_mapeado", "nome_decomp"] + metric_cols].rename(
            columns={"nome_mapeado": "nome"}
        ).copy()
        df_out.insert(1, "data", pd.to_datetime(params.file_date))

        # remove linhas sem nenhuma métrica
        keep_metrics = [c for c in df_out.columns if c not in ("cod_posto", "nome", "nome_decomp", "data")]
        if keep_metrics:
            df_out = df_out.dropna(subset=keep_metrics, how="all")
        if COLS_DROP:
            df_out = df_out.drop(columns=COLS_DROP, errors="ignore")

        print(f"[ok] Linhas a gravar: {len(df_out)}")

        # 7) Escrita / Upsert
        _ensure_destination_columns(conn)
        full = qname(TARGET_SCHEMA, TARGET_TABLE, conn)

        if params.replace_table:
            print(f"[info] Substituindo {full} ...")
            df_out.to_sql(TARGET_TABLE, con=conn, schema=TARGET_SCHEMA, if_exists="replace", index=False, dtype={"data": SA_Date()})
        else:
            if params.upsert_by_day and not df_out.empty and table_exists(conn, TARGET_SCHEMA, TARGET_TABLE):
                cods = ", ".join(str(int(x)) for x in sorted(df_out["cod_posto"].unique()))
                if conn.dialect.name == "mssql":
                    conn.execute(text(f"DELETE FROM {full} WHERE [data] = :d AND cod_posto IN ({cods})"),
                                 {"d": params.file_date})
                else:
                    conn.execute(text(f"DELETE FROM {full} WHERE \"data\" = :d AND cod_posto IN ({cods})"),
                                 {"d": params.file_date})
            print(f"[info] Gravando (append) em {full} ...")
            df_out.to_sql(TARGET_TABLE, con=conn, schema=TARGET_SCHEMA, if_exists="append", index=False, dtype={"data": SA_Date()})

        ensure_indices(conn, TARGET_SCHEMA, TARGET_TABLE)

    print(f"[sucesso] Tabela escrita: {TARGET_SCHEMA}.{TARGET_TABLE}")
    print("=" * 80)
