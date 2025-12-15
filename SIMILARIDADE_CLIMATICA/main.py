# -*- coding: utf-8 -*-
"""
Similaridade climatológica — CSV PSL/NOAA (histórico, escalável) + Projeções manuais (Excel)
---------------------------------------------------------------------------------------------
- Adicione índices em ENABLED_SOURCES (chave do catálogo, URL, tupla (label,url) ou dict).
- (Opcional) Informe PROJECTIONS_XLSX com um .xlsx contendo projeções manuais.
- Parser robusto p/ CSVs do PSL: cabeçalhos tipo "Date,   SST AMM  missing value ...".
- Datas aceitas: YYYY-MM-DD, YYYY-MM, YYYY/MM, YYYYMM, "year,month", etc.
- Limpeza de sentinelas: -9999.000, -9999, -99.99, -99, -9.99e33, -9.96921e36 → NaN.
- Assinatura = Jan..mês atual + (se houver) meses projetados (ano corrente).
- Score = WEIGHT_CORR * ((1 - corr)/2) + WEIGHT_LEVEL * nMAE (ranking crescente).
- Saídas:
    out/indices_historicos.parquet
    out/metricas_analogos.csv
    out/series_assinatura_atual.csv
    out/series_alinhadas_por_ano.parquet
    out/serie_{INDEX}.csv
    out/comparativos/analogo_{ANO}.csv
    out/plots/analogo_{ANO}.png
    out/projecoes_aplicadas.csv (se houver)
"""

import os
import re
import sys
import math
import logging
import calendar
from io import StringIO
from urllib.parse import urlparse
from datetime import datetime
from dateutil.relativedelta import relativedelta

import requests
import pandas as pd
import numpy as np
import matplotlib.pyplot as plt

# ==========================
# CONFIG — adicione índices aqui (qualquer formato: chave, URL, tupla, dict)
# ==========================
ENABLED_SOURCES = [
    "AMM",
    "DMI",
    "NINO34_ANOM",
    "NINO12_ANOM",
    # Exemplos adicionais:
    # "https://psl.noaa.gov/data/correlation/tna.csv",
    # ("TSA", "https://psl.noaa.gov/data/correlation/tsa.csv"),
    # {"label":"DMI_NOAA", "url":"https://psl.noaa.gov/data/timeseries/month/data/dmi.noaa.long.csv"},
]

# (Opcional) Excel com projeções manuais
# Exemplo de caminho: os.path.join(RAW_DIR, "projecoes_indices.xlsx")
PROJECTIONS_XLSX = None  # defina o caminho do seu arquivo .xlsx (ou deixe None para ignorar)
# C:\Users\FelipeTartaroPereira\Documents\LIPE\SIMILARIDADE_CLIMATICA\PROJECTIONS_XLSX.xlsx
# Catálogo interno (opcional): facilitar inclusão por chave
INDEX_CATALOG = {
    "AMM": {
        "label": "AMM",
        "url": "https://psl.noaa.gov/data/timeseries/month/data/amm.csv",
        "date_col": None, "value_col": None, "date_fmt": "auto",
    },
    "DMI": {
        "label": "DMI",
        "url": "https://psl.noaa.gov/data/timeseries/month/data/dmi.had.long.csv",
        "date_col": None, "value_col": None, "date_fmt": "auto",
    },
    "NINO34_ANOM": {
        "label": "NINO34_ANOM",
        "url": "https://psl.noaa.gov/data/correlation/nina34.anom.csv",
        "date_col": None, "value_col": None, "date_fmt": "auto",
    },
    "NINO12_ANOM": {
        "label": "NINO12_ANOM",
        "url": "https://psl.noaa.gov/data/correlation/nina1.anom.csv",
        "date_col": None, "value_col": None, "date_fmt": "auto",
    },
    # Adicione mais chaves fixas aqui se desejar
}

# ==========================
# Ajustes gerais
# ==========================
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
OUT_DIR = os.path.join(BASE_DIR, "out")
PLOTS_DIR = os.path.join(OUT_DIR, "plots")
COMPARE_DIR = os.path.join(OUT_DIR, "comparativos")
os.makedirs(OUT_DIR, exist_ok=True)
os.makedirs(PLOTS_DIR, exist_ok=True)
os.makedirs(COMPARE_DIR, exist_ok=True)

# Pasta para salvar os brutos baixados
RAW_DIR = r"c:\Users\FelipeTartaroPereira\Documents\LIPE\SIMILARIDADE_CLIMATICA\in"
os.makedirs(RAW_DIR, exist_ok=True)

# Pesos do score
WEIGHT_CORR = 0.5
WEIGHT_LEVEL = 0.5

