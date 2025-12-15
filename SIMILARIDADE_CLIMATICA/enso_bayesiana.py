# -*- coding: utf-8 -*-
"""
ENSO (Niño3.4) -> RQA/Embedding -> Regressão Bayesiana (BayesianRidge)
Previsão multi-step direta (t+1..t+H) com incerteza analítica e os mesmos plots
do pipeline anterior (fan chart, métricas por horizonte, suite direcional, backtests).

Saídas: pasta "saiada_bayesiana/"
Requisitos: numpy, pandas, matplotlib, scikit-learn, scipy
"""

# =========================
# ======= CONFIG ==========
# =========================
from dataclasses import dataclass
from typing import Optional, Tuple, List, Dict, Any
import os

@dataclass
class Config:
    # dados
    caminho_csv: str = r"C:\Users\FelipeTartaroPereira\Documents\LIPE\SIMILARIDADE_CLIMATICA\in\psl.noaa.gov_data_correlation_nina34.anom.csv"
    coluna_data: Optional[str] = None
    coluna_valor: Optional[str] = None

    # RQA/embedding
    max_lag_tau: int = 24
    embedding_m_fixo: int = 3
    im_nbins: int = 32
    im_savgol_window: int = 7
    im_savgol_poly: int = 2
    im_min_prominence: float = 0.02

    # RQA janela móvel
    rqa_habilitar: bool = True
    rqa_window: int = 36
    rqa_step: int = 1
    rqa_epsilon_quantile: float = 0.1
    rqa_lmin: int = 2
    rqa_vmin: int = 2
    rqa_embed_m: int = 3
    rqa_tau: int = 1

    # horizonte
    horizonte: int = 6
    anos_validacao: int = 5
    anos_teste: int = 5

    # I/O
    pasta_saidas: str = "saiada_bayesiana"  # <- conforme solicitado

CFG = Config()

# =========================
# ===== IMPORTS ===========
# =========================
import warnings
warnings.filterwarnings("ignore", category=UserWarning)

import random
import numpy as np
import pandas as pd
import matplotlib.pyplot as plt
import pickle

from sklearn.preprocessing import StandardScaler
from sklearn.metrics import (
    mean_absolute_error, mean_squared_error, precision_recall_fscore_support,
    confusion_matrix, roc_curve, roc_auc_score
)
try:
    from sklearn.calibration import calibration_curve
except Exception:
    calibration_curve = None

from sklearn.linear_model import BayesianRidge
from scipy.signal import savgol_filter, find_peaks
from scipy.stats import norm

# Seeds
random.seed(42)
np.random.seed(42)

# =========================
# ===== UTILIDADES PD =====
# =========================
def ler_serie_csv(caminho_csv: str, coluna_data: Optional[str], coluna_valor: Optional[str]) -> pd.Series:
    df = pd.read_csv(caminho_csv)
    def _norm(c: str) -> str:
        return " ".join(str(c).strip().split())
    df.columns = [_norm(c) for c in df.columns]

    if len(df.columns) == 2 and (coluna_data is None or coluna_valor is None):
        coluna_data = df.columns[0]; coluna_valor = df.columns[1]

    if coluna_data is None:
        for cand in ["Date", "date", "time", "TIME", "data", "Data", "YEAR_MONTH"]:
            if cand in df.columns:
                coluna_data = cand; break
    if coluna_valor is None:
        for cand in ["anom", "Anom", "nino3.4", "nina34", "NINO3_4", "value", "VALUE"]:
            if cand in df.columns:
                coluna_valor = cand; break
        if coluna_valor is None and len(df.columns) == 2:
            coluna_valor = df.columns[1] if df.columns[0] == coluna_data else df.columns[0]

    if coluna_data is None or coluna_valor is None:
        raise ValueError(f"Não foi possível detectar colunas. Colunas: {df.columns.tolist()}")

    def parse_data(x):
        sx = str(x)
        for fmt in ["%Y-%m-%d", "%Y-%m", "%Y/%m/%d", "%Y/%m", "%Y%m", "%Y"]:
            try: return pd.to_datetime(sx, format=fmt)
            except Exception: pass
        return pd.to_datetime(sx, errors="coerce")

    datas = df[coluna_data].apply(parse_data)
    valores = pd.to_numeric(df[coluna_valor], errors="coerce")

    sentinelas = [-9999.000, -9999, -99.99, -9.99e33, -9.96921e36]
    for s in sentinelas: valores = valores.replace(s, np.nan)

    serie = pd.Series(valores.values, index=datas.values).sort_index().dropna()
    try:   serie = serie.asfreq("MS")
    except: serie = serie.resample("MS").mean()
    return serie.dropna()

# =========================
# === τ por Informação Mútua
# =========================
def informacao_mutua(serie: np.ndarray, max_lag: int = 24, nbins: int = 32) -> np.ndarray:
    x = serie.astype(float)
    hist, edges = np.histogram(x, bins=nbins, density=True)
    p_x = (hist + 1e-12); p_x = p_x / p_x.sum()

    def digitize(v): return np.clip(np.digitize(v, edges[:-1], right=False) - 1, 0, nbins - 1)
    bins_x = digitize(x)
    im = np.zeros(max_lag, dtype=float)
    for tau in range(1, max_lag + 1):
        a = bins_x[:-tau]; b = bins_x[tau:]
        p_xy = np.zeros((nbins, nbins), dtype=np.float64)
        for i, j in zip(a, b): p_xy[i, j] += 1.0
        p_xy = (p_xy + 1e-12); p_xy = p_xy / p_xy.sum()
        p_y = p_xy.sum(axis=0)
        val = 0.0
        for i in range(nbins):
            for j in range(nbins):
                val += p_xy[i, j] * np.log(p_xy[i, j] / (p_x[i] * p_y[j]))
        im[tau - 1] = max(val, 0.0)
    return im

