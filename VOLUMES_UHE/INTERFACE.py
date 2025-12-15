# -*- coding: utf-8 -*-
# volumes_uhe_gui.py (versão com "Forçar IPDO D-1")
# - RDH é a base: começamos com N dias (até ontem) por posto.
# - Se IPDO marcado:
#       * Padrão (forçar=False): adiciona D-1 (ontem) e remove 1 RDH mais antigo (mantém N).
#       * Forçar=True: substitui o RDH de D-1 pelo IPDO (não muda N).
# - Se NÍVEIS DESSEM marcado: adiciona HOJE e remove mais 1 RDH mais antigo (mantém N).
# - Caso um posto não tenha IPDO/NÍVEIS, não remove RDH para ele (N permanece).
# - Itaipu (RDH 266 / DECOMP 66): usa somente RDH nível (cota->% peça-linear).
# - Classificação RESERVATÓRIO × FIO D’ÁGUA é feita por COD_DECOMP (planilha), com mapeamentos para RDH.
# - Fio d’água é sempre escrito como 0,00 no CSV (independente de a linha ser DECOMP ou RDH).
# - Otimizações: SQL SARGable (+NOLOCK, LOCK_TIMEOUT), detecção de colunas IPDO em cache, projeção vetorizada,
#   escrita CSV em bloco, logs detalhados com tempos.

from __future__ import annotations

import os
import sys
import time
import shutil
import locale
import unicodedata
from pathlib import Path
from datetime import datetime
from typing import Dict, Optional, Tuple, List, Any

import numpy as np
import pandas as pd
from sqlalchemy import create_engine, text

# --- GUI ---
import tkinter as tk
from tkinter import ttk, messagebox

# Forçar PyInstaller a levar dependências dinâmicas
try:
    import pyodbc  # noqa
except Exception:
    pass
for _m in ["sqlalchemy.dialects.mssql", "sqlalchemy.dialects.mssql.pyodbc"]:
    try:
        __import__(_m)
    except Exception:
        pass
try:
    import sklearn  # noqa
except Exception:
    pass

# =======================
# Paths
# =======================
def _base_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    try:
        return Path(__file__).resolve().parent
    except NameError:
        return Path.cwd()

FOLDER_PATH = _base_dir()
EXCEL_RESERVATORIOS = FOLDER_PATH / "RESERVATORIOS.xlsx"
CSV_ENTRADA         = FOLDER_PATH / "volume_uhe_modelo.csv"
OUT_DIR             = FOLDER_PATH / "out"
CSV_SAIDA           = OUT_DIR / "volume_uhe.csv"
XLS_DIAG            = OUT_DIR / "diagnostico_projecao.xlsx"

# Destino dinâmico para cópia
_home = Path(os.environ.get("USERPROFILE", Path.home())).resolve()
_destino_padrao = (_home / "Urca Energia Participações Ltda" /
                   "Urca Energia - Geral" / "_Preços 2025" / "dadger_rvx_weol")
onedrive_candidates: List[Path] = []
for env in ("OneDriveCommercial", "OneDrive", "OneDriveConsumer"):
    p = os.environ.get(env)
    if p:
        base = Path(p).resolve()
        onedrive_candidates += [
            base / "Urca Energia - Geral" / "_Preços 2025" / "dadger_rvx_weol",
            base / "Urca Energia Participações Ltda" / "Urca Energia - Geral" / "_Preços 2025" / "dadger_rvx_weol",
        ]
DESTINO_BASE_DADGER = next((p for p in onedrive_candidates if p.exists()), _destino_padrao)

# ============
# Conexão
# ============
try:
    import config  # expõe CONNECTION_STRING_URCA
except Exception as e:
    raise RuntimeError("Arquivo 'config.py' com CONNECTION_STRING_URCA não encontrado.") from e

# =======================
# Mapeamentos e constantes
# =======================
MAP_RDH_TO_DECOMP: Dict[int, int] = {
    1: 1, 6: 6, 7: 7, 14: 14, 17: 17, 18: 18, 251: 21, 22: 20, 24: 24, 25: 25,
    206: 26, 207: 27, 205: 29, 209: 30, 31: 31, 33: 33, 237: 37, 240: 40, 243: 43,
    34: 34, 47: 47, 49: 49, 61: 61, 117: 117, 118: 118, 120: 120, 121: 121,
    122: 122, 123: 123, 202: 124, 263: 135, 255: 148, 155: 155, 156: 156,
    158: 162, 23: 203, 270: 251, 257: 257, 145: 276, 227: 227, 278: 278,
    279: 279, 99: 290, 247: 311, 57: 57, 71: 71, 73: 73, 74: 74, 76: 76,
    77: 77, 215: 86, 89: 89, 88: 88, 216: 90, 217: 91, 93: 93, 286: 95,
    110: 110, 111: 111, 115: 115, 169: 169, 172: 172, 254: 189, 190: 190,
    277: 272, 275: 275, 269: 277, 266: 66  # Itaipu
}
MAP_DECOMP_TO_RDH: Dict[int, int] = {v: k for k, v in MAP_RDH_TO_DECOMP.items()}

ITAIPU_RDH = 266
ITAIPU_DECOMP = MAP_RDH_TO_DECOMP[ITAIPU_RDH]
ITAIPU_COTA_MAX = 220.3
ITAIPU_COTA_MIN = 219.0
ITAIPU_SPAN = ITAIPU_COTA_MAX - ITAIPU_COTA_MIN

# =======================
# Datas
# =======================
def hoje() -> pd.Timestamp:
    return pd.to_datetime(datetime.today().date())

def ontem() -> pd.Timestamp:
    return hoje() - pd.Timedelta(days=1)

def proxima_sexta(ref: Optional[pd.Timestamp] = None) -> pd.Timestamp:
    ref = hoje() if ref is None else pd.to_datetime(ref)
    delta = (4 - ref.weekday() + 7) % 7
    if delta == 0:
        delta = 7
    return ref + pd.Timedelta(days=delta)

def parse_date_safe(s: str) -> Optional[pd.Timestamp]:
    try:
        return pd.to_datetime(s).normalize()
    except Exception:
        return None

# =======================
# Helpers
# =======================
def _strip_accents(s) -> str:
    if s is None or (isinstance(s, float) and pd.isna(s)):
        return ""
    try:
        s = str(s)
    except Exception:
        return ""
    try:
        return "".join(ch for ch in unicodedata.normalize("NFKD", s) if not unicodedata.combining(ch))
    except TypeError:
        return ""

def is_fio_dagua(tipo_norm: str) -> bool:
    t = (tipo_norm or "").replace("’", "'")
    return ("fio d'agua" in t) or ("fio dagua" in t)

def clamp_pct(x: Any) -> float:
    try:
        v = float(x)
    except Exception:
        return np.nan
    if np.isnan(v):
        return np.nan
    return 0.0 if v < 0 else (100.0 if v > 100 else v)