TOP_K_ANALOGS = 10
MIN_HISTORY_MONTHS = 60  # exige >= 5 anos úteis

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    handlers=[logging.StreamHandler(sys.stdout)]
)

SENTINELS = {
    -9, -9.0, -9.9, -99, -99.0, -99.9, -99.99,
    -999.0, -9999.0, -9999, -9.99e33, -9.96921e36
}

# ==========================
# Helpers de fonte e rotulagem
# ==========================
def guess_label_from_url(url: str) -> str:
    try:
        base = os.path.basename(urlparse(url).path)
        base = re.sub(r"\.csv$|\.txt$|\.data$|\.dat$", "", base, flags=re.I)
        base = re.sub(r"[^\w]+", "_", base).strip("_")
        return base.upper()
    except Exception:
        return "INDEX"

def normalize_enabled_sources(enabled):
    """
    Converte ENABLED_SOURCES (misto de formatos) em uma lista uniforme:
    [{'label':..., 'url':..., 'date_col':..., 'value_col':..., 'date_fmt':...}, ...]
    """
    norm = []
    for item in enabled:
        if isinstance(item, str):
            if re.match(r"^https?://", item, flags=re.I):  # URL direta
                norm.append({
                    "label": guess_label_from_url(item),
                    "url": item, "date_col": None, "value_col": None, "date_fmt": "auto",
                })
            elif item in INDEX_CATALOG:  # chave do catálogo
                meta = INDEX_CATALOG[item].copy()
                meta.setdefault("date_col", None)
                meta.setdefault("value_col", None)
                meta.setdefault("date_fmt", "auto")
                norm.append(meta)
            else:
                logging.warning("Chave/URL inválida em ENABLED_SOURCES: %s (ignorado)", item)
        elif isinstance(item, (tuple, list)) and len(item) >= 2:
            label, url = item[0], item[1]
            norm.append({
                "label": str(label), "url": str(url),
                "date_col": None, "value_col": None, "date_fmt": "auto",
            })
        elif isinstance(item, dict) and "url" in item:
            m = {
                "label": item.get("label") or guess_label_from_url(item["url"]),
                "url": item["url"],
                "date_col": item.get("date_col"),
                "value_col": item.get("value_col"),
                "date_fmt": item.get("date_fmt", "auto"),
            }
            norm.append(m)
        else:
            logging.warning("Formato não reconhecido em ENABLED_SOURCES: %r (ignorado)", item)
    return norm

# ==========================
# HTTP helpers
# ==========================
def http_get(url, timeout=30):
    if url.startswith("file://"):
        path = url.replace("file://", "")
        with open(path, "rb") as f:
            content = f.read()
        class _Resp:
            def __init__(self, content): self.content = content
        return _Resp(content)
    if os.path.exists(url):
        with open(url, "rb") as f:
            content = f.read()
        class _Resp:
            def __init__(self, content): self.content = content
        return _Resp(content)
    headers = {"User-Agent": "Mozilla/5.0 (compatible; MetenergyBot/1.0)"}
    r = requests.get(url, headers=headers, timeout=timeout)
    r.raise_for_status()
    return r

def _safe_name_from_url(url: str) -> str:
    try:
        p = urlparse(url)
        name = (p.netloc + p.path).replace("/", "_").replace("\\", "_")
        if not os.path.splitext(name)[1]:
            name += ".csv"
        return name
    except Exception:
        return os.path.basename(url) or "download.csv"

def save_raw_content(url: str, content: bytes):
    fn = _safe_name_from_url(url)
    path = os.path.join(RAW_DIR, fn)
    with open(path, "wb") as f:
        f.write(content)
    return path

# ==========================
# Parser CSV robusto (PSL)
# ==========================
def _normalize_columns(df: pd.DataFrame) -> pd.DataFrame:
    df = df.copy()
    df.columns = [re.sub(r"\s+", " ", str(c)).strip().lower() for c in df.columns]
    return df

def _clean_numeric(series: pd.Series) -> pd.Series:
    s = pd.to_numeric(series, errors="coerce")
    s = s.replace(list(SENTINELS), np.nan)
    s = s.mask(~np.isfinite(s))
    return s

def _parse_time_auto(s: pd.Series) -> pd.Series:
    st = s.astype(str).str.strip().str.replace(r"[/_]", "-", regex=True)
    for fmt in ("%Y-%m-%d", "%Y-%m", "%Y%m", "%Y/%m", "%Y %m", "%Y %b", "%Y %B"):
        dt = pd.to_datetime(st, format=fmt, errors="coerce")
        if dt.notna().sum() >= max(3, int(0.5 * len(st))):
            return dt.map(lambda x: pd.Timestamp(year=x.year, month=x.month, day=1) if pd.notna(x) else pd.NaT)
    dt = pd.to_datetime(st, errors="coerce")
    return dt.map(lambda x: pd.Timestamp(year=x.year, month=x.month, day=1) if pd.notna(x) else pd.NaT)