def _primeiro_minimo_robusto(curva: np.ndarray, window: int, poly: int, min_prominence: float) -> int:
    if window % 2 == 0: window += 1
    if window < 5: window = 5
    wl = min(window, len(curva) - (1 - len(curva) % 2)) if len(curva) >= 5 else len(curva) - 1
    wl = max(3, wl if wl % 2 else wl - 1)
    y = savgol_filter(curva, window_length=wl, polyorder=min(poly, 3))
    inv = -y
    peaks, _ = find_peaks(inv, prominence=min_prominence)
    if peaks.size > 0: return int(peaks.min() + 1)
    for i in range(1, len(curva) - 1):
        if y[i] < y[i-1] and y[i] < y[i+1]: return i + 1
    return int(np.argmin(y) + 1)

def otimizar_tau_MI(serie: pd.Series, cfg: Config) -> Tuple[int, np.ndarray]:
    im = informacao_mutua(serie.values, max_lag=cfg.max_lag_tau, nbins=cfg.im_nbins)
    tau = _primeiro_minimo_robusto(im, cfg.im_savgol_window, cfg.im_savgol_poly, cfg.im_min_prominence)
    tau = int(max(1, min(tau, cfg.max_lag_tau)))
    return tau, im

# =========================
# === Embedding & features
# =========================
def construir_embedding(serie: pd.Series, tau: int, m: int) -> Tuple[np.ndarray, pd.DatetimeIndex]:
    x = serie.values.astype(float)
    n = len(x) - (m - 1) * tau
    if n <= 0: raise ValueError(f"Série curta para tau={tau}, m={m}. len={len(x)}")
    X = np.zeros((n, m))
    for i in range(m):
        X[:, i] = x[(m-1-i)*tau : (m-1-i)*tau + n]
    datas = serie.index[(m-1)*tau : (m-1)*tau + n]
    return X, datas

def engenhar_features_basicas(serie: pd.Series) -> pd.DataFrame:
    s = serie.astype(float).copy()
    df = pd.DataFrame({"x": s})
    df["dx"]  = df["x"].diff(1)
    df["d2x"] = df["dx"].diff(1)

    # estatísticas móveis e slope local
    t = np.arange(len(df), dtype=float)
    def slope_win(y, w):
        out = np.full_like(y, np.nan, dtype=float)
        for i in range(len(y)):
            a = max(0, i - w + 1); b = i + 1
            yy = y[a:b]; tt = t[a:b]
            if len(yy) < 2: continue
            tt_ = tt - tt.mean()
            num = (tt_ * (yy - yy.mean())).sum()
            den = (tt_**2).sum() + 1e-12
            out[i] = num / den
        return out

    for w in [3, 6]:
        df[f"ma_{w}"]  = df["x"].rolling(w, min_periods=1).mean()
        df[f"med_{w}"] = df["x"].rolling(w, min_periods=1).median()
        q75 = df["x"].rolling(w, min_periods=1).quantile(0.75)
        q25 = df["x"].rolling(w, min_periods=1).quantile(0.25)
        df[f"iqr_{w}"] = q75 - q25
        df[f"slope_{w}"] = slope_win(df["x"].values, w)

    return df.dropna()

# =========================
# ===== RQA deslizante ====
# =========================
def _embed_array(x: np.ndarray, m: int, tau: int) -> np.ndarray:
    n = len(x) - (m-1)*tau
    if n <= 0: return np.empty((0, m))
    Y = np.zeros((n, m), dtype=float)
    for i in range(m):
        Y[:, i] = x[(m-1-i)*tau:(m-1-i)*tau+n]
    return Y

def _recurrence_matrix(Y: np.ndarray, eps: float) -> np.ndarray:
    if Y.size == 0: return np.zeros((0, 0), dtype=bool)
    d2 = np.sum((Y[:, None, :] - Y[None, :, :])**2, axis=2)
    D = np.sqrt(d2)
    R = D <= eps
    return R

def _line_lengths(bool_mat: np.ndarray, axis: str, min_len: int) -> List[int]:
    if bool_mat.size == 0: return []
    lens = []
    n = bool_mat.shape[0]
    if axis == "diag":
        for k in range(1, n):
            diag = np.diag(bool_mat, k=k)
            cnt = 0
            for v in diag:
                if v: cnt += 1
                elif cnt > 0:
                    if cnt >= min_len: lens.append(cnt)
                    cnt = 0
            if cnt >= min_len: lens.append(cnt)
    elif axis == "vert":
        for j in range(n):
            col = bool_mat[:, j]
            cnt = 0
            for v in col:
                if v: cnt += 1
                elif cnt > 0:
                    if cnt >= min_len: lens.append(cnt)
                    cnt = 0
            if cnt >= min_len: lens.append(cnt)
    return lens

def rqa_indices_local(x_win: np.ndarray, m: int, tau: int, eps_q: float, lmin: int, vmin: int) -> dict:
    Y = _embed_array(x_win, m, tau)
    if Y.size == 0:
        return {"RR": np.nan, "DET": np.nan, "LAM": np.nan, "TT": np.nan, "ENTR": np.nan}
    d2 = np.sum((Y[:, None, :] - Y[None, :, :])**2, axis=2)
    D = np.sqrt(d2)
    mask = ~np.eye(D.shape[0], dtype=bool)
    dist_vals = D[mask]
    eps = np.quantile(dist_vals, eps_q) if dist_vals.size > 0 else np.nan
    if not np.isfinite(eps) or eps <= 0:
        return {"RR": np.nan, "DET": np.nan, "LAM": np.nan, "TT": np.nan, "ENTR": np.nan}
    R = _recurrence_matrix(Y, eps)

    N = R.size
    RR = R.sum() / N

    diag_lens = _line_lengths(R, axis="diag", min_len=lmin)
    vert_lens = _line_lengths(R, axis="vert", min_len=vmin)
    det_num = sum([l for l in diag_lens]); det_den = max(R.sum(), 1)
    DET = det_num / det_den if det_den > 0 else np.nan
    lam_num = sum([l for l in vert_lens]); lam_den = max(R.sum(), 1)
    LAM = lam_num / lam_den if lam_den > 0 else np.nan
    TT = float(np.mean(vert_lens)) if len(vert_lens) > 0 else 0.0

    if len(diag_lens) > 0:
        vals, counts = np.unique(diag_lens, return_counts=True)
        p = counts / counts.sum()
        ENTR = float(-(p * np.log(p + 1e-12)).sum())
    else:
        ENTR = 0.0

    return {"RR": RR, "DET": DET, "LAM": LAM, "TT": TT, "ENTR": ENTR}