def itaipu_cota_to_pct_piecewise(cota: Any) -> float:
    try:
        c = float(cota)
    except Exception:
        return np.nan
    if np.isnan(c) or ITAIPU_SPAN <= 0:
        return np.nan
    if c <= ITAIPU_COTA_MIN:
        return 0.0
    if c >= ITAIPU_COTA_MAX:
        return 100.0
    return clamp_pct(((c - ITAIPU_COTA_MIN) / ITAIPU_SPAN) * 100.0)

def delta_medio_por_dia(datas: pd.Series, valores: pd.Series) -> float:
    s = pd.DataFrame({"data": pd.to_datetime(datas), "valor": pd.to_numeric(valores, errors="coerce")})
    s = s.dropna().sort_values("data", kind="mergesort")
    if len(s) < 2:
        return 0.0
    dias = (s["data"] - s["data"].shift(1)).dt.days
    deltas = s["valor"] - s["valor"].shift(1)
    mask = dias > 0
    if not mask.any():
        return 0.0
    inc_por_dia = deltas[mask] / dias[mask]
    return float(inc_por_dia.mean())

# =======================
# Banco (SARGable + cache)
# =======================
from functools import lru_cache

@lru_cache(maxsize=1)
def _ipdo_cols(engine) -> Tuple[str, str]:
    """
    Descobre dinamicamente as colunas de código e valor em urca.ipdo_posto.
    Preferências:
      - Código: cod_decomp > cod_posto > cod > posto
      - Valor:  Volume > valor > nivel (inclui variações com acento)
    Retorna (coluna_codigo, coluna_valor) já prontos para usar no SELECT.
    """
    probe = text("""
        SET NOCOUNT ON;
        SELECT c.name AS col
        FROM sys.columns c
        INNER JOIN sys.objects o ON o.object_id = c.object_id
        WHERE o.name = 'ipdo_posto' AND o.type = 'U'
    """)
    cols = {str(r).lower(): str(r) for r in pd.read_sql(probe, engine)['col']}  # map lower->original

    # Preferência para coluna de código (usa o nome original ao retornar)
    code_prefs = ["cod_decomp", "cod_posto", "cod", "posto"]
    code_col = next((cols[k] for k in code_prefs if k in cols), None)

    # Preferência para coluna de valor — agora prioriza 'Volume'
    value_prefs = ["volume", "valor", "nível", "[nível]", "nivel"]
    value_col = next((cols[k] for k in value_prefs if k in cols), None)

    # Fallbacks seguros
    if code_col is None:
        code_col = "cod_decomp"
    if value_col is None:
        value_col = "Volume" if "volume" in cols else ("valor" if "valor" in cols else "nivel")

    return code_col, value_col


def carregar_rdh(conn, data_ini: pd.Timestamp, data_fim_inclusivo: pd.Timestamp) -> pd.DataFrame:
    q = text("""
        SET NOCOUNT ON;
        SELECT cod_posto, data, valor
        FROM urca.rdh WITH (NOLOCK)
        WHERE LOWER(tipo) LIKE 'volume%%'
          AND cod_posto <> 266
          AND data >= :ini AND data < :fim_plus
    """)
    fim_plus = (pd.to_datetime(data_fim_inclusivo) + pd.Timedelta(days=1))
    df = pd.read_sql(q, conn, params={"ini": data_ini, "fim_plus": fim_plus}, dtype={"cod_posto": "int32"})
    if df.empty:
        return df
    df["data"] = pd.to_datetime(df["data"]).dt.normalize()
    df["valor"] = pd.to_numeric(df["valor"], errors="coerce").apply(clamp_pct)
    df["origem"] = "RDH"
    return df


def carregar_rdh_itaipu_nivel(conn, data_ini: pd.Timestamp, data_fim_inclusivo: pd.Timestamp) -> pd.DataFrame:
    q = text("""
        SET NOCOUNT ON;
        SELECT cod_posto, data, valor
        FROM urca.rdh WITH (NOLOCK)
        WHERE tipo = 'nivel'
          AND cod_posto = 266
          AND data >= :ini AND data < :fim_plus
    """)
    fim_plus = (pd.to_datetime(data_fim_inclusivo) + pd.Timedelta(days=1))
    df = pd.read_sql(q, conn, params={"ini": data_ini, "fim_plus": fim_plus}, dtype={"cod_posto": "int32"})
    if df.empty:
        return df
    df["data"] = pd.to_datetime(df["data"]).dt.normalize()
    df["valor"] = pd.to_numeric(df["valor"], errors="coerce")
    df["origem"] = "RDH_NIVEL"
    return df

def carregar_ipdo_ontem(conn) -> pd.DataFrame:
    d0 = ontem().normalize()
    d1 = d0 + pd.Timedelta(days=1)
    cod_col, val_col = _ipdo_cols(conn)
    sql = f"""
        SET NOCOUNT ON;
        SELECT CAST({cod_col} AS int) AS cod_decomp,
               CAST(CAST(data AS datetime) AS date) AS data,
               AVG(CAST({val_col} AS float)) AS ipdo_prev
        FROM urca.ipdo_posto WITH (NOLOCK)
        WHERE data >= :d0 AND data < :d1
        GROUP BY CAST({cod_col} AS int), CAST(CAST(data AS datetime) AS date)
    """
    df = pd.read_sql(text(sql), conn, params={"d0": d0, "d1": d1}, dtype={"cod_decomp": "int32"})
    if df.empty:
        return df
    df["data"] = pd.to_datetime(df["data"]).dt.normalize()
    df["ipdo_prev"] = pd.to_numeric(df["ipdo_prev"], errors="coerce").apply(clamp_pct)
    # exclui Itaipu (66) explicitamente
    df = df[df["cod_decomp"].astype(int) != ITAIPU_DECOMP]
    return df

def carregar_niveis_hoje(conn) -> pd.DataFrame:
    d0 = hoje().normalize()
    d1 = d0 + pd.Timedelta(days=1)
    q = text("""
        SET NOCOUNT ON;
        SELECT CAST(cod_decomp AS int) AS cod_decomp,
               CAST(CAST(data AS datetime) AS date) AS data,
               AVG(CAST(nivel AS float)) AS nivel
        FROM urca.niveis_dessem WITH (NOLOCK)
        WHERE data >= :d0 AND data < :d1
        GROUP BY CAST(cod_decomp AS int), CAST(CAST(data AS datetime) AS date)
    """)
    df = pd.read_sql(q, conn, params={"d0": d0, "d1": d1}, dtype={"cod_decomp": "int32"})
    if df.empty:
        return df
    df["data"] = pd.to_datetime(df["data"]).dt.normalize()
    df["nivel"] = pd.to_numeric(df["nivel"], errors="coerce")
    return df