def _parse_date_cols(df: pd.DataFrame, meta: dict) -> pd.Series:
    cols = list(df.columns)
    # year + month
    ycols = [c for c in cols if c in ("year", "yr", "yyyy")]
    mcols = [c for c in cols if c in ("month", "mon", "mo", "mm")]
    if ycols and mcols:
        y = pd.to_numeric(df[ycols[0]], errors="coerce")
        m = pd.to_numeric(df[mcols[0]], errors="coerce")
        return pd.to_datetime(dict(year=y, month=m, day=1), errors="coerce")
    # date/time indicada
    dc = (meta.get("date_col") or "").lower()
    if dc and dc in df.columns:
        if meta.get("date_fmt") and meta["date_fmt"] != "auto":
            return pd.to_datetime(df[dc].astype(str).str.strip(), format=meta["date_fmt"], errors="coerce")
        return _parse_time_auto(df[dc])
    # tentar 'date'/'time'/'data'
    for cand in ("date", "time", "data"):
        if cand in df.columns:
            return _parse_time_auto(df[cand])
    # tentar 'yyyymm'
    for c in df.columns:
        if re.fullmatch(r"y{2,4}m{2}", c):
            return pd.to_datetime(df[c].astype(str), format="%Y%m", errors="coerce")
    raise ValueError("Não foi possível identificar coluna de data (time/date ou year+month).")

def _choose_value_col(df: pd.DataFrame, meta: dict) -> str:
    if meta.get("value_col"):
        vc = meta["value_col"].lower()
        if vc in df.columns:
            return vc
    date_like = {"date", "time", "data", "year", "yr", "yyyy", "month", "mon", "mo", "mm"}
    numeric_cols = [c for c in df.columns if c not in date_like and pd.to_numeric(df[c], errors="coerce").notna().any()]
    if not numeric_cols:
        raise ValueError("Nenhuma coluna numérica de valores encontrada no CSV.")
    return numeric_cols[0]

def _find_header_or_data_start(lines):
    # 1) header claro
    for i, ln in enumerate(lines):
        low = ln.strip().lower()
        if not low:
            continue
        if re.match(r"^\s*(date|time)\s*[,;\t]", low):
            return i, True
        if re.match(r"^\s*(year|yr|yyyy)\s*[,;\t]\s*(month|mon|mo|mm)\b", low):
            return i, True
        if ("," in low) and (re.search(r"\d", low) is None):
            return i, True
    # 2) primeira linha de dados
    for i, ln in enumerate(lines):
        s = ln.strip()
        if not s:
            continue
        if re.match(r"^\d{4}-\d{2}-\d{2}\s*[,;\t]", s):   return i, False
        if re.match(r"^\d{4}-\d{1,2}\s*[,;\t]", s):      return i, False
        if re.match(r"^\d{4}\s*[,;\t]\s*\d{1,2}\s*[,;\t]", s): return i, False
        if re.match(r"^\d{4}-\d{2}-\d{2}\s+\S+", s):     return i, False
        if re.match(r"^\d{4}\s+\d{1,2}\s+\S+", s):       return i, False
    # 3) fallback
    for i, ln in enumerate(lines):
        if ln.strip():
            return i, False
    return 0, False

def _read_psl_csv_with_preamble(content_bytes: bytes) -> pd.DataFrame:
    text = content_bytes.decode("utf-8", errors="ignore")
    lines = text.splitlines()
    start, has_header = _find_header_or_data_start(lines)
    text_data = "\n".join(lines[start:])

    if has_header:
        try:
            df = pd.read_csv(StringIO(text_data), comment="#", skipinitialspace=True)
        except Exception:
            df = pd.read_csv(StringIO(text_data), sep=r"\s+|,", engine="python", comment="#", skipinitialspace=True)
        if df.empty or df.shape[1] == 1:
            df = pd.read_csv(StringIO(text_data), sep=r"[,\s]+", engine="python", comment="#", skipinitialspace=True)
    else:
        first = lines[start].strip()
        sep = "," if ("," in first) else r"\s+"
        tokens = re.split(r"[,\s]+", first)
        if re.match(r"^\d{4}-\d{2}-\d{2}$", tokens[0]) and len(tokens) >= 2:
            names = ["date", "value"]
        elif re.match(r"^\d{4}-\d{1,2}$", tokens[0]) and len(tokens) >= 2:
            names = ["date", "value"]
        elif re.match(r"^\d{4}$", tokens[0]) and len(tokens) >= 3 and re.match(r"^\d{1,2}$", tokens[1]):
            names = ["year", "month", "value"]
        else:
            names = None

        if names is not None:
            df = pd.read_csv(StringIO(text_data), sep=sep, engine="python",
                             header=None, names=names, comment="#", skipinitialspace=True)
        else:
            df = pd.read_csv(StringIO(text_data), sep=r"[,\s]+", engine="python",
                             header=None, comment="#", skipinitialspace=True)

    return _normalize_columns(df)