def rqa_rolling_features(serie: pd.Series, cfg: Config) -> pd.DataFrame:
    if not cfg.rqa_habilitar:
        return pd.DataFrame(index=serie.index, data={"RR": np.nan, "DET": np.nan, "LAM": np.nan, "TT": np.nan, "ENTR": np.nan})
    x = serie.values.astype(float)
    idx = serie.index
    out = {"RR": [], "DET": [], "LAM": [], "TT": [], "ENTR": [], "data": []}
    W, step = cfg.rqa_window, cfg.rqa_step
    for end in range(W, len(x)+1, step):
        win = x[end-W:end]
        dc = rqa_indices_local(win, m=cfg.rqa_embed_m, tau=cfg.rqa_tau,
                               eps_q=cfg.rqa_epsilon_quantile, lmin=cfg.rqa_lmin, vmin=cfg.rqa_vmin)
        out["RR"].append(dc["RR"]); out["DET"].append(dc["DET"])
        out["LAM"].append(dc["LAM"]); out["TT"].append(dc["TT"]); out["ENTR"].append(dc["ENTR"])
        out["data"].append(idx[end-1])
    df = pd.DataFrame(out).set_index("data")
    df_all = pd.DataFrame(index=serie.index, data={})
    for c in ["RR","DET","LAM","TT","ENTR"]:
        df_all[c] = df[c].reindex(df_all.index).ffill()
    return df_all

# =========================
# ===== Turning points ====
# =========================
def marcar_turning_points(x: pd.Series, window: int = 1) -> pd.Series:
    dx = x.diff(1)
    sign = np.sign(dx)
    tp_raw = (sign.shift(1) != sign) & sign.notna() & sign.shift(1).notna()
    tp = tp_raw.copy().astype(int)
    if window > 0:
        for k in range(1, window+1):
            tp |= tp_raw.shift(k, fill_value=False).astype(int)
            tp |= tp_raw.shift(-k, fill_value=False).astype(int)
    return tp.astype(int)

def rmse_robusto(y_true, y_pred) -> float:
    try: return mean_squared_error(y_true, y_pred, squared=False)
    except TypeError:
        diff = y_true - y_pred
        return float(np.sqrt(np.mean(diff*diff)))

def turning_point_labels(y: np.ndarray) -> np.ndarray:
    dy = np.diff(y, prepend=y[0])
    return (np.sign(dy)[1:] != np.sign(dy)[:-1]).astype(int)

# =========================
# ====== PLOTS/MÉTRICAS ===
# =========================
def _rmse_np(y_true, y_pred):
    diff = y_true - y_pred
    return float(np.sqrt(np.mean(diff*diff)))

def per_horizon_metrics(Y_true: np.ndarray, Y_pred: np.ndarray, y_base: np.ndarray) -> pd.DataFrame:
    N, H = Y_true.shape
    rows = []
    for k in range(H):
        yt = Y_true[:, k]; yp = Y_pred[:, k]
        res = yp - yt
        mae = float(np.mean(np.abs(res)))
        rmse = _rmse_np(yt, yp)
        bias = float(np.mean(res))
        if np.std(yt) > 0 and np.std(yp) > 0:
            corr = float(np.corrcoef(yt, yp)[0, 1])
        else:
            corr = np.nan
        s_true = np.sign(yt - y_base)
        s_pred = np.sign(yp - y_base)
        mask = (s_true != 0)
        dir_acc = float((s_true[mask] == s_pred[mask]).mean()) if mask.any() else np.nan
        rows.append({"h": k+1, "N": int(N), "MAE": mae, "RMSE": rmse, "Bias": bias, "Corr": corr, "DirAcc": dir_acc})
    return pd.DataFrame(rows)

def plot_error_bars(metrics_df: pd.DataFrame, outpath: str):
    H = metrics_df["h"].values
    plt.figure(figsize=(10,4.5))
    w = 0.35
    plt.bar(H - w/2, metrics_df["MAE"].values, width=w, label="MAE")
    plt.bar(H + w/2, metrics_df["RMSE"].values, width=w, label="RMSE")
    for i,h in enumerate(H):
        plt.text(h - w/2, metrics_df["MAE"].values[i], f"{metrics_df['MAE'].values[i]:.2f}", ha="center", va="bottom", fontsize=8)
        plt.text(h + w/2, metrics_df["RMSE"].values[i], f"{metrics_df['RMSE'].values[i]:.2f}", ha="center", va="bottom", fontsize=8)
    plt.xticks(H, [f"t+{k}" for k in H])
    plt.ylabel("Erro"); plt.title("Erros por horizonte")
    plt.grid(axis="y", alpha=0.25, linestyle="--")
    plt.legend(frameon=False); plt.tight_layout()
    plt.savefig(outpath, dpi=150); plt.close()

def plot_bias_bars(metrics_df: pd.DataFrame, outpath: str):
    H = metrics_df["h"].values
    plt.figure(figsize=(10,3.8))
    plt.bar(H, metrics_df["Bias"].values)
    for i,h in enumerate(H):
        plt.text(h, metrics_df["Bias"].values[i], f"{metrics_df['Bias'].values[i]:.2f}", ha="center", va="bottom", fontsize=8)
    plt.xticks(H, [f"t+{k}" for k in H])
    plt.ylabel("Viés (pred - true)")
    plt.title("Viés por horizonte")
    plt.grid(axis="y", alpha=0.25, linestyle="--")
    plt.tight_layout(); plt.savefig(outpath, dpi=150); plt.close()