# =======================
# Excel base (robusto) — sempre por COD_DECOMP
# =======================
def carregar_excel_reservatorios(path: Path) -> pd.DataFrame:
    df = pd.read_excel(path)
    cols_norm = {c: str(c).strip().lower() for c in df.columns}

    # Ordem de preferência explícita p/ COD_DECOMP (evita confundir com "posto"/"cod_posto")
    prefer = ["cod_decomp", "código decomp", "codigo_decomp", "codigo decomp", "código", "codigo", "cod"]
    cod_col = None
    for p in prefer:
        for k, v in cols_norm.items():
            if v == p:
                cod_col = k
                break
        if cod_col is not None:
            break
    # fallback (último recurso): se nada encontrado, tenta algo que contenha 'decomp'
    if cod_col is None:
        for k, v in cols_norm.items():
            if "decomp" in v:
                cod_col = k
                break
    # se ainda não achou, usa a primeira coluna
    if cod_col is None:
        cod_col = df.columns[0]

    # Coluna do tipo/classificação
    candidatos_tipo = [k for k, v in cols_norm.items()
                       if v in ("tipo_posto", "tipo", "classificacao", "classificação", "classe")]
    tipo_col = candidatos_tipo[0] if candidatos_tipo else (df.columns[1] if len(df.columns) > 1 else df.columns[0])

    df = df[[cod_col, tipo_col]].copy()
    df.columns = ["cod_decomp", "tipo_posto"]
    df["cod_decomp"] = pd.to_numeric(df["cod_decomp"], errors="coerce").astype("Int64")
    df["tipo_posto"] = df["tipo_posto"].astype(str).fillna("")
    df["tipo_norm"] = (
        df["tipo_posto"]
        .str.normalize("NFKD").str.encode("ascii", errors="ignore").str.decode("ascii")
        .str.lower()
    )
    return df

def obter_sets_reservatorios(df_excel: pd.DataFrame) -> Tuple[set[int], set[int], Dict[int, str], set[int], set[int]]:
    """
    Interpreta o Excel por COD_DECOMP e retorna:
      - reserv_decomp_set: DECOMP que são reservatórios
      - reserv_rdh_set:    RDH correspondentes (via MAP_DECOMP_TO_RDH)
      - tipo_by_decomp:    mapa DECOMP -> tipo normalizado
      - fio_decomp_set:    DECOMP que são fio d'água
      - fio_rdh_set:       RDH correspondentes aos fio d'água
    """
    df_ok = df_excel.dropna(subset=["cod_decomp"]).copy()
    df_ok["cod_decomp"] = df_ok["cod_decomp"].astype(int)

    tipo_by_decomp = dict(zip(df_ok["cod_decomp"], df_ok["tipo_norm"]))

    reserv_decomp = {c for c, t in tipo_by_decomp.items() if not is_fio_dagua(t)}
    fio_decomp    = {c for c, t in tipo_by_decomp.items() if     is_fio_dagua(t)}

    reserv_rdh = {MAP_DECOMP_TO_RDH.get(d) for d in reserv_decomp if d in MAP_DECOMP_TO_RDH}
    fio_rdh    = {MAP_DECOMP_TO_RDH.get(d) for d in fio_decomp    if d in MAP_DECOMP_TO_RDH}
    reserv_rdh = {r for r in reserv_rdh if r is not None}
    fio_rdh    = {r for r in fio_rdh    if r is not None}

    return set(reserv_decomp), set(reserv_rdh), tipo_by_decomp, set(fio_decomp), set(fio_rdh)

