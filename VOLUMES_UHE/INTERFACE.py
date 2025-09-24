# volumes_uhe_gui.py
# RDH base; IPDO (opcional, exceto Itaipu) como proxy D-1; NÍVEIS_DESSEM de HOJE (opcional) como ponto extra.
# Itaipu (RDH 266 / DECOMP 66): usa EXCLUSIVAMENTE RDH tipo 'nivel'; converte cota->% por regra (min=0%, max=100%, proporcional no intervalo);
# projeta diretamente o % (delta médio diário no % derivado do RDH nível). NÃO usa IPDO nem NÍVEIS_DESSEM para Itaipu.

from __future__ import annotations

import os
import sys
import shutil
import locale
import unicodedata
from pathlib import Path
from datetime import datetime
from typing import Dict, Optional, Tuple, List, Any

import numpy as np
import pandas as pd
from sqlalchemy import create_engine, text
from sqlalchemy.exc import ProgrammingError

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
CSV_ENTRADA         = FOLDER_PATH / "volume_uhe.csv"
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
    import config  # deve expor CONNECTION_STRING_URCA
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

def is_fio_dagua(tipo: str) -> bool:
    t = _strip_accents((tipo or "")).lower().replace("’", "'")
    return "fio d'agua" in t

def clamp_pct(x: Any) -> float:
    """Força 0 <= x <= 100 para percentuais."""
    try:
        v = float(x)
    except Exception:
        return np.nan
    if np.isnan(v):
        return np.nan
    return 0.0 if v < 0 else (100.0 if v > 100 else v)

def itaipu_cota_to_pct_piecewise(cota: Any) -> float:
    """Itaipu: peça-linear com saturação:
       - cota <= cota_min -> 0%
       - cota >= cota_max -> 100%
       - no intervalo -> ((cota - cota_min) / (cota_max - cota_min)) * 100
    """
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
    """Delta médio diário considerando defasagens reais de dias entre observações."""
    s = pd.DataFrame({"data": pd.to_datetime(datas), "valor": pd.to_numeric(valores, errors="coerce")})
    s = s.dropna().sort_values("data")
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
# Banco: carregamentos
# =======================
def carregar_rdh(engine, data_ini: pd.Timestamp, data_fim: pd.Timestamp) -> pd.DataFrame:
    """Carrega RDH 'Volume Percentual' EXCLUINDO Itaipu (266)."""
    q = text("""
        SELECT cod_posto, data, valor
        FROM urca.rdh
        WHERE tipo = 'Volume Percentual'
          AND cod_posto <> 266
          AND data BETWEEN :ini AND :fim
    """)
    df = pd.read_sql(q, engine, params={"ini": data_ini.date(), "fim": data_fim.date()})
    df["data"] = pd.to_datetime(df["data"])
    df["valor"] = pd.to_numeric(df["valor"], errors="coerce").apply(clamp_pct)
    df["origem"] = "RDH"
    return df

def carregar_rdh_itaipu_nivel(engine, data_ini: pd.Timestamp, data_fim: pd.Timestamp) -> pd.DataFrame:
    """Carrega RDH de NÍVEL (m) para Itaipu (266). (ÚNICA fonte usada para Itaipu)"""
    q = text("""
        SELECT cod_posto, data, valor
        FROM urca.rdh
        WHERE tipo = 'nivel'
          AND cod_posto = 266
          AND data BETWEEN :ini AND :fim
    """)
    df = pd.read_sql(q, engine, params={"ini": data_ini.date(), "fim": data_fim.date()})
    df["data"] = pd.to_datetime(df["data"])
    df["valor"] = pd.to_numeric(df["valor"], errors="coerce")  # cota (m)
    df["origem"] = "RDH_NIVEL"
    return df

