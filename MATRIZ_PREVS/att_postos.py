# att_postos.py
from __future__ import annotations

import os
import re
import zipfile
from typing import List, Tuple, Optional
from xml.etree import ElementTree as ET

import numpy as np
import pandas as pd
from sqlalchemy import create_engine, text

import config  # deve expor CONNECTION_STRING_URCA

# =========================
# Configurações
# =========================
XLSX_PATH = r"C:\Users\FelipeTartaroPereira\Downloads\PRODUTIBILIDADES.xlsx"
# None => usa a primeira aba visível (quando possível); para fallback ZIP usamos a 1ª worksheet (sheet1.xml)
SHEET_NAME: Optional[str | int] = None

# Dados começam na linha 5 do Excel (1-indexado)
FIRST_DATA_ROW = 5  # ignora linhas 1..4

# 1=SE, 2=S, 3=N, 4=NE — blocos de 3 colunas por subsistema
BLOCKS: list[tuple[str, int]] = [
    ("A:C", 1),  # SE
    ("E:G", 2),  # S
    ("I:K", 3),  # N
    ("M:O", 4),  # NE
]

# =========================
# Utilitários de parsing
# =========================
def _to_int_safe(v) -> Optional[int]:
    if pd.isna(v):
        return None
    try:
        s = str(v).strip()
        s = re.sub(r"[^\d\-+]", "", s)
        return int(s) if s != "" else None
    except Exception:
        return None

def _to_float_comma_safe(v) -> Optional[float]:
    """Aceita '123,45' ou '123.45'. Trata milhares BR '1.234,56' -> 1234.56."""
    if pd.isna(v):
        return None
    s = str(v).strip()
    if s == "":
        return None
    if s.count(",") == 1 and s.count(".") >= 1:
        s = s.replace(".", "").replace(",", ".")
    else:
        s = s.replace(",", ".")
    try:
        return float(s)
    except Exception:
        return None

# =========================
# Leitura: pandas/openpyxl -> fallback ZIP-XML
# =========================
def _available_engines_for(path: str) -> list[str]:
    engines = []
    # calamine (opcional — se instalado, ótimo)
    try:
        import calamine  # noqa: F401
        engines.append("calamine")
    except Exception:
        pass
    # openpyxl quase sempre presente
    try:
        import openpyxl  # noqa: F401
        engines.append("openpyxl")
    except Exception:
        pass
    # .xlsb (se for o caso)
    if os.path.splitext(path)[1].lower() == ".xlsb":
        try:
            import pyxlsb  # noqa: F401
            engines.append("pyxlsb")
        except Exception:
            pass
    return engines or ["openpyxl"]

def _open_with_pandas_excelfile(path: str) -> tuple[pd.ExcelFile | None, str | None, list[str]]:
    errors = []
    for eng in _available_engines_for(path):
        try:
            xf = pd.ExcelFile(path, engine=eng)
            return xf, eng, xf.sheet_names
        except Exception as e:
            errors.append(f"{eng}: {type(e).__name__}: {e}")
    print("[warn] Falha ao abrir com pandas.ExcelFile:")
    for err in errors:
        print("   -", err)
    return None, None, []

def _resolve_sheet_name_from_list(sheet_names: list[str], desired: Optional[str | int]) -> str:
    if not sheet_names:
        raise RuntimeError("Nenhuma aba detectada (via pandas).")
    if desired is None:
        return sheet_names[0]
    if isinstance(desired, int):
        if desired < 0 or desired >= len(sheet_names):
            raise ValueError(f"Índice de aba {desired} inválido; existem {len(sheet_names)} abas: {sheet_names}")
        return sheet_names[desired]
    if desired not in sheet_names:
        raise ValueError(f"Aba '{desired}' não encontrada. Abas: {sheet_names}")
    return desired

def _read_blocks_with_pandas(path: str, engine: str, sheet_name: str) -> list[pd.DataFrame]:
    frames: List[pd.DataFrame] = []
    for cols, ss in BLOCKS:
        df = pd.read_excel(
            path,
            sheet_name=sheet_name,
            usecols=cols,
            header=None,                 # sem cabeçalho
            skiprows=FIRST_DATA_ROW - 1, # pula linhas 1..(FIRST_DATA_ROW-1)
            engine=engine
        ).copy()

        if df.shape[1] != 3:
            raise ValueError(f"Bloco {cols} na aba '{sheet_name}' retornou {df.shape[1]} colunas (esperado=3).")

        df.columns = ["cod_posto_raw", "nome_raw", "produtibilidade_raw"]
        df = df.dropna(how="all")

        df["cod_posto"] = df["cod_posto_raw"].apply(_to_int_safe)
        df["nome"] = df["nome_raw"].astype(str).str.strip().replace({"nan": None, "None": None, "": None})
        df["produtibilidade"] = df["produtibilidade_raw"].apply(_to_float_comma_safe)
        df["subsistema"] = ss

        df = df.loc[df["cod_posto"].notna() & df["nome"].notna(), ["cod_posto", "nome", "produtibilidade", "subsistema"]]
        frames.append(df)
    return frames