# =======================
# Composição da janela N por posto
# =======================
def compor_janela_por_posto(
    df_rdh: pd.DataFrame,
    df_ipdo_ontem: Optional[pd.DataFrame],
    df_niveis_hoje: Optional[pd.DataFrame],
    ndias: int,
    allowed_rdh: set[int],
    allowed_decomp: set[int],
    force_ipdo: bool = False,
    log_cb=None
) -> pd.DataFrame:
    """
    Mantém, por posto, len_final == len_base (len dos N RDH mais recentes até ontem).
    - IPDO (D-1):
        * force_ipdo=True:
              se já existe RDH em D-1 => REPLACE (não muda len)
              se não existe RDH em D-1 => ADD 1 (D-1) e REMOVE 1 RDH mais antigo
        * force_ipdo=False (padrão):
              ADD 1 (D-1) sempre que houver IPDO e REMOVE 1 RDH mais antigo (mantém N)
              (se já havia RDH em D-1, ficarão dois registros na mesma data; o sort estável garante que
               o último valor no dia seja o IPDO. O delta médio ignora intervalos de 0 dia.)
    - NÍVEIS (HOJE): se existir => ADD 1 extra (HOJE) e REMOVE 1 RDH mais antigo (mantém N)
    - Remove SEMPRE exatamente o número de extras realmente adicionados (replace não conta).
    """
    def log(msg: str):
        if log_cb: log_cb(msg)
        else: print(msg)

    if df_rdh is None or df_rdh.empty:
        return pd.DataFrame(columns=["cod_posto", "data", "valor", "origem"])

    # Filtra apenas RDH de postos reservatórios (não fio d'água) e normaliza
    df_rdh = df_rdh[df_rdh["cod_posto"].isin(allowed_rdh)].copy()
    if df_rdh.empty:
        return pd.DataFrame(columns=["cod_posto", "data", "valor", "origem"])

    df_rdh["data"]  = pd.to_datetime(df_rdh["data"]).dt.normalize()
    df_rdh["valor"] = pd.to_numeric(df_rdh["valor"], errors="coerce").apply(clamp_pct)

    d_ontem = ontem().normalize()
    d_hoje  = hoje().normalize()

    # Mapas de IPDO/NÍVEIS apenas para reservatórios (DECOMP)
    ipdo_map: Dict[int, float] = {}
    if df_ipdo_ontem is not None and not df_ipdo_ontem.empty:
        df_ip = df_ipdo_ontem[df_ipdo_ontem["cod_decomp"].isin(allowed_decomp)].copy()
        df_ip["ipdo_prev"] = pd.to_numeric(df_ip["ipdo_prev"], errors="coerce").apply(clamp_pct)
        ipdo_map = dict(zip(df_ip["cod_decomp"].astype(int), df_ip["ipdo_prev"].astype(float)))

    niveis_map: Dict[int, float] = {}
    if df_niveis_hoje is not None and not df_niveis_hoje.empty:
        df_nv = df_niveis_hoje[df_niveis_hoje["cod_decomp"].isin(allowed_decomp)].copy()
        df_nv["nivel"] = pd.to_numeric(df_nv["nivel"], errors="coerce")
        niveis_map = dict(zip(df_nv["cod_decomp"].astype(int), df_nv["nivel"].astype(float)))

    out_rows: List[Dict[str, Any]] = []
    n_ipdo_replace = 0
    n_ipdo_add     = 0
    n_niveis_add   = 0

    for cod_rdh, g_all in df_rdh.groupby("cod_posto", sort=False):
        if cod_rdh == ITAIPU_RDH:
            continue

        cod_decomp = MAP_RDH_TO_DECOMP.get(int(cod_rdh))
        if cod_decomp is None:
            continue

        # Base = N RDH mais recentes até ontem
        g_base = (g_all[g_all["data"] <= d_ontem]
                  .sort_values("data", kind="mergesort")
                  .tail(ndias)
                  .copy())
        if g_base.empty:
            continue

        len_base = len(g_base)
        g_base["origem"] = "RDH"

        extras: List[Dict[str, Any]] = []
        extras_added = 0

        # IPDO (D-1)
        if cod_decomp in ipdo_map:
            val_ipdo = clamp_pct(ipdo_map[cod_decomp])
            mask_d1  = (g_base["data"] == d_ontem)

            if mask_d1.any():
                if force_ipdo:
                    # Forçado: sobrescreve o RDH existente em D-1 (não altera o tamanho)
                    idx = int(mask_d1[mask_d1].index[0])
                    g_base.loc[idx, "valor"]  = val_ipdo
                    g_base.loc[idx, "origem"] = "IPDO_D-1_FORCADO"
                    n_ipdo_replace += 1
                    log(f"[ipdo] FORCE REPLACE D-1 RDH={cod_rdh} DECOMP={cod_decomp} data={d_ontem.date()} val={val_ipdo}")
                else:
                    # Padrão: adiciona um ponto extra em D-1
                    extras.append({"cod_posto": cod_rdh, "data": d_ontem, "valor": val_ipdo, "origem": "IPDO_D-1"})
                    extras_added += 1
                    n_ipdo_add += 1
                    log(f"[ipdo] ADD (no REPLACE) D-1 RDH={cod_rdh} DECOMP={cod_decomp} data={d_ontem.date()} val={val_ipdo}")
            else:
                # Não havia RDH em D-1: adiciona (vale para force ou não)
                extras.append({"cod_posto": cod_rdh, "data": d_ontem, "valor": val_ipdo, "origem": "IPDO_D-1"})
                extras_added += 1
                n_ipdo_add += 1
                log(f"[ipdo] ADD D-1 RDH={cod_rdh} DECOMP={cod_decomp} data={d_ontem.date()} val={val_ipdo}")

        # NÍVEIS (HOJE)
        if cod_decomp in niveis_map:
            val_nv = clamp_pct(niveis_map[cod_decomp])
            extras.append({"cod_posto": cod_rdh, "data": d_hoje, "valor": val_nv, "origem": "NIVEIS_HOJE"})
            extras_added += 1
            n_niveis_add += 1
            log(f"[niv]  ADD HOJE RDH={cod_rdh} DECOMP={cod_decomp} data={d_hoje.date()} val={val_nv}")

        # Remove do início da base exatamente 'extras_added' linhas
        if extras_added > 0 and len(g_base) > 0:
            k = min(extras_added, len(g_base))
            g_base = g_base.iloc[k:].copy()

        out_rows.extend(g_base.to_dict("records"))
        out_rows.extend(extras)

        if (len(g_base) + len(extras)) != len_base:
            log(f"[warn] N variou RDH={cod_rdh} (DECOMP={cod_decomp}): base={len_base} final={len(g_base)+len(extras)}")

    if not out_rows:
        return pd.DataFrame(columns=["cod_posto", "data", "valor", "origem"])

    df_out = pd.DataFrame(out_rows)
    df_out["data"]  = pd.to_datetime(df_out["data"]).dt.normalize()
    df_out["valor"] = pd.to_numeric(df_out["valor"], errors="coerce").apply(clamp_pct)
    df_out = df_out.sort_values(["cod_posto", "data"], kind="mergesort").reset_index(drop=True)

    log(f"[sum] IPDO replace: {n_ipdo_replace} | IPDO add: {n_ipdo_add} | NÍVEIS add: {n_niveis_add}")
    return df_out

def compor_janela_itaipu(
    df_rdh_itaipu_nivel: pd.DataFrame,   # RDH de nível (cota) para 266
    ndias: int,
    df_niveis_hoje: Optional[pd.DataFrame],  # niveis_dessem de hoje (cod_decomp=66 esperado)
    usar_niveis: bool,
    log_cb=None
) -> pd.DataFrame:
    """
    Itaipu (DECOMP 66 / RDH 266):
    - Base: N observações RDH (cota -> %) até ontem.
    - Se usar_niveis e houver DESSEM hoje para 66:
        * Adiciona HOJE como % (origem='NIVEIS_HOJE').
        * Se NÃO houver RDH em D-1 dentro da base, cria um ponto sintético em D-1:
              valor_% = média(último_%_RDH, dessem_%_hoje)
              origem  = 'ITAIPU_MEDIA_RDH_DESSEM'
        * Remove do início da base RDH exatamente o número de extras adicionados (1 ou 2) para manter N.
    Retorna DataFrame com colunas: cod_posto, data, valor_% (já em %), origem
    """
    def log(msg: str):
        if log_cb: log_cb(msg)
        else: print(msg)

    cols_out = ["cod_posto", "data", "valor_%", "origem"]
    if df_rdh_itaipu_nivel is None or df_rdh_itaipu_nivel.empty:
        return pd.DataFrame(columns=cols_out)

    d0 = ontem().normalize()
    d_hoje = hoje().normalize()

    df = (df_rdh_itaipu_nivel
          .dropna(subset=["data", "valor"])
          .copy())
    df["data"] = pd.to_datetime(df["data"]).dt.normalize()
    df = df[df["data"] <= d0]
    if df.empty:
        return pd.DataFrame(columns=cols_out)

    df["valor_%"] = df["valor"].apply(itaipu_cota_to_pct_piecewise)
    df["origem"] = "RDH_NIVEL"
    df["cod_posto"] = ITAIPU_RDH
    df_base = df.sort_values("data", kind="mergesort").tail(ndias).copy()
    len_base = len(df_base)

    extras: List[Dict[str, Any]] = []

    if usar_niveis and df_niveis_hoje is not None and not df_niveis_hoje.empty:
        row = df_niveis_hoje[df_niveis_hoje["cod_decomp"].astype(int) == ITAIPU_DECOMP]
        if not row.empty:
            dessem_pct = clamp_pct(float(row["nivel"].iloc[0]))
            extras.append({"cod_posto": ITAIPU_RDH, "data": d_hoje, "valor_%": dessem_pct, "origem": "NIVEIS_HOJE"})

            has_d_1 = (df_base["data"] == d0).any()
            if not has_d_1:
                ultimo_rdh_pct = float(df_base["valor_%"].iloc[-1])
                sint = clamp_pct((ultimo_rdh_pct + dessem_pct) / 2.0)
                extras.append({"cod_posto": ITAIPU_RDH, "data": d0, "valor_%": sint, "origem": "ITAIPU_MEDIA_RDH_DESSEM"})

    if extras:
        k = min(len(extras), len(df_base))
        df_base = df_base.iloc[k:].copy()

    atual = len(df_base) + len(extras)
    if atual > len_base:
        over = atual - len_base
        if over > 0 and len(df_base) > 0:
            df_base = df_base.iloc[:-over] if over < len(df_base) else df_base.iloc[0:0]

    df_out = pd.concat([df_base[cols_out], pd.DataFrame(extras, columns=cols_out)], ignore_index=True)
    df_out = df_out.sort_values("data", kind="mergesort").reset_index(drop=True)
    log(f"[info] Itaipu janela composta: base={len_base}, extras={len(extras)}, final={len(df_out)}")
    return df_out