def carregar_ipdo_ontem(engine) -> pd.DataFrame:
    """IPDO de ontem (média diária). Exclui Itaipu (DECOMP 66) e clampa 0..100."""
    tentativas = [
        ("cod_decomp", "valor"),
        ("cod_decomp", "[Nível]"),
        ("cod_posto",  "[Nível]"),
        ("cod",        "[Nível]"),
        ("posto",      "[Nível]"),
    ]
    ultimo_erro: Optional[Exception] = None
    for cod_col, val_col in tentativas:
        sql = f"""
            SELECT CAST({cod_col} AS int) AS cod_decomp,
                   CAST(data AS date)     AS data,
                   AVG(CAST({val_col} AS float)) AS ipdo_prev
            FROM urca.ipdo_posto
            WHERE CAST(data AS date) = :d
            GROUP BY CAST({cod_col} AS int), CAST(data AS date)
        """
        try:
            df = pd.read_sql(text(sql), engine, params={"d": ontem().date()})
            if df.empty:
                continue
            df["data"] = pd.to_datetime(df["data"])
            df = df[df["cod_decomp"].astype(int) != ITAIPU_DECOMP].copy()
            df["ipdo_prev"] = pd.to_numeric(df["ipdo_prev"], errors="coerce").apply(clamp_pct)
            return df
        except ProgrammingError as e:
            ultimo_erro = e
            continue
        except Exception as e:
            ultimo_erro = e
            continue
    raise RuntimeError(
        "Não foi possível consultar IPDO (verifique nomes de colunas em urca.ipdo_posto). "
        f"Tentativas: {tentativas}. Último erro: {ultimo_erro}"
    )

def carregar_niveis_hoje(engine) -> pd.DataFrame:
    """niveis_dessem de HOJE (média diária por posto). NUNCA usado para Itaipu no cálculo."""
    q = text("""
        SELECT CAST(cod_decomp AS int) AS cod_decomp,
               CAST(data AS date)      AS data,
               AVG(CAST(nivel AS float)) AS nivel
        FROM urca.niveis_dessem
        WHERE CAST(data AS date) = :d
        GROUP BY CAST(cod_decomp AS int), CAST(data AS date)
    """)
    df = pd.read_sql(q, engine, params={"d": hoje().date()})
    if not df.empty:
        df["data"] = pd.to_datetime(df["data"])
        df["nivel"] = pd.to_numeric(df["nivel"], errors="coerce")
    return df

# =======================
# Excel base
# =======================
def carregar_excel_reservatorios(path: Path) -> pd.DataFrame:
    df = pd.read_excel(path)
    df = df.rename(columns={df.columns[0]: "cod_posto", df.columns[5]: "tipo_posto"})
    df["cod_posto"] = pd.to_numeric(df["cod_posto"], errors="coerce").astype("Int64")
    df["tipo_posto"] = df["tipo_posto"].astype(str).fillna("")
    return df

# =======================
# Preparos / injeções
# =======================
def preencher_ontem_com_ipdo_quando_faltar_rdh(
    df_rdh: pd.DataFrame,
    df_ipdo_ontem: Optional[pd.DataFrame]
) -> pd.DataFrame:
    """Se faltar RDH em D-1 e existir IPDO (limitado aos postos do RDH), injeta origem=IPDO_D-1. Nunca para Itaipu."""
    if df_ipdo_ontem is None or df_ipdo_ontem.empty:
        return df_rdh

    df = df_rdh.copy()
    ontem_date = ontem().normalize()
    rdh_ontem_cod = set(df[df["data"].dt.normalize() == ontem_date]["cod_posto"].unique().tolist())
    rdh_cod_set   = set(df["cod_posto"].unique().tolist())

    rows_to_add = []
    for _, row in df_ipdo_ontem.iterrows():
        cod_decomp = int(row["cod_decomp"]) if pd.notna(row["cod_decomp"]) else None
        if cod_decomp is None or cod_decomp == ITAIPU_DECOMP:
            continue
        cod_rdh = MAP_DECOMP_TO_RDH.get(cod_decomp)
        if (cod_rdh is None) or (cod_rdh not in rdh_cod_set) or (cod_rdh in rdh_ontem_cod):
            continue
        ipdo_val = row.get("ipdo_prev", np.nan)
        ipdo_val = clamp_pct(ipdo_val)
        if np.isnan(ipdo_val):
            continue
        rows_to_add.append({"cod_posto": cod_rdh, "data": ontem_date, "valor": ipdo_val, "origem": "IPDO_D-1"})

    if rows_to_add:
        df = pd.concat([df, pd.DataFrame(rows_to_add)], ignore_index=True)
    return df