def plot_residuos_violin(Y_true: np.ndarray, Y_pred: np.ndarray, outpath: str):
    H = Y_true.shape[1]
    dados = [ (Y_pred[:,k] - Y_true[:,k]) for k in range(H) ]
    plt.figure(figsize=(10,4.5))
    plt.violinplot(dados, showmeans=True, showextrema=False)
    plt.xticks(np.arange(1,H+1), [f"t+{k}" for k in range(1,H+1)])
    plt.axhline(0, linestyle="--", alpha=0.5)
    plt.ylabel("Resíduo (pred - true)")
    plt.title("Distribuição dos resíduos por horizonte")
    plt.tight_layout(); plt.savefig(outpath, dpi=150); plt.close()

def plot_scatter_true_pred(Y_true: np.ndarray, Y_pred: np.ndarray, outdir: str):
    H = Y_true.shape[1]
    for k in range(H):
        yt = Y_true[:,k]; yp = Y_pred[:,k]
        plt.figure(figsize=(4.8,4.6))
        plt.scatter(yt, yp, s=16, alpha=0.7)
        mn = float(np.nanmin([yt.min(), yp.min()])); mx = float(np.nanmax([yt.max(), yp.max()]))
        pad = 0.05*(mx-mn if mx>mn else 1.0)
        plt.plot([mn-pad,mx+pad],[mn-pad,mx+pad], linestyle="--")
        plt.xlabel("Verdadeiro"); plt.ylabel("Previsto")
        plt.title(f"Scatter t+{k+1}")
        plt.tight_layout(); plt.savefig(os.path.join(outdir, f"scatter_t+{k+1}.png"), dpi=150); plt.close()