# =======================
# Projeção por posto (vetorizada)
# =======================
def _proj_linear(ultimo_val: float, ultimo_dia: pd.Timestamp, dm: float, data_alvo: pd.Timestamp):
    n_dias = int((data_alvo.normalize() - ultimo_dia).days)
    if n_dias <= 0:
        return pd.DataFrame(columns=["data", "proj_%"]), clamp_pct(ultimo_val)
    dias = np.arange(1, n_dias + 1, dtype=np.int16)
    vals = ultimo_val + dm * dias
    vals = np.clip(vals, 0.0, 100.0)
    datas = [ultimo_dia + pd.Timedelta(days=int(d)) for d in dias]
    df_proj = pd.DataFrame({"data": datas, "proj_%": np.round(vals, 2)})
    return df_proj, float(vals[-1])

def projetar_por_posto(
    df_obs: pd.DataFrame,              # não-Itaipu (RDH/IPDO/NÍVEIS)
    df_excel: pd.DataFrame,
    data_alvo: pd.Timestamp,
    df_obs_itaipu: pd.DataFrame,       # janela já composta para Itaipu em %
    tipo_by_decomp: Dict[int, str],
    log_cb=None
) -> Tuple[Dict[int, float], Dict[int, Dict[str, Any]]]:

    def log(msg: str):
        if log_cb: log_cb(msg)
        else: print(msg)

    t0 = time.perf_counter()
    previsoes: Dict[int, float] = {}
    diag: Dict[int, Dict[str, Any]] = {}

    # ===== Itaipu =====
    t_ita = time.perf_counter()
    if df_obs_itaipu is not None and not df_obs_itaipu.empty:
        g = df_obs_itaipu.sort_values("data", kind="mergesort").copy()
        ultimo_pct = float(g["valor_%"].iloc[-1])
        ultimo_dia = pd.to_datetime(g["data"].iloc[-1]).normalize()

        dm_pct = delta_medio_por_dia(g["data"], g["valor_%"])
        proj_rows_pct, pct_prev_final = _proj_linear(ultimo_pct, ultimo_dia, dm_pct, data_alvo)

        previsoes[ITAIPU_DECOMP] = round(clamp_pct(pct_prev_final), 2)

        obs_pct = g[["data", "valor_%", "origem"]].rename(columns={"origem": "fonte"})
        diag[ITAIPU_DECOMP] = {
            "params": {"metodo": "itaipu_obs_em_percentual",
                       "delta_medio_pct_dia": dm_pct, "n_obs_pct": len(g)},
            "observacoes": obs_pct,
            "projecao": proj_rows_pct
        }
    else:
        log("[warn] Itaipu sem observações úteis (RDH nível ausente e/ou NÍVEIS hoje indisponível).")
    log(f"[timing] Itaipu processado em {1000*(time.perf_counter()-t_ita):.1f} ms")

    # ===== Demais postos =====
    t_out = time.perf_counter()
    if df_obs is None or df_obs.empty:
        log("[warn] Sem observações (RDH/IPDO/NÍVEIS) para não-Itaipu.")
    else:
        for cod_rdh, grupo in df_obs.groupby("cod_posto", sort=False):
            if cod_rdh == ITAIPU_RDH:
                continue
            if cod_rdh not in MAP_RDH_TO_DECOMP:
                continue

            cod_decomp = MAP_RDH_TO_DECOMP[cod_rdh]
            tipo_raw = tipo_by_decomp.get(int(cod_decomp), "")

            g = (grupo.dropna(subset=["data", "valor"])
                        .sort_values("data", kind="mergesort")
                        .copy())
            if g.empty:
                continue
            g["valor"] = g["valor"].apply(clamp_pct)

            ultimo_val = float(g["valor"].iloc[-1])
            ultimo_dia = pd.to_datetime(g["data"].iloc[-1]).normalize()

            # Se for fio d'água (por DECOMP), zera
            if is_fio_dagua(tipo_raw):
                dm = 0.0
                ultimo_val = 0.0
            else:
                dm = delta_medio_por_dia(g["data"], g["valor"])

            proj_rows, valor_prev_final = _proj_linear(ultimo_val, ultimo_dia, dm, data_alvo)
            previsoes[cod_decomp] = round(clamp_pct(valor_prev_final), 2)

            obs = (g[["data", "valor", "origem"]].rename(columns={"valor": "valor_%", "origem": "fonte"})
                   .sort_values("data", kind="mergesort"))
            diag[cod_decomp] = {
                "params": {"metodo": "delta_medio_dia", "delta_medio_dia": dm, "n_obs": len(g)},
                "observacoes": obs,
                "projecao": proj_rows
            }

    log(f"[timing] Demais postos processados em {1000*(time.perf_counter()-t_out):.1f} ms")
    log(f"[info] Postos reservatório considerados (DECOMP): {len(previsoes)}")
    log(f"[timing] projeção total em {1000*(time.perf_counter()-t0):.1f} ms")
    return previsoes, diag

# =======================
# Escrita CSV (somente reservatórios; fio d’água => 0,00)
# =======================
def _build_lookup_maps(previsoes: Dict[int, float]) -> Tuple[Dict[int, float], Dict[int, float]]:
    m_decomp = {int(k): float(v) for k, v in previsoes.items()}
    m_rdh = {}
    for rdh, dec in MAP_RDH_TO_DECOMP.items():
        if dec in m_decomp:
            m_rdh[int(rdh)] = m_decomp[dec]
    return m_decomp, m_rdh

