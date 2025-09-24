# excel_reader.py
from __future__ import annotations

import pandas as pd
from typing import Tuple, List, Any

from utils import is_blank_or_nan
from settings import COLS_KV


def _resolve_sheet_name(xls: pd.ExcelFile, sheet_name: str | int | None) -> List[str]:
    names = xls.sheet_names
    if sheet_name == "auto":
        return names
    if isinstance(sheet_name, int) and 0 <= sheet_name < len(names):
        return [names[sheet_name]]
    if isinstance(sheet_name, str) and sheet_name in names:
        return [sheet_name]
    return names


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
            xls, sheet_name=sheet, usecols=usecols,
            header=None, skiprows=start_row_1b - 1, nrows=nrows,
            engine="openpyxl", dtype=str
        )
    except Exception as e:
        print(f"[warn] Aba '{sheet}' ignorada: {e}")
        return pd.DataFrame()

    if df.empty or df.shape[1] != len(COLS_KV):
        return pd.DataFrame()

    df.columns = COLS_KV
    # limpa "nan" textual e espaços; NÃO filtra nomes aqui
    df = df.applymap(lambda x: None if is_blank_or_nan(x) else str(x).strip())
    return df


def read_ipdo_fixed_block_any_sheet(
    excel_source: Any,
    sheet_name: str | int | None,
    usecols: str,
    start_row: int,
    end_row: int
) -> Tuple[pd.DataFrame, str]:
    xls = pd.ExcelFile(excel_source, engine="openpyxl")
    candidates = _resolve_sheet_name(xls, sheet_name)

    best_df = pd.DataFrame()
    best_sheet = ""
    best_score = -1

    for sh in candidates:
        df = _read_fixed_block(xls, sh, usecols, start_row, end_row)
        if df.empty:
            continue
        nomes = df["nome"]
        n_valid = int((~nomes.isna()).sum())
        n_total_lines = int(nomes.fillna("").str.upper().str.contains(r"\bTOTAL\b", na=False).sum())
        score = n_valid - n_total_lines
        print(f"[debug] Aba '{sh}': linhas={df.shape[0]} | nomes!=NULL={n_valid} | score={score}")
        if score > best_score:
            best_score, best_df, best_sheet = score, df.copy(), sh

    return best_df, best_sheet