# ==========================
# Coleta e limpeza (histórico)
# ==========================
def fetch_csv_index_timeseries(meta: dict):
    label = meta["label"]
    url = meta["url"]
    logging.info("Baixando CSV: %s | %s", label, url)
    r = http_get(url)
    content = r.content
    saved = save_raw_content(url, content)
    logging.info("Arquivo bruto salvo em: %s", saved)

    df = _read_psl_csv_with_preamble(content)
    date = _parse_date_cols(df, meta)
    vcol = _choose_value_col(df, meta)
    val = _clean_numeric(df[vcol])

    out = pd.DataFrame({"date": date, "value": val}).dropna(subset=["date"])
    out = out[pd.notna(out["value"])]
    out = out.sort_values("date").reset_index(drop=True)

    # recorta até mês atual (evita meses futuros "parciais")
    today = pd.Timestamp(datetime.utcnow().date().replace(day=1))
    out = out[out["date"] <= today]

    if out["value"].notna().sum() < MIN_HISTORY_MONTHS:
        raise ValueError(f"Série muito curta para {label}")

    out["index"] = label
    return out[["index", "date", "value"]]

def collect_all_indices(enabled_sources):
    metas = normalize_enabled_sources(enabled_sources)
    labels = ", ".join(m["label"] for m in metas)
    logging.info("Índices habilitados: %s", labels if labels else "(nenhum)")

    frames = []
    for meta in metas:
        try:
            frames.append(fetch_csv_index_timeseries(meta))
        except Exception as e:
            logging.warning("Falhou %s: %s", meta.get("label", meta.get("url","(sem label)")), e)
    if not frames:
        raise RuntimeError("Nenhuma série histórica válida coletada.")
    all_df = pd.concat(frames, ignore_index=True)
    all_df = all_df.drop_duplicates(["index", "date"]).sort_values(["index", "date"])
    logging.info("Histórico coletado: %d índices, %d linhas.", all_df["index"].nunique(), len(all_df))
    return all_df

# ==========================
# Projeções manuais (Excel)
# ==========================
def _normalize_proj_columns(df: pd.DataFrame) -> pd.DataFrame:
    df = df.copy()
    df.columns = [re.sub(r"\s+", " ", str(c)).strip().lower() for c in df.columns]
    return df

def _parse_proj_dates(df: pd.DataFrame) -> pd.Series:
    cols = list(df.columns)
    # year + month
    ycols = [c for c in cols if c in ("year","yr","yyyy","ano")]
    mcols = [c for c in cols if c in ("month","mon","mo","mm","mes")]
    if ycols and mcols:
        y = pd.to_numeric(df[ycols[0]], errors="coerce")
        m = pd.to_numeric(df[mcols[0]], errors="coerce")
        return pd.to_datetime(dict(year=y, month=m, day=1), errors="coerce")
    # date/time/data
    for cand in ("date","time","data","dt"):
        if cand in df.columns:
            return _parse_time_auto(df[cand])
    raise ValueError("Projeções: não foi possível identificar coluna de data (date ou year+month).")