# --- Fallback de verdade: lê sheet1.xml/sharedStrings.xml direto do ZIP ---
def _col_to_num(col: str) -> int:
    col = col.strip().upper()
    acc = 0
    for ch in col:
        acc = acc * 26 + (ord(ch) - 64)
    return acc

def _num_to_col(n: int) -> str:
    s = ""
    while n > 0:
        n, r = divmod(n - 1, 26)
        s = chr(65 + r) + s
    return s

def _read_blocks_from_broken_xlsx_zip(path: str) -> list[pd.DataFrame]:
    with zipfile.ZipFile(path) as z:
        # pega a primeira worksheet existente no zip
        ws_files = [n for n in z.namelist() if n.startswith("xl/worksheets/") and n.endswith(".xml")]
        if not ws_files:
            raise RuntimeError("Nenhum worksheet XML encontrado no ZIP.")
        ws_name = sorted(ws_files)[0]  # sheet1.xml
        sheetxml = z.read(ws_name)

        shared_texts: list[str] = []
        if "xl/sharedStrings.xml" in z.namelist():
            shared = z.read("xl/sharedStrings.xml")
            shared_root = ET.fromstring(shared)
            for si in shared_root.findall('.//{*}si'):
                parts = [t.text or "" for t in si.findall('.//{*}t')]
                shared_texts.append("".join(parts))

        # parse células
        root = ET.fromstring(sheetxml)
        cells: dict[tuple[str, int], Optional[str]] = {}
        max_row = 0
        for c in root.findall('.//{*}c'):
            ref = c.attrib.get('r')  # ex.: A1
            if not ref:
                continue
            m = re.match(r"([A-Z]+)(\d+)", ref)
            if not m:
                continue
            col_letters, row_num = m.group(1), int(m.group(2))
            t = c.attrib.get('t')
            v = c.find('{*}v')
            val = v.text if v is not None else None
            if t == 's' and val is not None:
                try:
                    val = shared_texts[int(val)]
                except Exception:
                    pass
            cells[(col_letters, row_num)] = val
            if row_num > max_row:
                max_row = row_num

        frames: List[pd.DataFrame] = []
        for col_range, ss in BLOCKS:
            left, right = [s.strip() for s in col_range.split(":")]
            cols = [_num_to_col(n) for n in range(_col_to_num(left), _col_to_num(right) + 1)]

            rows_data: list[list[Optional[str]]] = []
            for r in range(FIRST_DATA_ROW, max_row + 1):
                vals = [cells.get((c, r)) for c in cols]
                if all(v in (None, "") for v in vals):
                    continue
                rows_data.append(vals)

            if not rows_data:
                df = pd.DataFrame(columns=["cod_posto", "nome", "produtibilidade", "subsistema"])
            else:
                df = pd.DataFrame(rows_data, columns=["cod_posto_raw", "nome_raw", "produtibilidade_raw"])
                df["cod_posto"] = df["cod_posto_raw"].apply(_to_int_safe)
                df["nome"] = df["nome_raw"].astype(str).str.strip().replace({"nan": None, "None": None, "": None})
                df["produtibilidade"] = df["produtibilidade_raw"].apply(_to_float_comma_safe)
                df["subsistema"] = ss
                df = df.loc[df["cod_posto"].notna() & df["nome"].notna(), ["cod_posto", "nome", "produtibilidade", "subsistema"]]

            frames.append(df)
        return frames

def carregar_planilha_postos(xlsx_path: str, sheet_name: Optional[str | int]) -> pd.DataFrame:
    if not os.path.exists(xlsx_path):
        raise FileNotFoundError(f"Arquivo não encontrado: {xlsx_path}")
    if xlsx_path.lower().endswith((".csv", ".txt")):
        raise ValueError("CSV/TXT não é suportado neste layout por blocos.")

    # 1) tenta pandas.ExcelFile (com engines disponíveis)
    xf, eng, sheet_names = _open_with_pandas_excelfile(xlsx_path)
    frames: List[pd.DataFrame] = []

    if xf and sheet_names:
        target = _resolve_sheet_name_from_list(sheet_names, sheet_name)
        print(f"[info] Engine Excel: {eng}")
        print(f"[info] Abas: {sheet_names}")
        print(f"[info] Usando a aba: {target}")
        frames = _read_blocks_with_pandas(xlsx_path, eng, target)
    else:
        # 2) fallback manual: ZIP-XML (Sheet1)
        print("[info] Fallback ZIP-XML: lendo xl/worksheets/sheet1.xml diretamente.")
        frames = _read_blocks_from_broken_xlsx_zip(xlsx_path)

    if not frames:
        raise ValueError("Nenhum bloco válido foi lido da planilha.")

    out = pd.concat(frames, ignore_index=True)
    # Duplicatas por cod_posto entre blocos
    dup = out[out.duplicated(subset=["cod_posto"], keep=False)].sort_values("cod_posto")
    if not dup.empty:
        print("[warn] cod_posto duplicado em blocos diferentes (mantendo a primeira ocorrência):")
        for cod in dup["cod_posto"].unique():
            print(dup[dup["cod_posto"] == cod])

    out = out.drop_duplicates(subset=["cod_posto"], keep="first").reset_index(drop=True)

    # Tipos finais
    out["cod_posto"] = out["cod_posto"].astype(int)
    out["subsistema"] = out["subsistema"].astype(int)
    return out