def plot_dir_suite(y_true_bin: np.ndarray, p_pred: np.ndarray, outdir: str):
    y = y_true_bin.reshape(-1).astype(int)
    p = p_pred.reshape(-1).astype(float)

    # Confusion Matrix (th=0.5)
    yhat = (p >= 0.5).astype(int)
    cm = confusion_matrix(y, yhat, labels=[0,1])
    plt.figure(figsize=(4.8,4.2))
    plt.imshow(cm, cmap="Blues")
    for (i,j), v in np.ndenumerate(cm):
        plt.text(j, i, str(v), ha="center", va="center")
    plt.xticks([0,1], ["<=0", ">0"]); plt.xlabel("Previsto")
    plt.yticks([0,1], ["<=0", ">0"]); plt.ylabel("Verdadeiro")
    plt.title("Matriz de confusão (t+1)")
    plt.tight_layout(); plt.savefig(os.path.join(outdir, "dir_confusion_matrix.png"), dpi=150); plt.close()

    # ROC
    try:
        fpr, tpr, _ = roc_curve(y, p)
        auc = roc_auc_score(y, p)
        plt.figure(figsize=(4.8,4.2))
        plt.plot(fpr, tpr, label=f"AUC={auc:.3f}")
        plt.plot([0,1],[0,1], linestyle="--")
        plt.xlabel("FPR"); plt.ylabel("TPR"); plt.title("ROC direção (t+1)")
        plt.legend(frameon=False); plt.tight_layout()
        plt.savefig(os.path.join(outdir, "dir_roc.png"), dpi=150); plt.close()
    except Exception:
        pass

    # Calibração
    if calibration_curve is not None:
        try:
            n_bins = max(5, min(10, len(y)//5))
            prob_true, prob_pred = calibration_curve(y, p, n_bins=n_bins, strategy="quantile")
            plt.figure(figsize=(4.8,4.2))
            plt.plot(prob_pred, prob_true, marker="o")
            plt.plot([0,1],[0,1], linestyle="--")
            plt.xlabel("p previsto"); plt.ylabel("freq. observada")
            plt.title("Calibração (t+1)")
            plt.tight_layout(); plt.savefig(os.path.join(outdir, "dir_calibration.png"), dpi=150); plt.close()
        except Exception:
            pass

def compute_and_plot_error_suite(
    Y_true: np.ndarray,
    Y_pred: np.ndarray,
    datas_teste: pd.DatetimeIndex,
    y_base: np.ndarray,
    dir_prob: np.ndarray = None,
    dir_true: np.ndarray = None,
    outdir: str = "saiada_bayesiana"
):
    os.makedirs(outdir, exist_ok=True)

    dfm = per_horizon_metrics(Y_true, Y_pred, y_base)
    dfm.to_csv(os.path.join(outdir, "metrics_por_horizonte.csv"), index=False)

    plot_error_bars(dfm, os.path.join(outdir, "erro_barras.png"))
    plot_bias_bars(dfm, os.path.join(outdir, "erro_bias.png"))
    plot_residuos_violin(Y_true, Y_pred, os.path.join(outdir, "residuos_violin.png"))
    plot_scatter_true_pred(Y_true, Y_pred, outdir)

    if (dir_prob is not None) and (dir_true is not None) and (len(dir_prob) == len(dir_true)):
        plot_dir_suite(dir_true, dir_prob, outdir)

# =========================
# ====== FAN CHART ========
# =========================
def plot_previsao_com_incerteza(
    serie_hist: pd.Series,
    y_pred_h: np.ndarray,                 # (H,)
    y_std_h: np.ndarray = None,           # (H,) — incerteza bayesiana
    residuais_por_h: np.ndarray = None,   # opcional: (N,H) ou (H,)
    titulo: str = "Niño 3.4 — Previsão com Incerteza (Bayesiano)",
    ylabel: str = "Anomalia (°C)",
    outfile: str = None,
    hist_ultimos: int = 20
):
    assert y_pred_h.ndim == 1, "y_pred_h deve ser vetor (H,)"
    H = len(y_pred_h)

    hist = serie_hist.tail(hist_ultimos)

    freq = (getattr(serie_hist.index, "freqstr", None)
            or pd.infer_freq(serie_hist.index)
            or "MS")
    last_ts = serie_hist.index[-1]
    future_idx = pd.date_range(start=last_ts, periods=H+1, freq=freq)[1:]

    # Banda por incerteza bayesiana se disponível; fallback para resíduos/IQR
    if y_std_h is not None:
        z = 1.64
        y_lower_h = y_pred_h - z * y_std_h
        y_upper_h = y_pred_h + z * y_std_h
    else:
        if residuais_por_h is not None:
            resid = np.asarray(residuais_por_h)
            if resid.ndim == 2 and resid.shape[1] == H:
                sigmas = resid.std(axis=0)
            elif resid.ndim == 1 and resid.shape[0] == H:
                sigmas = resid
            else:
                raise ValueError("residuais_por_h deve ter shape (N,H) ou (H,).")
            z = 1.64
            y_lower_h = y_pred_h - z * sigmas
            y_upper_h = y_pred_h + z * sigmas
        else:
            tail = serie_hist.tail(min(60, len(serie_hist)))
            iqr = (np.nanpercentile(tail, 75) - np.nanpercentile(tail, 25))
            half_band = 0.15 * (iqr if np.isfinite(iqr) and iqr > 0 else np.nanstd(tail))
            half_band = float(half_band if np.isfinite(half_band) and half_band > 0 else 0.1)
            y_lower_h = y_pred_h - half_band
            y_upper_h = y_pred_h + half_band

    plt.figure(figsize=(12, 5.5))
    plt.plot(hist.index, hist.values, lw=2, label="Histórico")
    plt.fill_between(future_idx, y_lower_h, y_upper_h, alpha=0.25, label="Incerteza (≈90%)")
    plt.plot(future_idx, y_pred_h, lw=2.2, marker="o", ms=4.5, label="Previsão")
    plt.title(titulo); plt.ylabel(ylabel)
    plt.grid(True, alpha=0.25, linestyle="--")
    plt.axvline(hist.index[-1], linestyle=":", alpha=0.6)
    plt.legend(frameon=False); plt.tight_layout()
    if outfile:
        plt.savefig(outfile, dpi=150); plt.close()
    else:
        plt.show()

# =========================
# ===== BACKTESTS H=6 =====
# =========================
def backtests_h6_plots(
    serie: pd.Series,
    datas_inicio: pd.DatetimeIndex,
    Y_true: np.ndarray,        # (N,H)
    Y_pred: np.ndarray,        # (N,H)
    outdir: str,
    top_n: int = 5,
    hist_ultimos: int = 20,
    horizonte: int = 6
):
    os.makedirs(outdir, exist_ok=True)
    if Y_true.shape[0] == 0: 
        print("[AVISO] Sem amostras para backtest."); 
        return

    h_idx = horizonte - 1
    erros = np.abs(Y_true[:, h_idx] - Y_pred[:, h_idx])
    order = np.argsort(erros)

    melhores_idx = order[:min(top_n, len(order))]
    piores_idx   = order[::-1][:min(top_n, len(order))]

    registros = []

    def _plot_case(ix: int, tag: str, rank: int):
        t0 = datas_inicio[ix]
        hist = serie[serie.index <= t0].tail(hist_ultimos)
        freq = (getattr(serie.index, "freqstr", None) or pd.infer_freq(serie.index) or "MS")
        future_idx = pd.date_range(start=t0, periods=horizonte+1, freq=freq)[1:]
        yt = Y_true[ix, :]
        yp = Y_pred[ix, :]
        err6 = float(yt[h_idx] - yp[h_idx])

        plt.figure(figsize=(11, 4.6))
        plt.plot(hist.index, hist.values, lw=2, label="Histórico")
        plt.plot(future_idx, yt, lw=2, label="Verdadeiro (1..6)")
        plt.plot(future_idx, yp, lw=2, marker="o", ms=4, label="Previsto (1..6)")
        plt.axvline(t0, linestyle=":", alpha=0.6)
        plt.title(f"{tag} #{rank} — t0={t0.date()} | erro |t+6| = {abs(err6):.3f}  (true={yt[h_idx]:.2f}, pred={yp[h_idx]:.2f})")
        plt.ylabel("Anomalia (°C)")
        plt.grid(True, alpha=0.25, linestyle="--"); plt.legend(frameon=False); plt.tight_layout()
        fname = os.path.join(outdir, f"{tag.lower()}_{rank:02d}_t0_{t0.date()}.png")
        plt.savefig(fname, dpi=150); plt.close()
        registros.append({"tipo": tag, "rank": rank, "t0": t0, "erro_abs_t+6": abs(err6),
                          "true_t+6": yt[h_idx], "pred_t+6": yp[h_idx], "arquivo": fname})

    for r, ix in enumerate(melhores_idx, start=1):
        _plot_case(ix, "MELHOR", r)
    for r, ix in enumerate(piores_idx, start=1):
        _plot_case(ix, "PIOR", r)

    pd.DataFrame(registros).to_csv(os.path.join(outdir, "backtest_h6_casos.csv"), index=False)

# =========================
# ======= PIPELINE ========
# =========================
def preparar_para_modelo(X: np.ndarray) -> np.ndarray:
    # Regressão bayesiana é tabular; não precisa reshape 3D
    return X

def criar_supervisionado(X_embed: np.ndarray, y: np.ndarray, horizonte: int):
    n = X_embed.shape[0]
    max_i = n - horizonte
    if max_i <= 0:
        raise ValueError("Embedding curto para o horizonte solicitado.")
    X = X_embed[:max_i]
    Y = np.array([y[i + 1 : i + 1 + horizonte] for i in range(max_i)])
    return X, Y

def dividir_treino_validacao_teste(datas, anos_validacao: int, anos_teste: int):
    datas = pd.DatetimeIndex(datas)
    fim = datas.max()
    inicio_teste = fim - pd.DateOffset(years=anos_teste) + pd.offsets.MonthBegin(0)
    inicio_valid = inicio_teste - pd.DateOffset(years=anos_validacao)
    mask_treino = np.asarray(datas < inicio_valid)
    mask_valid  = np.asarray((datas >= inicio_valid) & (datas < inicio_teste))
    mask_teste  = np.asarray(datas >= inicio_teste)
    if mask_treino.sum() == 0 or mask_valid.sum() == 0 or mask_teste.sum() == 0:
        print("[AVISO] Partição: treino/val/test =", mask_treino.sum(), mask_valid.sum(), mask_teste.sum())
    return mask_treino, mask_valid, mask_teste

def fit_bayes_multioutput_separado(X_trn: np.ndarray, Y_trn: np.ndarray) -> List[BayesianRidge]:
    """
    Treina H modelos BayesianRidge, um por horizonte (t+1, t+2, ...).
    Isso nos dá std por horizonte via return_std=True.
    """
    H = Y_trn.shape[1]
    modelos = []
    for k in range(H):
        br = BayesianRidge()
        br.fit(X_trn, Y_trn[:, k])
        modelos.append(br)
    return modelos

def predict_bayes(modelos: List[BayesianRidge], X: np.ndarray) -> Tuple[np.ndarray, np.ndarray]:
    """
    Retorna (Y_mean, Y_std) com shape (N,H) cada.
    """
    H = len(modelos)
    N = X.shape[0]
    Y_mean = np.zeros((N, H), dtype=float)
    Y_std  = np.zeros((N, H), dtype=float)
    for k, br in enumerate(modelos):
        mu, std = br.predict(X, return_std=True)
        Y_mean[:, k] = mu
        Y_std[:, k]  = std
    return Y_mean, Y_std

def otimiza_threshold_dir_val(p_dir_val: np.ndarray, y_dir_val_true: np.ndarray) -> float:
    """
    Busca simples do melhor threshold em validação para maximizar F1 de viradas
    (definidas pela mudança de direção prevista entre amostras consecutivas).
    """
    if len(p_dir_val) < 2:
        return 0.5
    best_th = 0.5; best_f1 = -1.0
    ths = np.linspace(0.1, 0.9, 17)
    # rótulos de virada verdadeiros na validação
    tp_true = (y_dir_val_true[1:] != y_dir_val_true[:-1]).astype(int)
    for th in ths:
        dir_pred = (p_dir_val >= th).astype(int)
        tp_pred = (dir_pred[1:] != dir_pred[:-1]).astype(int)
        min_len = min(len(tp_true), len(tp_pred))
        if min_len == 0:
            continue
        f = precision_recall_fscore_support(tp_true[-min_len:], tp_pred[-min_len:], average="binary", zero_division=0)[2]
        if f > best_f1:
            best_f1 = f; best_th = float(th)
    return best_th

def pipeline(cfg: Config) -> Dict[str, Any]:
    os.makedirs(cfg.pasta_saidas, exist_ok=True)

    # 1) Série
    serie = ler_serie_csv(cfg.caminho_csv, cfg.coluna_data, cfg.coluna_valor)

    # 2) τ e embedding base (m fixo)
    tau, im = otimizar_tau_MI(serie, cfg)
    m = cfg.embedding_m_fixo
    X_embed, datas_embed = construir_embedding(serie, tau=tau, m=m)

    # 3) Features endógenas
    df_feat = engenhar_features_basicas(serie)

    # 4) RQA deslizante (opcional)
    df_rqa = rqa_rolling_features(serie, cfg) if cfg.rqa_habilitar else pd.DataFrame(index=serie.index)

    # 5) Alinhamento de features ao embedding
    feats = df_feat.join(df_rqa, how="left") if not df_rqa.empty else df_feat.copy()
    feats = feats.reindex(datas_embed).dropna()
    n = min(X_embed.shape[0], feats.shape[0])
    X_embed = X_embed[-n:]; feats = feats.iloc[-n:]; datas_embed = datas_embed[-n:]
    y_alinhado = serie.loc[datas_embed].values.astype(float)

    # 6) X final = [embedding | features]
    X_full = np.hstack([X_embed, feats.values])

    # 7) rótulos (multi-step direto)
    X_all, Y_all = criar_supervisionado(X_full, y_alinhado, horizonte=cfg.horizonte)
    datas_alvo = datas_embed[:len(X_all)]

    # direção (t+1) verdadeira: 1 se (y_{t+1} - y_t) > 0
    y_next1 = np.array([y_alinhado[i+1] for i in range(len(y_alinhado)-cfg.horizonte)])
    y_curr  = y_alinhado[:len(y_next1)]
    y_dir_all = (y_next1 - y_curr > 0).astype(int)
    y_dir_all = y_dir_all[:len(X_all)].reshape(-1)

    # 8) splits
    mask_trn, mask_val, mask_tst = dividir_treino_validacao_teste(datas_alvo, cfg.anos_validacao, cfg.anos_teste)
    X_trn, Y_trn = X_all[mask_trn], Y_all[mask_trn]
    X_val, Y_val = X_all[mask_val], Y_all[mask_val]
    X_tst, Y_tst = X_all[mask_tst], Y_all[mask_tst]
    datas_val = datas_alvo[mask_val]; datas_tst = datas_alvo[mask_tst]
    y_dir_val_true = y_dir_all[mask_val]
    y_dir_tst_true = y_dir_all[mask_tst]

    # 9) escalonamento
    escalador = StandardScaler()
    X_trn_scaled = escalador.fit_transform(X_trn)
    X_val_scaled = escalador.transform(X_val)
    X_tst_scaled = escalador.transform(X_tst)
    with open(os.path.join(cfg.pasta_saidas, "escalador.pkl"), "wb") as f:
        pickle.dump(escalador, f)

    # 10) treino bayesiano (H modelos)
    modelos = fit_bayes_multioutput_separado(X_trn_scaled, Y_trn)

    # 11) predições (média e desvio)
    Y_pred_val, Y_std_val = predict_bayes(modelos, X_val_scaled)
    Y_pred_tst, Y_std_tst = predict_bayes(modelos, X_tst_scaled)

    # 12) métricas agregadas no teste
    mae = mean_absolute_error(Y_tst.reshape(-1), Y_pred_tst.reshape(-1))
    rmse = rmse_robusto(Y_tst.reshape(-1), Y_pred_tst.reshape(-1))
    print(f"[TEST] Bayesiano | τ={tau}, m={m} | MAE={mae:.3f}, RMSE={rmse:.3f}")

    # 13) probabilidade de direção (t+1) usando Gauss μ,σ
    # p_dir = P(y_{t+1} > y_t | μ,σ) = 1 - Φ((y_t - μ)/σ)
    mu_val = Y_pred_val[:, 0]; sd_val = np.maximum(Y_std_val[:, 0], 1e-8)
    mu_tst = Y_pred_tst[:, 0]; sd_tst = np.maximum(Y_std_tst[:, 0], 1e-8)

    # y_t (base) para cada amostra (é o valor no tempo da janela)
    y_base_val = serie.reindex(datas_val).values
    y_base_tst = serie.reindex(datas_tst).values

    p_dir_val = 1.0 - norm.cdf((y_base_val - mu_val) / sd_val)
    p_dir_tst = 1.0 - norm.cdf((y_base_tst - mu_tst) / sd_tst)

    # threshold ótimo em validação para F1 de virada
    best_th = otimiza_threshold_dir_val(p_dir_val, y_dir_val_true)
    dir_acc_tst = float(((p_dir_tst >= 0.5).astype(int) == y_dir_tst_true).mean())
    print(f"[TEST] Directional Accuracy (t+1) (th=0.5): {dir_acc_tst:.3f}")
    print(f"[INFO] Melhor threshold (val) p/ viradas: {best_th:.2f}")

    # Turning-Point F1 em teste (usando best_th)
    dir_pred_tst = (p_dir_tst >= best_th).astype(int)
    tp_true = (y_dir_tst_true[1:] != y_dir_tst_true[:-1]).astype(int) if len(y_dir_tst_true) >= 2 else np.array([], dtype=int)
    tp_pred = (dir_pred_tst[1:] != dir_pred_tst[:-1]).astype(int) if len(dir_pred_tst) >= 2 else np.array([], dtype=int)
    min_len = min(len(tp_true), len(tp_pred))
    if min_len > 0:
        p_, r_, f_ = precision_recall_fscore_support(tp_true[-min_len:], tp_pred[-min_len:], average="binary", zero_division=0)[:3]
    else:
        p_ = r_ = f_ = 0.0
    print(f"[TEST] Turning-Point F1={f_:.3f} (P={p_:.3f}, R={r_:.3f})")

    # 14) diagnósticos IM
    xs = np.arange(1, len(im)+1)
    wl = CFG.im_savgol_window if CFG.im_savgol_window % 2 else CFG.im_savgol_window+1
    wl = min(wl, len(im)-(1-len(im)%2)) if len(im) >= 5 else max(3, len(im)//2*2+1)
    im_suav = savgol_filter(im, window_length=max(3, wl), polyorder=min(CFG.im_savgol_poly, 3)) if len(im) >= 5 else im

    plt.figure()
    plt.plot(xs, im, label="IM bruta")
    plt.plot(xs, im_suav, "--", label="IM suavizada")
    plt.axvline(tau, linestyle=":", label=f"τ={tau}")
    plt.xlabel("τ (meses)"); plt.ylabel("Informação Mútua")
    plt.title("Informação Mútua por atraso")
    plt.legend(); plt.tight_layout()
    plt.savefig(os.path.join(cfg.pasta_saidas, "diagnostico_IM.png"), dpi=150); plt.close()

    # 15) CSV previsões (val/teste)
    colunas = [f"t+{i}" for i in range(1, cfg.horizonte + 1)]
    # Val
    pd.DataFrame(Y_pred_val, index=datas_val, columns=colunas)\
      .to_csv(os.path.join(cfg.pasta_saidas, "val_pred_mean.csv"), index_label="data")
    pd.DataFrame(Y_std_val, index=datas_val, columns=colunas)\
      .to_csv(os.path.join(cfg.pasta_saidas, "val_pred_std.csv"), index_label="data")
    pd.DataFrame(Y_val, index=datas_val, columns=[f"y{i}" for i in range(1, cfg.horizonte + 1)])\
      .to_csv(os.path.join(cfg.pasta_saidas, "val_true.csv"), index_label="data")
    # Test
    df_pred_tst = pd.DataFrame(Y_pred_tst, index=datas_tst, columns=colunas)
    df_std_tst  = pd.DataFrame(Y_std_tst,  index=datas_tst, columns=colunas)
    df_true_tst = pd.DataFrame(Y_tst,      index=datas_tst, columns=[f"y{i}" for i in range(1, cfg.horizonte + 1)])
    df_pred_tst.to_csv(os.path.join(cfg.pasta_saidas, "tst_pred_mean.csv"), index_label="data")
    df_std_tst.to_csv(os.path.join(cfg.pasta_saidas, "tst_pred_std.csv"), index_label="data")
    df_true_tst.to_csv(os.path.join(cfg.pasta_saidas, "tst_true.csv"), index_label="data")

    # 16) plots comparativos simples (teste)
    for passo in [1, 3, 6]:
        if passo > cfg.horizonte: continue
        plt.figure()
        plt.plot(df_true_tst[f"y{passo}"], label="Verdadeiro")
        plt.plot(df_pred_tst[f"t+{passo}"], label="Previsto (μ)")
        plt.xlabel("Tempo (mês da janela)")
        plt.ylabel("Niño3.4 anomalia")
        plt.title(f"Teste: previsão t+{passo} (Bayesiano)")
        plt.legend(); plt.tight_layout()
        plt.savefig(os.path.join(cfg.pasta_saidas, f"comparacao_t+{passo}.png"), dpi=150)
        plt.close()

    resultados: Dict[str, Any] = {
        "serie": serie, "tau": tau, "im": im, "m": m,
        "X_full": X_full, "escalador": escalador,
        "datas_val": datas_val, "datas_tst": datas_tst,
        "Y_val": Y_val, "Y_pred_val": Y_pred_val, "Y_std_val": Y_std_val,
        "Y_tst": Y_tst, "Y_pred_tst": Y_pred_tst, "Y_std_tst": Y_std_tst,
        "p_dir_val": p_dir_val, "y_dir_val_true": y_dir_val_true,
        "p_dir_tst": p_dir_tst, "y_dir_tst_true": y_dir_tst_true,
        "best_th": best_th
    }
    return resultados

# =========================
# ========= MAIN ==========
# =========================
if __name__ == "__main__":
    res = pipeline(CFG)

    # -------- Fan chart com incerteza bayesiana (one-shot) --------
    serie    = res["serie"]
    X_full   = res["X_full"]
    escalador= res["escalador"]

    # último estado -> previsão H passos com μ e σ por horizonte
    X_ult = X_full[-1:].astype(float)
    X_ult_scaled = escalador.transform(X_ult)

    # Recarrega modelos treinados implicitamente? Não salvamos modelos.
    # Refit rápido nos mesmos dados (como no pipeline): replicamos para one-shot
    # Para simplicidade, refazemos tudo usando splits já feitos:
    # (Se quiser persistir os modelos para reuso, dá para salvar via pickle.)
    # Reconstroi modelos a partir de treino (aproximação para rodar em "Run")
    # Nota: como não guardamos X_trn/Y_trn aqui fora, usamos todo X_full para um "fit all".
    # Se preferir o fit estrito (apenas treino), mova os objetos do pipeline para cá.
    # --- Implementação alternativa: usar estatística do conjunto VALID+TEST como estimativa de σ
    #     Para manter o fan chart, usamos σ do conjunto de teste médio:
    try:
        from sklearn.linear_model import BayesianRidge
        # Fit em todo histórico disponível (proxy)
        H = CFG.horizonte
        # Recria y_alvo para X_full inteiro (menos H):
        n = X_full.shape[0] - H
        if n > 0:
            X_hist = X_full[:n]
            Y_hist = np.array([serie.values[(len(serie)-len(X_full))+i+1 : (len(serie)-len(X_full))+i+1+H] for i in range(n)])
            X_hist_scaled = escalador.fit_transform(X_hist.copy())
            modelos_all = [BayesianRidge().fit(X_hist_scaled, Y_hist[:,k]) for k in range(H)]
            mu_ult = np.zeros(H); sd_ult = np.zeros(H)
            for k, br in enumerate(modelos_all):
                mu, sd = br.predict(escalador.transform(X_ult), return_std=True)
                mu_ult[k] = mu[0]; sd_ult[k] = sd[0]
        else:
            # Fallback se histórico muito curto
            mu_ult = np.full(CFG.horizonte, np.nan)
            sd_ult = np.full(CFG.horizonte, np.nan)
    except Exception:
        mu_ult = np.full(CFG.horizonte, np.nan)
        sd_ult = np.full(CFG.horizonte, np.nan)

    plot_previsao_com_incerteza(
        serie_hist=serie,
        y_pred_h=mu_ult,
        y_std_h=sd_ult,
        titulo="Niño 3.4 — Próximos 6 passos (Bayesiano)",
        ylabel="Anomalia (°C)",
        outfile=os.path.join(CFG.pasta_saidas, "forecast_fan_bayesiano.png"),
        hist_ultimos=20
    )

    # -------- Suite de erro & direção (teste) --------
    datas_teste = res["datas_tst"]
    Y_tst, Y_pred_tst = res["Y_tst"], res["Y_pred_tst"]
    y_base = serie.reindex(datas_teste).values
    compute_and_plot_error_suite(
        Y_true=Y_tst,
        Y_pred=Y_pred_tst,
        datas_teste=datas_teste,
        y_base=y_base,
        dir_prob=res["p_dir_tst"],
        dir_true=res["y_dir_tst_true"],
        outdir=CFG.pasta_saidas
    )

    # -------- Backtests H=6 (val + teste) --------
    Y_true_all  = np.vstack([res["Y_val"], res["Y_tst"]]) if len(res["Y_val"]) and len(res["Y_tst"]) else (res["Y_tst"] if len(res["Y_tst"]) else res["Y_val"])
    Y_pred_all  = np.vstack([res["Y_pred_val"], res["Y_pred_tst"]]) if len(res["Y_pred_val"]) and len(res["Y_pred_tst"]) else (res["Y_pred_tst"] if len(res["Y_pred_tst"]) else res["Y_pred_val"])
    datas_all   = res["datas_val"].append(res["datas_tst"]) if len(res["datas_val"]) and len(res["datas_tst"]) else (res["datas_tst"] if len(res["datas_tst"]) else res["datas_val"])

    backtests_h6_plots(
        serie=serie,
        datas_inicio=datas_all,
        Y_true=Y_true_all,
        Y_pred=Y_pred_all,
        outdir=os.path.join(CFG.pasta_saidas, "backtests"),
        top_n=5,
        hist_ultimos=20,
        horizonte=CFG.horizonte
    )