def load_manual_projections(xlsx_path: str) -> pd.DataFrame:
    if not xlsx_path or not os.path.exists(xlsx_path):
        return pd.DataFrame(columns=["index","date","value"])
    logging.info("Lendo projeções do Excel: %s", xlsx_path)
    frames = []
    xls = pd.ExcelFile(xlsx_path)
    for sheet in xls.sheet_names:
        df = pd.read_excel(xls, sheet_name=sheet)
        if df is None or df.empty:
            continue
        df = _normalize_proj_columns(df)
        # coluna índice: index / label / indice
        idx_col = None
        for cand in ("index","label","indice"):
            if cand in df.columns:
                idx_col = cand
                break
        if idx_col is None:
            logging.warning("Projeções: aba '%s' ignorada (sem coluna index/label/indice).", sheet)
            continue
        # data
        try:
            dt = _parse_proj_dates(df)
        except Exception as e:
            logging.warning("Projeções: aba '%s' ignorada (%s).", sheet, e)
            continue
        # valor
        val_col = None
        for cand in ("value","valor","val","forecast","proj","projection"):
            if cand in df.columns:
                val_col = cand
                break
        if val_col is None:
            # pega primeira coluna numérica não-índice não-data
            skip = {idx_col, "date","time","data","dt","year","yr","yyyy","ano","month","mon","mo","mm","mes"}
            candidates = [c for c in df.columns if c not in skip and pd.to_numeric(df[c], errors="coerce").notna().any()]
            if not candidates:
                logging.warning("Projeções: aba '%s' ignorada (sem coluna de valor).", sheet)
                continue
            val_col = candidates[0]

        part = pd.DataFrame({
            "index": df[idx_col].astype(str).str.strip(),
            "date": dt,
            "value": _clean_numeric(df[val_col])
        })
        part = part.dropna(subset=["index","date","value"])
        frames.append(part)
    if not frames:
        logging.warning("Nenhuma projeção válida encontrada em %s.", xlsx_path)
        return pd.DataFrame(columns=["index","date","value"])

    proj = pd.concat(frames, ignore_index=True)
    # normaliza rótulos (vamos reconciliar com histórico mais à frente, case-insensitive)
    proj["index"] = proj["index"].astype(str).str.strip()
    # força dia=1
    proj["date"] = proj["date"].map(lambda x: pd.Timestamp(year=x.year, month=x.month, day=1) if pd.notna(x) else x)
    proj = proj.sort_values(["index","date"]).reset_index(drop=True)
    logging.info("Projeções lidas: %d linhas, %d índices.", len(proj), proj["index"].nunique())
    return proj

def apply_projections(df_hist: pd.DataFrame, df_proj: pd.DataFrame):
    """
    Retorna:
      - df_aug: histórico + projeções aplicadas (projeção substitui mesmo (index,date))
      - proj_keys: set((index,date)) com as datas projetadas (para flags/plots)
      - target_months: meses de Jan..max(today, max proj date do ano corrente)
    """
    if df_proj is None or df_proj.empty:
        today = pd.Timestamp(datetime.utcnow().date().replace(day=1))
        target_months = build_month_range_jan_to(today)
        return df_hist.copy(), set(), target_months

    # mapeia index (case-insensitive) para rótulo do histórico
    hist_labels = list(df_hist["index"].unique())
    canon_map = {lab.lower(): lab for lab in hist_labels}
    # reconcilia proj.index com histórico
    df_proj = df_proj.copy()
    df_proj["index_lc"] = df_proj["index"].str.lower()
    df_proj["index"] = df_proj["index_lc"].map(canon_map)
    df_proj = df_proj.dropna(subset=["index","date","value"])[["index","date","value"]]
    if df_proj.empty:
        logging.warning("Projeções: nenhuma linha casou com os índices do histórico (verifique rótulos).")
        today = pd.Timestamp(datetime.utcnow().date().replace(day=1))
        target_months = build_month_range_jan_to(today)
        return df_hist.copy(), set(), target_months

    # define fim da assinatura (máximo entre mês atual e maior data projetada do ANO CORRENTE)
    today = pd.Timestamp(datetime.utcnow().date().replace(day=1))
    cur_year = today.year
    max_proj = df_proj[df_proj["date"].dt.year == cur_year]["date"].max()
    end = today if pd.isna(max_proj) else max(today, max_proj)
    target_months = build_month_range_jan_to(end)

    # aplica: remove duplicatas e substitui por projeção
    key = ["index","date"]
    df_aug = df_hist.copy()
    # remove entradas a serem substituídas
    to_replace = df_proj[key].drop_duplicates()
    if not to_replace.empty:
        df_aug = df_aug.merge(to_replace.assign(_rm=1), on=key, how="left")
        df_aug = df_aug[df_aug["_rm"].isna()].drop(columns=["_rm"])
    # anexa projeções
    df_aug = pd.concat([df_aug, df_proj[key + ["value"]]], ignore_index=True)
    df_aug = df_aug.drop_duplicates(key, keep="last").sort_values(["index","date"]).reset_index(drop=True)

    proj_keys = set(map(tuple, df_proj[key].itertuples(index=False, name=None)))
    # salva controle
    df_proj_out = df_proj.copy()
    df_proj_out.to_csv(os.path.join(OUT_DIR, "projecoes_aplicadas.csv"), index=False)

    return df_aug, proj_keys, target_months