def injetar_niveis_hoje_em_rdh(
    df_rdh: pd.DataFrame,
    df_niveis_hoje: Optional[pd.DataFrame],
    df_rdh_itaipu_nivel: pd.DataFrame
) -> Tuple[pd.DataFrame, pd.DataFrame, List[int]]:
    """Injeta NÍVEIS HOJE como observação extra (origem=NIVEIS_HOJE) **somente para NÃO-Itaipu**.
       Itaipu NÃO recebe nenhuma injeção de NÍVEIS_DESSEM.
    """
    if df_niveis_hoje is None or df_niveis_hoje.empty:
        return df_rdh, df_rdh_itaipu_nivel, []

    rdh_cod_set = set(df_rdh["cod_posto"].unique().tolist())
    niveis_map = dict(zip(df_niveis_hoje["cod_decomp"], df_niveis_hoje["nivel"]))
    rows_extra = []
    usados: List[int] = []

    for cod_dec, nivel_hj in niveis_map.items():
        if pd.isna(nivel_hj):
            continue
        # Pular Itaipu
        if int(cod_dec) == ITAIPU_DECOMP:
            continue

        cod_rdh = MAP_DECOMP_TO_RDH.get(int(cod_dec))
        if (cod_rdh is None) or (cod_rdh not in rdh_cod_set):
            continue

        val_pct = clamp_pct(nivel_hj)
        has_today = ((df_rdh["cod_posto"] == cod_rdh) &
                     (df_rdh["data"].dt.normalize() == hoje().normalize())).any()
        if not has_today:
            rows_extra.append({"cod_posto": cod_rdh, "data": hoje().normalize(), "valor": val_pct, "origem": "NIVEIS_HOJE"})
            usados.append(int(cod_dec))

    if rows_extra:
        df_rdh = pd.concat([df_rdh, pd.DataFrame(rows_extra)], ignore_index=True)

    return df_rdh, df_rdh_itaipu_nivel, usados