# =========================
# Persistência no banco
# =========================
def sincronizar_urca_posto(df: pd.DataFrame) -> None:
    """
    - Insere novas linhas quando cod_posto não existe (demais campos NULL, exceto subsistema).
    - NÃO sobrescreve cod_posto, nome, produtibilidade existentes (loga conflitos).
    - Atualiza subsistema se NULL ou diferente.
    """
    engine = create_engine(config.CONNECTION_STRING_URCA, fast_executemany=True)

    with engine.begin() as conn:
        existing = pd.read_sql(
            text("SELECT cod_posto, nome, produtibilidade, subsistema FROM urca.posto"),
            conn
        )
        ex_map = {}
        if not existing.empty:
            existing["cod_posto"] = existing["cod_posto"].astype(int)
            ex_map = existing.set_index("cod_posto").to_dict(orient="index")

        inserts: List[Tuple] = []
        updates: List[Tuple] = []
        conflitos_nome: List[Tuple[int, str, str]] = []
        conflitos_prod: List[Tuple[int, Optional[float], Optional[float]]] = []

        for _, row in df.iterrows():
            cod = int(row["cod_posto"])
            nome_plan = row["nome"]
            prod_plan = row["produtibilidade"]
            ss_plan = int(row["subsistema"])

            if cod not in ex_map:
                inserts.append((
                    cod, nome_plan, prod_plan,
                    None, None, ss_plan, None, None, None, None
                ))
            else:
                ex = ex_map[cod]
                nome_db = ex.get("nome")
                prod_db = ex.get("produtibilidade")
                ss_db = ex.get("subsistema")

                # Conflitos — não sobrescrever
                if nome_db is not None and nome_plan is not None and str(nome_db).strip() != str(nome_plan).strip():
                    conflitos_nome.append((cod, str(nome_db), str(nome_plan)))

                if prod_plan is not None and prod_db is not None:
                    if not np.isclose(float(prod_db), float(prod_plan), rtol=0, atol=1e-9):
                        conflitos_prod.append((cod, float(prod_db), float(prod_plan)))
                elif (prod_plan is None) != (prod_db is None):
                    conflitos_prod.append((
                        cod,
                        None if prod_db is None else float(prod_db),
                        None if prod_plan is None else float(prod_plan)
                    ))

                # Atualiza apenas subsistema (se nulo ou diferente)
                if ss_plan is not None and (ss_db is None or int(ss_db) != ss_plan):
                    updates.append((ss_plan, cod))

        if inserts:
            conn.execute(
                text("""
                    INSERT INTO urca.posto
                    (cod_posto, nome, produtibilidade, bacia, ree, subsistema,
                     calculo_simples, latitude, longitude, cod_psat)
                    VALUES (:cod_posto, :nome, :produtibilidade, :bacia, :ree, :subsistema,
                            :calculo_simples, :latitude, :longitude, :cod_psat)
                """),
                [
                    {
                        "cod_posto": t[0], "nome": t[1], "produtibilidade": t[2],
                        "bacia": t[3], "ree": t[4], "subsistema": t[5],
                        "calculo_simples": t[6], "latitude": t[7], "longitude": t[8], "cod_psat": t[9],
                    } for t in inserts
                ]
            )

        if updates:
            conn.execute(
                text("""
                    UPDATE urca.posto
                       SET subsistema = :subsistema
                     WHERE cod_posto = :cod_posto
                """),
                [{"subsistema": ss, "cod_posto": cod} for (ss, cod) in updates]
            )

    # Logs
    print(f"[ok] Linhas novas inseridas: {len(inserts)}")
    if inserts:
        print("  -> cod_posto inseridos:", [t[0] for t in inserts])
    print(f"[ok] Registros com subsistema atualizado: {len(updates)}")
    if updates:
        print("  -> cod_posto atualizados:", [cod for (_, cod) in updates])
    if conflitos_nome:
        print("[warn] Conflitos de NOME (não alterado no banco):")
        for cod, db_name, plan_name in conflitos_nome:
            print(f"  cod_posto={cod}: banco='{db_name}' vs planilha='{plan_name}'")
    if conflitos_prod:
        print("[warn] Conflitos de PRODUTIBILIDADE (não alterado no banco):")
        for cod, db_val, plan_val in conflitos_prod:
            print(f"  cod_posto={cod}: banco={db_val} vs planilha={plan_val}")

# =========================
# Main
# =========================
def main() -> None:
    df = carregar_planilha_postos(XLSX_PATH, SHEET_NAME)
    if df.empty:
        print("[erro] Nenhum dado válido encontrado na planilha.")
        return
    sincronizar_urca_posto(df)

if __name__ == "__main__":
    main()