# ==========================
# Assinatura do ano corrente
# ==========================
def build_month_range_jan_to(end_date: pd.Timestamp):
    start = pd.Timestamp(year=end_date.year, month=1, day=1)
    seq, m = [], start
    while m <= end_date:
        seq.append(m)
        m = m + relativedelta(months=1)
    return seq

def build_current_months(today=None):
    if today is None:
        today = pd.Timestamp(datetime.utcnow().date().replace(day=1))
    return build_month_range_jan_to(today)

def _signature_vector_positional(df_long, dates_list):
    pieces = []
    for pos, d in enumerate(dates_list, start=1):
        sub = df_long[df_long["date"] == d][["index", "value"]].copy()
        if sub.empty:
            continue
        sub["feat"] = sub["index"] + f"|pos{pos:02d}"
        pieces.append(sub.set_index("feat")["value"])
    if not pieces:
        return pd.Series(dtype=float)
    return pd.concat(pieces, axis=0).dropna()

# ==========================
# Métricas e Ranking
# ==========================
def _corr_pair(vec_a, vec_b, min_overlap=6):
    common = vec_a.index.intersection(vec_b.index)
    if len(common) < min_overlap:
        return None, 0
    a = vec_a.loc[common].astype(float).values
    b = vec_b.loc[common].astype(float).values
    if len(a) < 2 or np.std(a) == 0 or np.std(b) == 0:
        return None, len(common)
    return float(np.corrcoef(a, b)[0, 1]), len(common)

def _level_errors(current_panel, hist_panel, scales_by_index):
    common = current_panel.index.intersection(hist_panel.index)
    if len(common) == 0:
        return None
    a = current_panel.loc[common].astype(float).values
    b = hist_panel.loc[common].astype(float).values

    mae = float(np.mean(np.abs(a - b)))
    rmse = float(np.sqrt(np.mean((a - b) ** 2)))

    idx_names = [c.split("|")[0] for c in common]
    scales = np.array([scales_by_index.get(i, np.nan) for i in idx_names], dtype=float)
    scales[~np.isfinite(scales) | (scales == 0.0)] = np.nan
    norm_abs = np.abs(a - b) / scales
    norm_sq = ((a - b) / scales) ** 2
    norm_abs = norm_abs[np.isfinite(norm_abs)]
    norm_sq = norm_sq[np.isfinite(norm_sq)]
    nmae = float(np.mean(norm_abs)) if len(norm_abs) else np.nan
    nrmse = float(np.sqrt(np.mean(norm_sq))) if len(norm_sq) else np.nan

    return {"mae": mae, "rmse": rmse, "nmae": nmae, "nrmse": nrmse, "n": int(len(common))}

def rank_year_analogs(df_hist, df_aug, target_months, min_overlap=6):
    """
    df_hist: somente histórico (para escalas)
    df_aug: histórico + projeções aplicadas (para assinatura do ano corrente)
    target_months: meses Jan..(mês final considerado: atual ou projetado)
    """
    today = pd.Timestamp(datetime.utcnow().date().replace(day=1))
    target_year = today.year

    ref_vec = _signature_vector_positional(df_aug, target_months)
    if ref_vec.empty:
        logging.warning("Assinatura do ano atual vazia; verifique dados.")
        empty = pd.DataFrame(columns=["year","score","corr","mae","rmse","nmae","nrmse","n","months_used"])
        return empty

    scales_by_index = df_hist.groupby("index")["value"].std().to_dict()
    cur_panel = ref_vec.copy(); cur_panel.name = "value"

    years = sorted({int(d.year) for d in df_hist["date"].unique() if isinstance(d, pd.Timestamp)})
    years = [y for y in years if y < target_year]

    rows = []
    for y in years:
        hist_months = [pd.Timestamp(year=y, month=d.month, day=1) for d in target_months]
        hist_vec = _signature_vector_positional(df_hist, hist_months)
        corr, _ = _corr_pair(ref_vec, hist_vec, min_overlap=min_overlap)
        hist_panel = hist_vec.copy(); hist_panel.name = "value"
        errs = _level_errors(cur_panel, hist_panel, scales_by_index)
        if errs is None:
            continue
        d_corr = None if corr is None else (1.0 - corr) / 2.0
        if d_corr is None or not np.isfinite(errs["nmae"]):
            continue
        score = WEIGHT_CORR * d_corr + WEIGHT_LEVEL * errs["nmae"]
        rows.append({
            "year": y,
            "score": float(score),
            "corr": float(corr),
            "mae": errs["mae"],
            "rmse": errs["rmse"],
            "nmae": errs["nmae"],
            "nrmse": errs["nrmse"],
            "n": int(errs["n"]),
            "months_used": int(errs["n"]),
        })
    rank = pd.DataFrame(rows).sort_values("score", ascending=True).reset_index(drop=True)
    return rank