# =======================
# Projeção por posto
# =======================
def projetar_por_posto(
    df_rdh: pd.DataFrame,
    df_excel: pd.DataFrame,
    data_alvo: pd.Timestamp,
    df_rdh_itaipu_nivel: pd.DataFrame,
    usar_ipdo_como_proxy: bool,
    usar_niveis_hoje: bool,
    df_ipdo_ontem: Optional[pd.DataFrame] = None,
    df_niveis_hoje: Optional[pd.DataFrame] = None,
    log_cb=None,
) -> Tuple[Dict[int, float], Dict[int, Dict[str, Any]]]:

    def log(msg: str):
        if log_cb: log_cb(msg)
        else: print(msg)

    # Mapa tipo por DECOMP
    df_excel_ok = df_excel.dropna(subset=["cod_posto"]).copy()
    df_excel_ok["cod_posto"] = df_excel_ok["cod_posto"].astype(int)
    df_excel_ok["tipo_posto"] = df_excel_ok["tipo_posto"].astype(str).fillna("")
    tipo_by_decomp = dict(zip(df_excel_ok["cod_posto"], df_excel_ok["tipo_posto"]))

    # Conjunto DECOMP reservatórios (não fio d'água)
    reserv_decomp_set = {
        int(c) for c, t in zip(df_excel_ok["cod_posto"], df_excel_ok["tipo_posto"])
        if not is_fio_dagua(t)
    }

    # Base RDH + IPDO D-1 (exceto Itaipu)
    if usar_ipdo_como_proxy:
        df_rdh = preencher_ontem_com_ipdo_quando_faltar_rdh(df_rdh, df_ipdo_ontem)

    # Injeção de NÍVEIS HOJE (somente não-Itaipu)
    usados_niveis: List[int] = []
    if usar_niveis_hoje:
        df_rdh, df_rdh_itaipu_nivel, usados_niveis = injetar_niveis_hoje_em_rdh(
            df_rdh, df_niveis_hoje, df_rdh_itaipu_nivel
        )
        if usados_niveis:
            log(f"[info] NIVEIS_HOJE injetados para {len(set(usados_niveis))} posto(s): {sorted(set(usados_niveis))}")

    # Clamp de segurança
    df_rdh["valor"] = pd.to_numeric(df_rdh["valor"], errors="coerce").apply(clamp_pct)

    # LIMITAR aos postos presentes no RDH e que sejam reservatórios
    rdh_cod_set = set(df_rdh["cod_posto"].unique().tolist())
    allowed_decomp = set()
    allowed_rdh_codes = set()
    for cod_rdh in rdh_cod_set:
        if cod_rdh in MAP_RDH_TO_DECOMP:
            d = MAP_RDH_TO_DECOMP[cod_rdh]
            if d in reserv_decomp_set:
                allowed_decomp.add(d)
                allowed_rdh_codes.add(cod_rdh)

    df_rdh = df_rdh[df_rdh["cod_posto"].isin(allowed_rdh_codes)].copy()

    previsoes: Dict[int, float] = {}
    diag: Dict[int, Dict[str, Any]] = {}

    # ===== Itaipu: construir série em % a partir da COTA do RDH nível e projetar % (sem IPDO / sem NÍVEIS_DESSEM) =====
    dfi_nivel = df_rdh_itaipu_nivel.sort_values("data").dropna(subset=["valor"]).copy()
    if not dfi_nivel.empty:
        df_itaipu_pct = dfi_nivel.assign(
            valor_pct=lambda d: d["valor"].apply(itaipu_cota_to_pct_piecewise),
            origem=lambda d: d["origem"]
        ).dropna(subset=["valor_pct"])

        if not df_itaipu_pct.empty:
            df_itaipu_pct = df_itaipu_pct.sort_values("data")
            ultimo_pct = float(df_itaipu_pct["valor_pct"].iloc[-1])
            ultimo_dia = pd.to_datetime(df_itaipu_pct["data"].iloc[-1]).normalize()
            dm_pct = delta_medio_por_dia(df_itaipu_pct["data"], df_itaipu_pct["valor_pct"])

            proj_rows_pct = []
            day = ultimo_dia + pd.Timedelta(days=1)
            pct_prev_final = ultimo_pct
            while day <= data_alvo.normalize():
                v = clamp_pct(ultimo_pct + dm_pct * (day - ultimo_dia).days)
                proj_rows_pct.append({"data": day, "proj_%": round(v, 2)})
                pct_prev_final = v
                day += pd.Timedelta(days=1)

            previsoes[ITAIPU_DECOMP] = round(clamp_pct(pct_prev_final), 2)

            obs_pct = (df_itaipu_pct[["data", "valor_pct", "origem"]]
                       .rename(columns={"valor_pct": "valor_%", "origem": "fonte"})
                       .sort_values("data"))

            diag[ITAIPU_DECOMP] = {
                "params": {
                    "metodo": "itaipu_percentual_via_rdh_nivel_piecewise",
                    "delta_medio_pct_dia": dm_pct,
                    "n_obs_pct": len(df_itaipu_pct)
                },
                "observacoes": obs_pct,                  # % derivado da cota (peça-linear)
                "projecao": pd.DataFrame(proj_rows_pct)  # % projetado
            }

    # ===== Demais postos (projeção em %) =====
    for cod_rdh, grupo in df_rdh.groupby("cod_posto"):
        if cod_rdh == ITAIPU_RDH:
            continue  # Itaipu já tratada acima

        if cod_rdh not in MAP_RDH_TO_DECOMP:
            continue
        cod_decomp = MAP_RDH_TO_DECOMP[cod_rdh]
        if cod_decomp not in reserv_decomp_set:
            continue

        grupo = grupo.dropna(subset=["data", "valor"]).sort_values("data").copy()
        grupo["valor"] = grupo["valor"].apply(clamp_pct)
        n = len(grupo)
        if n == 0:
            continue

        tipo_raw = tipo_by_decomp.get(int(cod_decomp), "")

        ultimo_val = float(grupo["valor"].iloc[-1])
        ultimo_dia = pd.to_datetime(grupo["data"].iloc[-1]).normalize()
        dm = delta_medio_por_dia(grupo["data"], grupo["valor"])

        if is_fio_dagua(tipo_raw):
            dm = 0.0
            ultimo_val = 0.0

        proj_rows = []
        day = ultimo_dia + pd.Timedelta(days=1)
        valor_prev_final = ultimo_val
        while day <= data_alvo.normalize():
            v = clamp_pct(ultimo_val + dm * (day - ultimo_dia).days)
            proj_rows.append({"data": day, "proj_%": round(v, 2)})
            valor_prev_final = v
            day += pd.Timedelta(days=1)

        previsoes[cod_decomp] = round(clamp_pct(valor_prev_final), 2)

        obs = (grupo[["data", "valor", "origem"]]
               .copy()
               .rename(columns={"valor": "valor_%", "origem": "fonte"})
               .sort_values("data"))
        diag[cod_decomp] = {
            "params": {"metodo": "delta_medio_dia", "delta_medio_dia": dm, "n_obs": n},
            "observacoes": obs,
            "projecao": pd.DataFrame(proj_rows)
        }

    log(f"[info] Postos reservatório considerados (DECOMP): {len(previsoes)}")
    return previsoes, diag