def atualizar_volume_csv(
    entrada: Path,
    saida: Path,
    mapa_vol: Dict[int, float],
    allowed_decomp: set[int],
    allowed_rdh: set[int],
    fio_decomp: set[int],           # DECOMP de fio d'água
    fio_rdh: set[int],              # RDH de fio d'água
    log_cb=None
) -> None:
    t0 = time.perf_counter()
    def log(msg: str):
        if log_cb: log_cb(msg)
        else: print(msg)

    saida.parent.mkdir(parents=True, exist_ok=True)
    m_decomp, m_rdh = _build_lookup_maps(mapa_vol)

    n_total = 0
    n_alteradas = 0
    n_preservadas = 0
    n_fiodagua_zeradas = 0

    with open(entrada, "r", encoding="utf-8") as f_in, open(saida, "w", encoding="utf-8") as f_out:
        linhas = f_in.readlines()
        for i, linha in enumerate(linhas):
            partes = linha.strip().split(";")
            # mantém header/rodapé ou linhas fora do padrão
            if i == 0 or i == len(linhas) - 1 or len(partes) != 3:
                f_out.write(linha)
                continue

            n_total += 1
            cod_posto_str, volume, tipo = partes
            try:
                cod_linha = int(cod_posto_str)
            except Exception:
                f_out.write(linha)
                continue

            # Regra fio d'água — cobre DECOMP direto, RDH direto e RDH mapeado p/ DECOMP; também usa o texto do tipo
            mapped_dec = MAP_RDH_TO_DECOMP.get(cod_linha)
            tipo_norm_csv = _strip_accents(tipo).lower().replace("’", "'")
            is_fio_csv = ("fio d'agua" in tipo_norm_csv) or ("fio dagua" in tipo_norm_csv)

            if (cod_linha in fio_decomp) or (cod_linha in fio_rdh) or \
               (mapped_dec is not None and mapped_dec in fio_decomp) or is_fio_csv:
                f_out.write(f"{cod_posto_str};0,00;{tipo}\n")
                n_fiodagua_zeradas += 1
                continue

            # Reservatórios: atualiza com previsão se existir (respeitando se código é DECOMP ou RDH)
            novo_val = None
            if (cod_linha in allowed_decomp) and (cod_linha in m_decomp):
                novo_val = clamp_pct(m_decomp[cod_linha])
            elif (cod_linha in allowed_rdh) and (cod_linha in m_rdh):
                novo_val = clamp_pct(m_rdh[cod_linha])

            if novo_val is not None:
                f_out.write(f"{cod_posto_str};{str(round(novo_val, 2)).replace('.', ',')};{tipo}\n")
                n_alteradas += 1
            else:
                # preserva valor existente (clamp e normaliza)
                try:
                    vol_num = clamp_pct(str(volume).replace(",", "."))
                    vol_str = str(round(vol_num, 2)).replace(".", ",")
                    f_out.write(f"{cod_posto_str};{vol_str};{tipo}\n")
                    n_preservadas += 1
                except Exception:
                    f_out.write(linha)

    log(f"[timing] CSV escrito em {1000*(time.perf_counter()-t0):.1f} ms "
        f"(linhas processadas: {n_total}, alteradas: {n_alteradas}, preservadas: {n_preservadas}, "
        f"fio_dagua_zeradas: {n_fiodagua_zeradas})")

# =======================
# Diagnóstico
# =======================
def escrever_diagnostico_excel(
    path: Path,
    diag: Dict[int, Dict[str, Any]],
    data_alvo: pd.Timestamp,
    config_info: Dict[str, Any],
    reserv_decomp_set: set[int],
    tipo_by_decomp: Dict[int, str],
    log_cb=None
) -> None:
    t0 = time.perf_counter()
    def log(msg: str):
        if log_cb: log_cb(msg)
        else: print(msg)

    path.parent.mkdir(parents=True, exist_ok=True)
    with pd.ExcelWriter(path, engine="xlsxwriter", datetime_format="yyyy-mm-dd") as writer:
        # Resumo/Config
        df_cfg = pd.DataFrame([{"parametro": k, "valor": str(v)} for k, v in config_info.items()])
        df_cfg.to_excel(writer, sheet_name="Resumo", index=False)

        # União dos códigos: os que têm diag + todos os reservatórios do Excel
        all_codes = sorted(set(diag.keys()) | set(reserv_decomp_set))

        for cod_decomp in all_codes:
            sh = f"DECOMP_{cod_decomp}"
            if len(sh) > 31:
                sh = sh[:31]

            info = diag.get(cod_decomp)
            if info is None:
                # Cria um "stub" explicando a ausência de dados na janela
                info = {
                    "params": {
                        "metodo": "sem_dados",
                        "motivo": "Sem observações RDH na janela (ou filtrado/ausente após composição).",
                        "n_obs": 0
                    },
                    "observacoes": pd.DataFrame(columns=["data", "valor_%", "fonte"]),
                    "projecao": pd.DataFrame(columns=["data", "proj_%"])
                }

            # Pequeno cabeçalho com o tipo cadastrado no Excel
            tipo_norm = tipo_by_decomp.get(int(cod_decomp), "")
            params = pd.DataFrame([{
                **info.get("params", {}),
                "cod_decomp": cod_decomp,
                "tipo_excel": tipo_norm
            }])

            params.to_excel(writer, sheet_name=sh, startrow=0, index=False)

            obs = info.get("observacoes", pd.DataFrame()).copy()
            if isinstance(obs, pd.DataFrame) and not obs.empty:
                obs = obs.sort_values("data", kind="mergesort")
                obs.to_excel(writer, sheet_name=sh, startrow=3, index=False)

            proj = info.get("projecao", pd.DataFrame()).copy()
            if isinstance(proj, pd.DataFrame) and not proj.empty:
                start = 5 + (len(obs) if isinstance(obs, pd.DataFrame) and not obs.empty else 0)
                proj.to_excel(writer, sheet_name=sh, startrow=start, index=False)

    log(f"[timing] Excel diagnóstico salvo em {1000*(time.perf_counter()-t0):.1f} ms: {path}")

# =======================
# Cópia destino datado
# =======================
def copiar_para_destino(destino_base: Path, arquivo: Path, log_cb=None) -> None:
    t0 = time.perf_counter()
    def log(msg: str):
        if log_cb: log_cb(msg)
        else: print(msg)
    try:
        locale.setlocale(locale.LC_TIME, "pt_BR.utf8")
    except Exception:
        pass
    mes_nome = datetime.today().strftime("%B")
    dia = datetime.today().strftime("%d")
    mes_num = str(datetime.today().month)

    destino = destino_base / f"{mes_num}_{mes_nome}" / dia
    destino.mkdir(parents=True, exist_ok=True)
    shutil.copy(str(arquivo), str(destino))
    log(f"[ok] Copiado para: {destino} ({1000*(time.perf_counter()-t0):.1f} ms)")