# ==========================
# Exports (inclui flag de projeção)
# ==========================
def export_series_by_index(df_hist, df_aug, target_months, proj_keys, out_dir):
    today = pd.Timestamp(datetime.utcnow().date().replace(day=1))

    # Série do ano atual (observado+projetado)
    cur_rows = []
    for pos, d in enumerate(target_months, start=1):
        for idx in df_aug["index"].unique():
            v = df_aug.loc[(df_aug["index"] == idx) & (df_aug["date"] == d), "value"]
            if len(v):
                is_proj = (idx, d) in proj_keys
                cur_rows.append({
                    "index": idx, "year": "current", "pos": pos, "month": d.month, "date": d,
                    "value": float(v.iloc[0]),
                    "is_projected": bool(is_proj),
                })
    cur_df = pd.DataFrame(cur_rows).sort_values(["index","pos"])
    cur_df.to_csv(os.path.join(out_dir, "series_assinatura_atual.csv"), index=False)

    # Painel por ano (histórico somente)
    years = sorted({int(d.year) for d in df_hist["date"].unique() if isinstance(d, pd.Timestamp)})
    panel_rows = []
    for y in years:
        hist_months = [pd.Timestamp(year=y, month=d.month, day=1) for d in target_months]
        for pos, d in enumerate(hist_months, start=1):
            for idx in df_hist["index"].unique():
                v = df_hist.loc[(df_hist["index"] == idx) & (df_hist["date"] == d), "value"]
                if len(v):
                    panel_rows.append({
                        "index": idx, "year": int(y), "pos": pos, "month": d.month, "date": d,
                        "value": float(v.iloc[0])
                    })
    panel = pd.DataFrame(panel_rows).sort_values(["index","year","pos"])
    panel.to_parquet(os.path.join(out_dir, "series_alinhadas_por_ano.parquet"), index=False)

    # CSV por índice (útil para auditoria)
    for idx in df_aug["index"].unique():
        sub_cur = cur_df[cur_df["index"] == idx].copy()
        sub_hist = panel[panel["index"] == idx].copy()
        sub_all = pd.concat([sub_cur.assign(is_current=True), sub_hist.assign(is_current=False)], ignore_index=True)
        sub_all.sort_values(["is_current","year","pos"], ascending=[False, True, True], inplace=True)
        simple = re.split(r"[ (\[]", idx)[0]
        sub_all.to_csv(os.path.join(out_dir, f"serie_{simple}.csv"), index=False)

    return cur_df, panel

def export_comparison_tables(rank, cur_df, panel, out_dir, top_k=TOP_K_ANALOGS):
    if rank.empty:
        return
    indices = list(cur_df["index"].unique())
    month_abbr = [calendar.month_abbr[m] for m in range(1, 13)]

    for _, row in rank.head(top_k).iterrows():
        year = int(row["year"])
        Npos = int(cur_df["pos"].max())
        base = pd.DataFrame({"pos": range(1, Npos+1)})
        base["month_label"] = [month_abbr[(i-1) % 12] for i in base["pos"]]

        for idx in indices:
            short = re.split(r"[ (\[]", idx)[0]
            cur_i = cur_df[cur_df["index"] == idx][["pos","value"]].rename(columns={"value": f"{short}_Atual"})
            hist_i = panel[(panel["index"] == idx) & (panel["year"] == year)][["pos","value"]].rename(columns={"value": f"{short}_{year}"})
            merged = base.merge(cur_i, on="pos", how="left").merge(hist_i, on="pos", how="left")
            base[f"{short}_Atual"] = merged[f"{short}_Atual"]
            base[f"{short}_{year}"] = merged[f"{short}_{year}"]
            base[f"{short}_Delta"] = base[f"{short}_Atual"] - base[f"{short}_{year}"]

        out_csv = os.path.join(out_dir, "comparativos", f"analogo_{year}.csv")
        base.to_csv(out_csv, index=False)
        logging.info("Comparativo salvo: %s", out_csv)

# ==========================
# Plots (pontilhado para projeção)
# ==========================
def _best_grid(n):
    cols = int(math.ceil(math.sqrt(n)))
    rows = int(math.ceil(n / cols))
    return rows, cols