# =======================
# Escrita de arquivos
# =======================
def atualizar_volume_csv(entrada: Path, saida: Path, mapa_vol: Dict[int, float]) -> None:
    """Atualiza o CSV aceitando tanto códigos DECOMP (ex.: 66) quanto RDH (ex.: 266)."""
    saida.parent.mkdir(parents=True, exist_ok=True)

    with open(entrada, "r", encoding="utf-8") as f:
        linhas = f.readlines()

    with open(saida, "w", encoding="utf-8") as f:
        for i, linha in enumerate(linhas):
            partes = linha.strip().split(";")
            if i == 0 or i == len(linhas) - 1:
                f.write(linha)
                continue

            if len(partes) == 3:
                cod_posto_str, volume, tipo = partes
                try:
                    cod_linha = int(cod_posto_str)
                except Exception:
                    f.write(linha)
                    continue

                # 1) Tenta direto (DECOMP, ex.: 66)
                valor_map = mapa_vol.get(cod_linha, None)

                # 2) Se não achou, tenta converter RDH->DECOMP (266 -> 66)
                if valor_map is None and cod_linha in MAP_RDH_TO_DECOMP:
                    cod_decomp = MAP_RDH_TO_DECOMP[cod_linha]
                    valor_map = mapa_vol.get(cod_decomp, None)

                if valor_map is not None:
                    novo = clamp_pct(valor_map)
                    novo_str = str(round(novo, 2)).replace(".", ",")
                    f.write(f"{cod_posto_str};{novo_str};{tipo}\n")
                else:
                    # Se não houver previsão, ainda assim aplicamos clamp ao valor original
                    try:
                        vol_num = clamp_pct(str(volume).replace(",", "."))
                        vol_str = str(round(vol_num, 2)).replace(".", ",")
                        f.write(f"{cod_posto_str};{vol_str};{tipo}\n")
                    except Exception:
                        f.write(linha)
            else:
                f.write(linha)