# =======================
# GUI
# =======================
class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("Projeção Volumes UHE — RDH (base) / IPDO (D-1 opcional) / NÍVEIS HOJE (opcional)")
        self.geometry("1040x780")

        # Variáveis
        self.var_janela = tk.StringVar(value="ndias")   # ndias | datas (para RDH base)
        self.var_ndias = tk.IntVar(value=3)
        self.var_dini = tk.StringVar(value="")
        self.var_dfim = tk.StringVar(value="")

        self.var_target_mode = tk.StringVar(value="sex")  # sex | data
        self.var_target_date = tk.StringVar(value="")

        # Opções
        self.var_use_ipdo_proxy = tk.BooleanVar(value=True)   # IPDO D-1 (habilita IPDO)
        self.var_use_niveis    = tk.BooleanVar(value=True)    # NÍVEIS HOJE
        self.var_make_diag     = tk.BooleanVar(value=False)   # Excel diagnóstico (pesado)
        self.var_force_ipdo    = tk.BooleanVar(value=False)   # Forçar IPDO D-1 (override RDH)

        self._build_ui()

    def _build_ui(self):
        pad = {"padx": 8, "pady": 6}

        frm = ttk.Frame(self); frm.pack(fill="x", **pad)
        ttk.Label(frm, text="Janela RDH (base)").grid(row=0, column=0, sticky="w")
        ttk.Radiobutton(frm, text="N dias anteriores (até ontem)", variable=self.var_janela, value="ndias").grid(row=1, column=1, sticky="w")
        ttk.Radiobutton(frm, text="Datas explícitas (usa N = número de dias no intervalo)", variable=self.var_janela, value="datas").grid(row=1, column=2, sticky="w")
        ttk.Label(frm, text="N dias:").grid(row=2, column=0, sticky="e")
        ttk.Spinbox(frm, from_=2, to=30, width=6, textvariable=self.var_ndias).grid(row=2, column=1, sticky="w")
        ttk.Label(frm, text="Data inicial RDH (YYYY-MM-DD):").grid(row=3, column=0, sticky="e")
        ttk.Entry(frm, width=14, textvariable=self.var_dini).grid(row=3, column=1, sticky="w")
        ttk.Label(frm, text="Data final RDH (YYYY-MM-DD):").grid(row=3, column=2, sticky="e")
        ttk.Entry(frm, width=14, textvariable=self.var_dfim).grid(row=3, column=3, sticky="w")

        ttk.Separator(self, orient="horizontal").pack(fill="x", **pad)

        frm2 = ttk.Frame(self); frm2.pack(fill="x", **pad)
        ttk.Label(frm2, text="Data-alvo").grid(row=0, column=0, sticky="w")
        ttk.Radiobutton(frm2, text="Próxima sexta (padrão)", variable=self.var_target_mode, value="sex").grid(row=1, column=0, sticky="w")
        ttk.Radiobutton(frm2, text="Data específica", variable=self.var_target_mode, value="data").grid(row=1, column=1, sticky="w")
        ttk.Label(frm2, text="Data-alvo (YYYY-MM-DD):").grid(row=1, column=2, sticky="e")
        ttk.Entry(frm2, width=14, textvariable=self.var_target_date).grid(row=1, column=3, sticky="w")

        ttk.Separator(self, orient="horizontal").pack(fill="x", **pad)

        frm3 = ttk.Frame(self); frm3.pack(fill="x", **pad)
        ttk.Label(frm3, text="Fontes adicionais").grid(row=0, column=0, sticky="w")
        ttk.Checkbutton(frm3, text="Incluir IPDO de ontem (D-1)", variable=self.var_use_ipdo_proxy).grid(row=1, column=0, sticky="w")
        ttk.Checkbutton(frm3, text="Incluir NÍVEIS DESSEM de hoje", variable=self.var_use_niveis).grid(row=1, column=1, sticky="w")
        ttk.Checkbutton(frm3, text="Forçar IPDO no D-1 (sobrescrever RDH)",
                        variable=self.var_force_ipdo).grid(row=2, column=0, sticky="w", pady=(2,0))

        ttk.Separator(self, orient="horizontal").pack(fill="x", **pad)

        frm5 = ttk.Frame(self); frm5.pack(fill="x", **pad)
        ttk.Checkbutton(frm5, text="Gerar diagnóstico (Excel)", variable=self.var_make_diag).pack(side="left")

        ttk.Separator(self, orient="horizontal").pack(fill="x", **pad)

        frm_btn = ttk.Frame(self); frm_btn.pack(fill="x", **pad)
        ttk.Button(frm_btn, text="Rodar projeção", command=self.on_run).pack(side="left")

        self.txt = tk.Text(self, height=22)
        self.txt.pack(fill="both", expand=True, **pad)
        self._log("Pronto. Configure e clique em 'Rodar projeção'.")

    def _log(self, msg: str):
        self._log_buffer = getattr(self, "_log_buffer", [])
        self._log_buffer.append(msg)
        if len(self._log_buffer) >= 8 or msg.startswith("[erro]") or msg.startswith("[ok]") or msg.startswith("[timing]"):
            self.txt.insert("end", "\n".join(self._log_buffer) + "\n")
            self.txt.see("end")
            self._log_buffer.clear()
            self.update_idletasks()

    # Datas via UI
    def _datas_rdh(self) -> Tuple[pd.Timestamp, pd.Timestamp, int]:
        mode = self.var_janela.get()
        if mode == "datas":
            d1 = parse_date_safe(self.var_dini.get().strip())
            d2 = parse_date_safe(self.var_dfim.get().strip())
            if d1 is None or d2 is None or d1 > d2:
                raise ValueError("Datas explícitas inválidas. Use YYYY-MM-DD.")
            ndias = int((d2 - d1).days) + 1
            return d1, d2, ndias
        n = max(2, int(self.var_ndias.get()))
        d_fim = ontem()
        d_ini = d_fim - pd.Timedelta(days=n-1)
        return d_ini, d_fim, n

    def _data_alvo(self) -> pd.Timestamp:
        if self.var_target_mode.get() == "data":
            d = parse_date_safe(self.var_target_date.get().strip())
            if d is None:
                raise ValueError("Data-alvo inválida. Use YYYY-MM-DD.")
            return d
        return proxima_sexta()

    def on_run(self):
        t_all = time.perf_counter()
        try:
            data_ini, data_fim, ndias = self._datas_rdh()
            data_alvo = self._data_alvo()
            usar_ipdo = bool(self.var_use_ipdo_proxy.get())
            usar_niveis = bool(self.var_use_niveis.get())
            make_diag = bool(self.var_make_diag.get())
            force_ipdo = bool(self.var_force_ipdo.get())

            self._log("")
            self._log(f"[info] Janela RDH base: {data_ini.date()} -> {data_fim.date()}  (N={ndias})")
            self._log(f"[info] Data-alvo: {data_alvo.date()}")
            self._log(f"[info] IPDO D-1: {usar_ipdo} | Forçar IPDO: {force_ipdo} | NÍVEIS HOJE: {usar_niveis}")
            self._log(f"[info] Diagnóstico (Excel): {make_diag}")

            t_conn = time.perf_counter()
            engine = create_engine(
                config.CONNECTION_STRING_URCA,
                pool_pre_ping=True, pool_recycle=180, fast_executemany=True
            )
            self._log(f"[timing] Engine criado em {1000*(time.perf_counter()-t_conn):.1f} ms")

            with engine.begin() as conn:
                conn.execute(text("SET LOCK_TIMEOUT 5000; SET NOCOUNT ON;"))

                # RDH base (não-itaipu)
                t_rdh = time.perf_counter()
                df_rdh = carregar_rdh(conn, data_ini, data_fim)
                self._log(f"[timing] RDH (não Itaipu) {len(df_rdh)} linhas em {1000*(time.perf_counter()-t_rdh):.1f} ms")

                # Itaipu nível
                t_itan = time.perf_counter()
                df_rdh_it_nivel = carregar_rdh_itaipu_nivel(conn, data_ini, data_fim)
                self._log(f"[timing] RDH Itaipu (nível) {len(df_rdh_it_nivel)} linhas em {1000*(time.perf_counter()-t_itan):.1f} ms")

                # IPDO ontem (se marcado)
                if usar_ipdo:
                    t_ipdo = time.perf_counter()
                    df_ipdo = carregar_ipdo_ontem(conn)
                    self._log(f"[timing] IPDO ontem {len(df_ipdo)} linhas em {1000*(time.perf_counter()-t_ipdo):.1f} ms")
                else:
                    df_ipdo = pd.DataFrame()

                # NÍVEIS hoje (se marcado)
                if usar_niveis:
                    t_niv = time.perf_counter()
                    df_niveis = carregar_niveis_hoje(conn)
                    self._log(f"[timing] NÍVEIS hoje {len(df_niveis)} linhas em {1000*(time.perf_counter()-t_niv):.1f} ms")
                else:
                    df_niveis = pd.DataFrame()

            if df_rdh.empty and df_rdh_it_nivel.empty:
                raise RuntimeError("Sem dados RDH na janela escolhida.")

            # Excel base (sempre por cod_decomp)
            t_xls = time.perf_counter()
            df_excel = carregar_excel_reservatorios(EXCEL_RESERVATORIOS)
            reserv_decomp_set, reserv_rdh_set, tipo_by_decomp, fio_decomp_set, fio_rdh_set = obter_sets_reservatorios(df_excel)
            self._log(f"[timing] RESERVATORIOS lido ({len(df_excel)} linhas), "
                      f"reservatórios (DECOMP)={len(reserv_decomp_set)}, fio_dagua (DECOMP)={len(fio_decomp_set)} "
                      f"em {1000*(time.perf_counter()-t_xls):.1f} ms")

            # Compor janela N por posto (não-Itaipu)
            t_comp = time.perf_counter()
            df_obs = compor_janela_por_posto(
                df_rdh=df_rdh,
                df_ipdo_ontem=df_ipdo if usar_ipdo and not df_ipdo.empty else None,
                df_niveis_hoje=df_niveis if usar_niveis and not df_niveis.empty else None,
                ndias=ndias,
                allowed_rdh=reserv_rdh_set,
                allowed_decomp=reserv_decomp_set,
                force_ipdo=force_ipdo,
                log_cb=self._log
            )
            self._log(f"[timing] Janela N composta (não-Itaipu): {len(df_obs)} linhas em "
                      f"{1000*(time.perf_counter()-t_comp):.1f} ms")

            # Itaipu (janela em %)
            t_comp_it = time.perf_counter()
            df_obs_itaipu = compor_janela_itaipu(
                df_rdh_itaipu_nivel=df_rdh_it_nivel,
                ndias=ndias,
                df_niveis_hoje=(df_niveis if usar_niveis and not df_niveis.empty else None),
                usar_niveis=usar_niveis,
                log_cb=self._log
            )
            self._log(f"[timing] Janela N Itaipu composta: {len(df_obs_itaipu)} linhas em {1000*(time.perf_counter()-t_comp_it):.1f} ms")

            # Projeção
            previsoes, diag = projetar_por_posto(
                df_obs=df_obs,                      # não-Itaipu
                df_excel=df_excel,
                data_alvo=data_alvo,
                df_obs_itaipu=df_obs_itaipu,        # janela Itaipu pronta
                tipo_by_decomp=tipo_by_decomp,
                log_cb=self._log,
            )

            # Escrita CSV (fio d’água => 0,00)
            OUT_DIR.mkdir(parents=True, exist_ok=True)
            t_csv = time.perf_counter()
            atualizar_volume_csv(
                CSV_ENTRADA,
                CSV_SAIDA,
                previsoes,
                allowed_decomp=reserv_decomp_set,
                allowed_rdh=reserv_rdh_set,
                fio_decomp=fio_decomp_set,
                fio_rdh=fio_rdh_set,
                log_cb=self._log
            )
            self._log(f"[ok] CSV atualizado: {CSV_SAIDA} ({1000*(time.perf_counter()-t_csv):.1f} ms)")

            # Diagnóstico (opcional)
            if make_diag:
                cfg = {
                    "janela_rdh_base": f"{data_ini.date()} -> {data_fim.date()} (N={ndias})",
                    "data_alvo": str(data_alvo.date()),
                    "usar_ipdo_d_1": usar_ipdo,
                    "forcar_ipdo_d_1": force_ipdo,
                    "usar_niveis_hoje": usar_niveis,
                    "postos_reservatorio_escritos": len(previsoes),
                    "regra_itaipu": "somente RDH nivel; % = 0 se cota<=219, 100 se cota>=220.3, proporcional no intervalo",
                    "observacoes": "Por posto: N = RDH_base - removidos + extras(IPDO/NÍVEIS), mantendo N constante.",
                }
                escrever_diagnostico_excel(
                    XLS_DIAG,
                    diag,
                    data_alvo,
                    cfg,
                    reserv_decomp_set=reserv_decomp_set,
                    tipo_by_decomp=tipo_by_decomp,
                    log_cb=self._log
                )
            else:
                resumo = pd.DataFrame({"cod_decomp": list(previsoes.keys()),
                                       "proj_%": list(previsoes.values())}).sort_values("cod_decomp")
                resumo_path = OUT_DIR / "diagnostico_resumo.csv"
                resumo.to_csv(resumo_path, index=False, encoding="utf-8")
                self._log(f"[ok] Resumo diagnóstico salvo: {resumo_path}")

            # Cópia destino
            copiar_para_destino(DESTINO_BASE_DADGER, CSV_SAIDA, log_cb=self._log)

            self._log(f"[ok] Processamento concluído em {1000*(time.perf_counter()-t_all):.1f} ms.")
            messagebox.showinfo("Concluído", "Projeção finalizada com sucesso.")

        except Exception as e:
            self._log(f"[erro] {e}")
            messagebox.showerror("Erro", str(e))

# =======================
# Main
# =======================
if __name__ == "__main__":
    app = App()
    app.mainloop()