def plot_analogs_figures(rank, cur_df, panel, out_dir, top_k=TOP_K_ANALOGS):
    if rank.empty:
        logging.warning("Ranking vazio — nada para plotar.")
        return

    Npos = int(cur_df["pos"].max())
    month_order = [calendar.month_abbr[m] for m in range(1, 13)]
    months_labels = [month_order[(i-1) % 12] for i in range(1, Npos+1)]
    indices = list(cur_df["index"].unique())
    n = len(indices)
    r, c = _best_grid(n)

    for _, row in rank.head(top_k).iterrows():
        year = int(row["year"])
        fig, axes = plt.subplots(r, c, figsize=(6*c + 1, 3.8*r))
        axes = np.array(axes).reshape(-1) if isinstance(axes, np.ndarray) else np.array([axes])

        for i, idx in enumerate(indices):
            ax = axes[i]
            cur_idx = cur_df[cur_df["index"] == idx].copy()
            hist_idx = panel[(panel["index"] == idx) & (panel["year"] == year)].copy()

            if cur_idx.empty or hist_idx.empty:
                ax.text(0.5, 0.5, f"Sem dados para {idx}", ha="center", va="center")
                ax.axis("off")
                continue

            x = cur_idx["pos"].values
            y_cur = cur_idx["value"].values
            is_proj = cur_idx["is_projected"].values if "is_projected" in cur_df.columns else np.zeros_like(y_cur, dtype=bool)

            common_pos = np.intersect1d(cur_idx["pos"].values, hist_idx["pos"].values)
            x_hist = hist_idx[hist_idx["pos"].isin(common_pos)]["pos"].values
            y_hist = hist_idx[hist_idx["pos"].isin(common_pos)]["value"].values

            short = re.split(r"[ (\[]", idx)[0]

            # Análogo (linha sólida)
            ax.plot(x_hist, y_hist, label=f"{short} {year}", linewidth=2)

            # Atual observado (sólido) e projetado (pontilhado)
            obs_mask = ~is_proj
            proj_mask = is_proj
            if obs_mask.any():
                ax.plot(x[obs_mask], y_cur[obs_mask], label=f"{short} Atual (obs)", linewidth=2)
            if proj_mask.any():
                ax.plot(x[proj_mask], y_cur[proj_mask], linestyle="--", label=f"{short} Atual (proj)", linewidth=2)

            ax.set_xticks(cur_df["pos"].unique())
            ax.set_xticklabels(months_labels[:len(cur_df["pos"].unique())], rotation=0)
            ax.set_title(idx)
            ax.grid(True, alpha=0.3)
            ax.legend(loc="best", fontsize=9)

        for j in range(n, len(axes)):
            axes[j].axis("off")

        fig.suptitle(f"Ano análogo: {year} | score={row['score']:.3f} | corr={row['corr']:.3f} | nMAE={row['nmae']:.3f}",
                     fontsize=12, y=0.98)
        fig.tight_layout(rect=[0, 0, 1, 0.95])
        out_png = os.path.join(out_dir, "plots", f"analogo_{year}.png")
        fig.savefig(out_png, dpi=150)
        plt.close(fig)
        logging.info("Figura salva: %s", out_png)

# ==========================
# Main
# ==========================
def main():
    # 1) histórico
    df_hist = collect_all_indices(ENABLED_SOURCES)
    df_hist.to_parquet(os.path.join(OUT_DIR, "indices_historicos.parquet"), index=False)

    # 2) projeções (opcional) e aplicação
    df_proj = load_manual_projections(PROJECTIONS_XLSX)
    df_aug, proj_keys, target_months = apply_projections(df_hist, df_proj)

    # 3) ranking usando assinatura (hist+projeções aplicadas)
    logging.info(">>> Calculando ranking (score = forma + nível)…")
    rank = rank_year_analogs(df_hist=df_hist, df_aug=df_aug, target_months=target_months, min_overlap=6)

    rank_csv = os.path.join(OUT_DIR, "metricas_analogos.csv")
    rank.to_csv(rank_csv, index=False)
    logging.info("Ranking salvo em: %s", rank_csv)
    if not rank.empty:
        logging.info("\nTop 10 anos (score menor = mais similar):\n%s", rank.head(10).to_string(index=False))

    # 4) export das séries (inclui flag is_projected)
    logging.info(">>> Exportando séries alinhadas…")
    cur_df, panel = export_series_by_index(df_hist, df_aug, target_months, proj_keys, OUT_DIR)

    # 5) comparativos e figuras
    logging.info(">>> Gerando tabelas comparativas…")
    export_comparison_tables(rank, cur_df, panel, OUT_DIR, top_k=TOP_K_ANALOGS)

    logging.info(">>> Gerando figuras…")
    plot_analogs_figures(rank, cur_df, panel, OUT_DIR, top_k=TOP_K_ANALOGS)

    logging.info("Concluído.")

if __name__ == "__main__":
    main()