def escrever_diagnostico_excel(path: Path, diag: Dict[int, Dict[str, Any]], data_alvo: pd.Timestamp, config_info: Dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with pd.ExcelWriter(path, engine="xlsxwriter", datetime_format="yyyy-mm-dd") as writer:
        # Resumo
        df_cfg = pd.DataFrame([{"parametro": k, "valor": str(v)} for k, v in config_info.items()])
        df_cfg.to_excel(writer, sheet_name="Resumo", index=False)

        # Uma aba por posto
        for cod_decomp, info in sorted(diag.items(), key=lambda x: x[0]):
            sh = f"DECOMP_{cod_decomp}"
            if len(sh) > 31:
                sh = sh[:31]
            params = pd.DataFrame([info["params"]])
            params.to_excel(writer, sheet_name=sh, startrow=0, index=False)

            obs = info["observacoes"].copy()
            if not obs.empty:
                obs = obs.sort_values("data")
                obs.to_excel(writer, sheet_name=sh, startrow=3, index=False)

            proj = info["projecao"].copy()
            if not proj.empty:
                start = 5 + (len(obs) if not obs.empty else 0)
                proj.to_excel(writer, sheet_name=sh, startrow=start, index=False)

# =======================
# Cópia destino datado
# =======================
def copiar_para_destino(destino_base: Path, arquivo: Path, log_cb=None) -> None:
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
    log(f"[ok] Copiado para: {destino}")

# =======================
# GUI
# =======================
class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("Projeção Volumes UHE — RDH / IPDO (exceto Itaipu) / NÍVEIS HOJE (exceto Itaipu)")
        self.geometry("1000x720")

        # Variáveis
        self.var_janela = tk.StringVar(value="ndias")   # ndias | datas
        self.var_ndias = tk.IntVar(value=2)
        self.var_dini = tk.StringVar(value="")
        self.var_dfim = tk.StringVar(value="")

        self.var_target_mode = tk.StringVar(value="sex")  # sex | data
        self.var_target_date = tk.StringVar(value="")

        # Opções
        self.var_use_ipdo_proxy = tk.BooleanVar(value=True)   # IPDO D-1 como proxy (exceto Itaipu)
        self.var_use_niveis    = tk.BooleanVar(value=True)    # NÍVEIS de HOJE (exceto Itaipu)
        self.var_make_diag     = tk.BooleanVar(value=True)    # Excel diagnóstico

        self._build_ui()

    def _build_ui(self):
        pad = {"padx": 8, "pady": 6}

        frm = ttk.Frame(self); frm.pack(fill="x", **pad)
        ttk.Label(frm, text="Janela RDH").grid(row=0, column=0, sticky="w")
        ttk.Radiobutton(frm, text="N dias anteriores (até ontem)", variable=self.var_janela, value="ndias").grid(row=1, column=1, sticky="w")
        ttk.Radiobutton(frm, text="Datas explícitas", variable=self.var_janela, value="datas").grid(row=1, column=2, sticky="w")
        ttk.Label(frm, text="N dias:").grid(row=2, column=0, sticky="e")
        ttk.Spinbox(frm, from_=2, to=30, width=6, textvariable=self.var_ndias).grid(row=2, column=1, sticky="w")
        ttk.Label(frm, text="Data inicial (YYYY-MM-DD):").grid(row=3, column=0, sticky="e")
        ttk.Entry(frm, width=14, textvariable=self.var_dini).grid(row=3, column=1, sticky="w")
        ttk.Label(frm, text="Data final (YYYY-MM-DD):").grid(row=3, column=2, sticky="e")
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
        ttk.Label(frm3, text="IPDO (ontem)").grid(row=0, column=0, sticky="w")
        ttk.Checkbutton(frm3, text="Usar IPDO ontem como proxy quando faltar RDH (exceto Itaipu)", variable=self.var_use_ipdo_proxy).grid(row=1, column=0, sticky="w")

        ttk.Separator(self, orient="horizontal").pack(fill="x", **pad)

        frm4 = ttk.Frame(self); frm4.pack(fill="x", **pad)
        ttk.Label(frm4, text="NÍVEIS DESSEM").grid(row=0, column=0, sticky="w")
        ttk.Checkbutton(frm4, text="Usar níveis de HOJE (injetar como observação) — não afeta Itaipu", variable=self.var_use_niveis).grid(row=1, column=0, sticky="w")

        ttk.Separator(self, orient="horizontal").pack(fill="x", **pad)

        frm5 = ttk.Frame(self); frm5.pack(fill="x", **pad)
        ttk.Checkbutton(frm5, text="Gerar diagnóstico (Excel)", variable=self.var_make_diag).pack(side="left")

        ttk.Separator(self, orient="horizontal").pack(fill="x", **pad)

        frm_btn = ttk.Frame(self); frm_btn.pack(fill="x", **pad)
        ttk.Button(frm_btn, text="Rodar projeção", command=self.on_run).pack(side="left")

        self.txt = tk.Text(self, height=18)
        self.txt.pack(fill="both", expand=True, **pad)
        self._log("Pronto. Configure e clique em 'Rodar projeção'.")

    def _log(self, msg: str):
        self.txt.insert("end", msg + "\n")
        self.txt.see("end")
        self.update_idletasks()

    # Datas via UI
    def _datas_rdh(self) -> Tuple[pd.Timestamp, pd.Timestamp]:
        mode = self.var_janela.get()
        if mode == "datas":
            d1 = parse_date_safe(self.var_dini.get().strip())
            d2 = parse_date_safe(self.var_dfim.get().strip())
            if d1 is None or d2 is None or d1 > d2:
                raise ValueError("Datas explícitas inválidas. Use YYYY-MM-DD.")
            return d1, d2
        n = max(2, int(self.var_ndias.get()))
        d_fim = ontem()
        d_ini = d_fim - pd.Timedelta(days=n-1)
        return d_ini, d_fim

    def _data_alvo(self) -> pd.Timestamp:
        if self.var_target_mode.get() == "data":
            d = parse_date_safe(self.var_target_date.get().strip())
            if d is None:
                raise ValueError("Data-alvo inválida. Use YYYY-MM-DD.")
            return d
        return proxima_sexta()

    def on_run(self):
        try:
            data_ini, data_fim = self._datas_rdh()
            data_alvo = self._data_alvo()
            usar_ipdo_proxy = bool(self.var_use_ipdo_proxy.get())
            usar_niveis = bool(self.var_use_niveis.get())
            make_diag = bool(self.var_make_diag.get())

            self._log("")
            self._log(f"[info] Janela RDH: {data_ini.date()} -> {data_fim.date()}")
            self._log(f"[info] Data-alvo: {data_alvo.date()}")
            self._log(f"[info] IPDO proxy ontem (exceto Itaipu): {usar_ipdo_proxy}")
            self._log(f"[info] Usar níveis de HOJE (não afeta Itaipu): {usar_niveis}")
            self._log(f"[info] Gerar diagnóstico (Excel): {make_diag}")

            engine = create_engine(config.CONNECTION_STRING_URCA)
            with engine.begin() as conn:
                df_rdh = carregar_rdh(conn, data_ini, data_fim)
                df_rdh_it_nivel = carregar_rdh_itaipu_nivel(conn, data_ini, data_fim)  # única fonte p/ Itaipu
                df_ipdo = carregar_ipdo_ontem(conn) if usar_ipdo_proxy else pd.DataFrame()
                df_niveis = carregar_niveis_hoje(conn) if usar_niveis else pd.DataFrame()

            if df_rdh.empty and df_rdh_it_nivel.empty:
                raise RuntimeError("Sem dados RDH na janela escolhida.")

            df_excel = carregar_excel_reservatorios(EXCEL_RESERVATORIOS)

            previsoes, diag = projetar_por_posto(
                df_rdh=df_rdh,
                df_excel=df_excel,
                data_alvo=data_alvo,
                df_rdh_itaipu_nivel=df_rdh_it_nivel,
                usar_ipdo_como_proxy=usar_ipdo_proxy,
                usar_niveis_hoje=usar_niveis,
                df_ipdo_ontem=df_ipdo if not df_ipdo.empty else None,
                df_niveis_hoje=df_niveis if not df_niveis.empty else None,
                log_cb=self._log,
            )

            OUT_DIR.mkdir(parents=True, exist_ok=True)
            atualizar_volume_csv(CSV_ENTRADA, CSV_SAIDA, previsoes)
            self._log(f"[ok] CSV atualizado: {CSV_SAIDA}")

            if make_diag:
                cfg = {
                    "janela_rdh": f"{data_ini.date()} -> {data_fim.date()}",
                    "data_alvo": str(data_alvo.date()),
                    "usar_ipdo_proxy_exceto_itaipu": usar_ipdo_proxy,
                    "usar_niveis_hoje_exceto_itaipu": usar_niveis,
                    "postos_reservatorio_escritos": len(previsoes),
                    "regra_itaipu": "somente RDH nivel; % = 0 se cota<=219, 100 se cota>=220.3, proporcional no intervalo"
                }
                escrever_diagnostico_excel(XLS_DIAG, diag, data_alvo, cfg)
                self._log(f"[ok] Diagnóstico: {XLS_DIAG}")

            copiar_para_destino(DESTINO_BASE_DADGER, CSV_SAIDA, log_cb=self._log)
            self._log("[ok] Processamento concluído.")
            messagebox.showinfo("Concluído", "Projeção finalizada com sucesso.")

        except Exception as e:
            self._log((f"[erro] {e}"))
            messagebox.showerror("Erro", str(e))

# =======================
# Main
# =======================
if __name__ == "__main__":
    app = App()
    app.mainloop()
