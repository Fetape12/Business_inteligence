# -*- coding: utf-8 -*-
"""
Comparação justa com a MESMA metodologia (GBDT) alterando apenas a ENTRADA:
- Pipeline RQA  : igual ao seu script (MI->tau, embedding m, features endógenas, RQA janela)
- Pipeline BRUTO: somente valores crus do CSV em janelas de lags (sem MI, sem embedding, sem RQA)

Ambos: previsão multi-step direta (t+1..t+H) + quantis (q10–q90), classif. direcional (t+1) com pesos,
otimização de threshold na validação, métricas por horizonte, fan chart e backtests top5/pior5 em t+6.

Saídas:
  saida_compara/
    ├─ rqa/
    ├─ bruto/
    └─ comparativo/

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

    # RQA/embedding (mesma metodologia do seu script)
    max_lag_tau: int = 24
    embedding_m_fixo: int = 3
    im_nbins: int = 32
    im_savgol_window: int = 7
    im_savgol_poly: int = 2
    im_min_prominence: float = 0.02

    # RQA janela móvel (mesma do seu script)
    rqa_habilitar: bool = True
    rqa_window: int = 36
    rqa_step: int = 1
    rqa_epsilon_quantile: float = 0.1
    rqa_lmin: int = 2
    rqa_vmin: int = 2
    rqa_embed_m: int = 3
    rqa_tau: int = 1

    # Horizonte / splits
    horizonte: int = 6
    anos_validacao: int = 5
    anos_teste: int = 5

    # Modelos (idênticos)
    reg_ponto: str = "GBDT"        # "GBDT" | "RF"
    quantis: Tuple[float, float] = (0.10, 0.90)

    # Hiperparâmetros (idênticos)
    rf_n_estimators: int = 500
    rf_max_depth: Optional[int] = None
    rf_min_samples_leaf: int = 2
    gbdt_n_estimators: int = 600
    gbdt_lr: float = 0.03
    gbdt_max_depth: int = 3
    gbdt_min_samples_leaf: int = 2

    # Classificador direção (t+1) (idêntico)
    clf_tipo: str = "GBDT"         # "GBDT" | "RF"
    tp_gamma: float = 4.0
    tp_window: int = 2

    # BRUTO: largura da janela de lags (único novo hiperparâmetro)
    bruto_W_lags: int = 12

    # I/O
    pasta_raiz: str = "saida_compara"   # raiz da comparação

CFG = Config()

# =========================
# ===== IMPORTS ===========
# =========================
import warnings
warnings.filterwarnings("ignore", category=UserWarning)

import numpy as np
import pandas as pd
import matplotlib.pyplot as plt

from sklearn.metrics import (
    mean_absolute_error, mean_squared_error, precision_recall_fscore_support,
    confusion_matrix, roc_curve, roc_auc_score
)
try:
    from sklearn.calibration import calibration_curve
except Exception:
    calibration_curve = None

from sklearn.ensemble import (
    RandomForestRegressor, RandomForestClassifier,
    GradientBoostingRegressor, GradientBoostingClassifier
)
from scipy.signal import savgol_filter, find_peaks

# =========================
# ===== UTIL / IO =========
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

def otimiza_threshold_dir_val(p_dir_val: np.ndarray, y_dir_val_true: np.ndarray) -> float:
    # garante arrays 1D e alinha comprimentos
    p = np.asarray(p_dir_val, dtype=float).reshape(-1)
    y = np.asarray(y_dir_val_true, dtype=float).reshape(-1)
    m = min(len(p), len(y))
    if m < 3:
        return 0.5
    p = p[:m]; y = y[:m]

    # remove NaN/Infs e converte rótulos para int
    mask = np.isfinite(p) & np.isfinite(y)
    p = p[mask]; y = y[mask].astype(int)
    if len(p) < 3:
        return 0.5

    # precisa ter variação de classe para valer a pena otimizar
    if len(np.unique(y)) < 2:
        return 0.5

    # série de "turning points" na validação
    tp_true = (y[1:] != y[:-1]).astype(int)
    if tp_true.size == 0 or tp_true.sum() == 0:
        return 0.5

    best_th, best_f1 = 0.5, -1.0
    for th in np.linspace(0.1, 0.9, 17):
        dir_pred = (p >= th).astype(int)
        tp_pred = (dir_pred[1:] != dir_pred[:-1]).astype(int)
        m2 = min(len(tp_true), len(tp_pred))
        if m2 == 0:
            continue
        f = precision_recall_fscore_support(
            tp_true[-m2:], tp_pred[-m2:], average="binary", zero_division=0
        )[2]
        if f > best_f1:
            best_f1, best_th = f, float(th)
    return best_th


# =========================
# === τ por Informação Mútua (idêntico)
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
# === Embedding & features (idênticos)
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

    meses = s.index.month
    df["sin_m"] = np.sin(2*np.pi*meses/12)
    df["cos_m"] = np.cos(2*np.pi*meses/12)

    return df.dropna()

# =========================
# ===== RQA deslizante (idêntico)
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
# ===== Turning points ==== (idêntico)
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
# ====== PLOTS/MÉTRICAS === (idêntico)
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
    plt.xticks(H, [f"t+{k}" for k in H])
    plt.ylabel("Erro"); plt.title("Erros por horizonte")
    plt.grid(axis="y", alpha=0.25, linestyle="--")
    plt.legend(frameon=False); plt.tight_layout()
    plt.savefig(outpath, dpi=150); plt.close()

def plot_residuos_violin(Y_true: np.ndarray, Y_pred: np.ndarray, outpath: str, titulo: str = None):
    H = Y_true.shape[1]
    dados = [ (Y_pred[:,k] - Y_true[:,k]) for k in range(H) ]
    plt.figure(figsize=(10,4.5))
    plt.violinplot(dados, showmeans=True, showextrema=False)
    plt.xticks(np.arange(1,H+1), [f"t+{k}" for k in range(1,H+1)])
    plt.axhline(0, linestyle="--", alpha=0.5)
    plt.ylabel("Resíduo (pred - true)")
    if titulo: plt.title(titulo)
    plt.tight_layout(); plt.savefig(outpath, dpi=150); plt.close()

def plot_scatter_true_pred(Y_true: np.ndarray, Y_pred: np.ndarray, outdir: str, prefix: str = ""):
    H = Y_true.shape[1]
    for k in range(H):
        yt = Y_true[:,k]; yp = Y_pred[:,k]
        plt.figure(figsize=(4.8,4.6))
        plt.scatter(yt, yp, s=16, alpha=0.7)
        mn = float(np.nanmin([yt.min(), yp.min()])); mx = float(np.nanmax([yt.max(), yp.max()])); pad = 0.05*(mx-mn if mx>mn else 1.0)
        plt.plot([mn-pad,mx+pad],[mn-pad,mx+pad], linestyle="--")
        plt.xlabel("Verdadeiro"); plt.ylabel("Previsto")
        plt.title(f"{prefix} Scatter t+{k+1}")
        plt.tight_layout(); plt.savefig(os.path.join(outdir, f"{prefix}scatter_t+{k+1}.png"), dpi=150); plt.close()

def plot_dir_suite(y_true_bin: np.ndarray, p_pred: np.ndarray, outdir: str, titulo_prefix: str = ""):
    y = y_true_bin.reshape(-1).astype(int); p = p_pred.reshape(-1).astype(float)
    yhat = (p >= 0.5).astype(int)
    cm = confusion_matrix(y, yhat, labels=[0,1])
    plt.figure(figsize=(4.8,4.2)); plt.imshow(cm, cmap="Blues")
    for (i,j), v in np.ndenumerate(cm): plt.text(j, i, str(v), ha="center", va="center")
    plt.xticks([0,1], ["<=0", ">0"]); plt.xlabel("Previsto")
    plt.yticks([0,1], ["<=0", ">0"]); plt.ylabel("Verdadeiro")
    plt.title(f"{titulo_prefix} Matriz de confusão (t+1)"); plt.tight_layout()
    plt.savefig(os.path.join(outdir, "dir_confusion_matrix.png"), dpi=150); plt.close()

    try:
        fpr, tpr, _ = roc_curve(y, p); auc = roc_auc_score(y, p)
        plt.figure(figsize=(4.8,4.2)); plt.plot(fpr, tpr, label=f"AUC={auc:.3f}"); plt.plot([0,1],[0,1], "--")
        plt.xlabel("FPR"); plt.ylabel("TPR"); plt.title(f"{titulo_prefix} ROC direção (t+1)")
        plt.legend(frameon=False); plt.tight_layout(); plt.savefig(os.path.join(outdir, "dir_roc.png"), dpi=150); plt.close()
    except Exception:
        pass

    if calibration_curve is not None:
        try:
            n_bins = max(5, min(10, len(y)//5))
            prob_true, prob_pred = calibration_curve(y, p, n_bins=n_bins, strategy="quantile")
            plt.figure(figsize=(4.8,4.2)); plt.plot(prob_pred, prob_true, marker="o"); plt.plot([0,1],[0,1], "--")
            plt.xlabel("p previsto"); plt.ylabel("freq. observada"); plt.title(f"{titulo_prefix} Calibração (t+1)")
            plt.tight_layout(); plt.savefig(os.path.join(outdir, "dir_calibration.png"), dpi=150); plt.close()
        except Exception:
            pass

def compute_and_plot_error_suite(Y_true: np.ndarray, Y_pred: np.ndarray, datas_teste: pd.DatetimeIndex, y_base: np.ndarray,
                                 dir_prob: np.ndarray = None, dir_true: np.ndarray = None, outdir: str = "saida"):
    os.makedirs(outdir, exist_ok=True)
    dfm = per_horizon_metrics(Y_true, Y_pred, y_base)
    dfm.to_csv(os.path.join(outdir, "metrics_por_horizonte.csv"), index=False)
    plot_error_bars(dfm, os.path.join(outdir, "erro_barras.png"))
    plot_residuos_violin(Y_true, Y_pred, os.path.join(outdir, "residuos_violin.png"))
    plot_scatter_true_pred(Y_true, Y_pred, outdir)
    if (dir_prob is not None) and (dir_true is not None) and (len(dir_prob) == len(dir_true)):
        plot_dir_suite(dir_true, dir_prob, outdir)

def plot_previsao_com_incerteza(serie_hist: pd.Series, y_pred_h: np.ndarray, y_lower_h: np.ndarray, y_upper_h: np.ndarray,
                                titulo: str, outfile: str, hist_ultimos: int = 20):
    H = len(y_pred_h)
    hist = serie_hist.tail(hist_ultimos)
    freq = (getattr(serie_hist.index, "freqstr", None) or pd.infer_freq(serie_hist.index) or "MS")
    last_ts = serie_hist.index[-1]
    future_idx = pd.date_range(start=last_ts, periods=H+1, freq=freq)[1:]

    plt.figure(figsize=(12, 5.5))
    plt.plot(hist.index, hist.values, lw=2, label="Histórico")
    plt.fill_between(future_idx, y_lower_h, y_upper_h, alpha=0.25, label="Incerteza (q10–q90)")
    plt.plot(future_idx, y_pred_h, lw=2.2, marker="o", ms=4.5, label="Previsão")
    plt.title(titulo); plt.ylabel("Anomalia (°C)")
    plt.grid(True, alpha=0.25, linestyle="--"); plt.axvline(hist.index[-1], linestyle=":", alpha=0.6)
    plt.legend(frameon=False); plt.tight_layout(); plt.savefig(outfile, dpi=150); plt.close()

def backtests_h6_plots(serie: pd.Series, datas_inicio: pd.DatetimeIndex, Y_true: np.ndarray, Y_pred: np.ndarray,
                       outdir: str, top_n: int = 5, hist_ultimos: int = 20, horizonte: int = 6, titulo_prefix: str = ""):
    os.makedirs(outdir, exist_ok=True)
    if Y_true.shape[0] == 0: return
    h_idx = horizonte - 1
    erros = np.abs(Y_true[:, h_idx] - Y_pred[:, h_idx])
    order = np.argsort(erros)
    melhores_idx = order[:min(top_n, len(order))]
    piores_idx   = order[::-1][:min(top_n, len(order))]

    def _plot_case(ix: int, tag: str, rank: int):
        t0 = datas_inicio[ix]
        hist = serie[serie.index <= t0].tail(hist_ultimos)
        freq = (getattr(serie.index, "freqstr", None) or pd.infer_freq(serie.index) or "MS")
        future_idx = pd.date_range(start=t0, periods=horizonte+1, freq=freq)[1:]
        yt = Y_true[ix, :]; yp = Y_pred[ix, :]; err6 = float(yt[h_idx] - yp[h_idx])
        plt.figure(figsize=(11, 4.6))
        plt.plot(hist.index, hist.values, lw=2, label="Histórico")
        plt.plot(future_idx, yt, lw=2, label="Verdadeiro (1..6)")
        plt.plot(future_idx, yp, lw=2, marker="o", ms=4, label="Previsto (1..6)")
        plt.axvline(t0, linestyle=":", alpha=0.6)
        plt.title(f"{titulo_prefix} {tag} #{rank} — t0={t0.date()} | |err t+6|={abs(err6):.3f}  (true={yt[h_idx]:.2f}, pred={yp[h_idx]:.2f})")
        plt.ylabel("Anomalia (°C)")
        plt.grid(True, alpha=0.25, linestyle="--"); plt.legend(frameon=False); plt.tight_layout()
        fname = os.path.join(outdir, f"{tag.lower()}_{rank:02d}_t0_{t0.date()}.png")
        plt.savefig(fname, dpi=150); plt.close()

    for r, ix in enumerate(melhores_idx, start=1): _plot_case(ix, "MELHOR", r)
    for r, ix in enumerate(piores_idx, start=1):   _plot_case(ix, "PIOR", r)

# =========================
# ======= MODELOS ========= (idênticos)
# =========================
def fit_modelos_arvore(X_trn: np.ndarray, Y_trn: np.ndarray, cfg: Config, sample_weight: np.ndarray = None) -> Dict[str, List]:
    H = Y_trn.shape[1]
    modelos_ponto, modelos_q_low, modelos_q_high = [], [], []
    q_low, q_high = cfg.quantis
    for k in range(H):
        yk = Y_trn[:, k]
        if cfg.reg_ponto.upper() == "RF":
            reg_p = RandomForestRegressor(
                n_estimators=cfg.rf_n_estimators, max_depth=cfg.rf_max_depth,
                min_samples_leaf=cfg.rf_min_samples_leaf, random_state=42, n_jobs=-1
            )
        else:
            reg_p = GradientBoostingRegressor(
                n_estimators=cfg.gbdt_n_estimators, learning_rate=cfg.gbdt_lr,
                max_depth=cfg.gbdt_max_depth, loss="squared_error", random_state=42
            )
        reg_l = GradientBoostingRegressor(
            n_estimators=cfg.gbdt_n_estimators, learning_rate=cfg.gbdt_lr,
            max_depth=cfg.gbdt_max_depth, loss="quantile", alpha=q_low, random_state=42
        )
        reg_u = GradientBoostingRegressor(
            n_estimators=cfg.gbdt_n_estimators, learning_rate=cfg.gbdt_lr,
            max_depth=cfg.gbdt_max_depth, loss="quantile", alpha=q_high, random_state=42
        )
        reg_p.fit(X_trn, yk, sample_weight=sample_weight)
        reg_l.fit(X_trn, yk, sample_weight=sample_weight)
        reg_u.fit(X_trn, yk, sample_weight=sample_weight)
        modelos_ponto.append(reg_p); modelos_q_low.append(reg_l); modelos_q_high.append(reg_u)
    return {"ponto": modelos_ponto, "q_low": modelos_q_low, "q_high": modelos_q_high}

def predict_modelos_arvore(modelos: Dict[str, List], X: np.ndarray) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
    H = len(modelos["ponto"]); N = X.shape[0]
    Y_mean = np.zeros((N, H), dtype=float)
    Y_low  = np.zeros((N, H), dtype=float)
    Y_high = np.zeros((N, H), dtype=float)
    for k in range(H):
        Y_mean[:, k] = modelos["ponto"][k].predict(X)
        Y_low[:, k]  = modelos["q_low"][k].predict(X)
        Y_high[:, k] = modelos["q_high"][k].predict(X)
    return Y_mean, Y_low, Y_high

def fit_classificador_direcao(X_trn: np.ndarray, y_dir_trn: np.ndarray, cfg: Config, sample_weight: np.ndarray = None):
    if cfg.clf_tipo.upper() == "RF":
        clf = RandomForestClassifier(n_estimators=600, max_depth=None, min_samples_leaf=2, random_state=42, n_jobs=-1)
    else:
        clf = GradientBoostingClassifier(n_estimators=600, learning_rate=0.03, max_depth=3, random_state=42)
    clf.fit(X_trn, y_dir_trn.astype(int), sample_weight=sample_weight)
    return clf

# =========================
# ======= PIPELINES =======
# =========================
def criar_supervisionado(X_base: np.ndarray, y: np.ndarray, horizonte: int):
    n = X_base.shape[0]; max_i = n - horizonte
    if max_i <= 0: raise ValueError("Base curta para o horizonte solicitado.")
    X = X_base[:max_i]
    Y = np.array([y[i + 1 : i + 1 + horizonte] for i in range(max_i)])
    return X, Y

def dividir_treino_validacao_teste(datas, anos_validacao: int, anos_teste: int):
    datas = pd.DatetimeIndex(datas)
    fim = datas.max()
    inicio_teste = fim - pd.DateOffset(years=anos_teste) + pd.offsets.MonthBegin(0)
    inicio_valid = inicio_teste - pd.DateOffset(years=anos_validacao)
    mask_trn = np.asarray(datas < inicio_valid)
    mask_val = np.asarray((datas >= inicio_valid) & (datas < inicio_teste))
    mask_tst = np.asarray(datas >= inicio_teste)
    if mask_trn.sum() == 0 or mask_val.sum() == 0 or mask_tst.sum() == 0:
        print("[AVISO] Partição: treino/val/test =", mask_trn.sum(), mask_val.sum(), mask_tst.sum())
    return mask_trn, mask_val, mask_tst

def build_lag_matrix(serie: pd.Series, W: int) -> Tuple[np.ndarray, pd.DatetimeIndex]:
    x = serie.values.astype(float); idx = serie.index
    n = len(x) - W + 1
    if n <= 0: raise ValueError("Série muito curta para W lags.")
    X = np.zeros((n, W), dtype=float)
    for i in range(n): X[i, :] = x[i:i+W]
    datas = idx[W-1:]
    return X, datas

# RQA FULL (idêntico ao seu pipeline: MI->tau, embedding m, features básicas + RQA)
def montar_X_full_RQA(serie: pd.Series, cfg: Config):
    tau, im = otimizar_tau_MI(serie, cfg)
    m = cfg.embedding_m_fixo
    X_embed, datas_embed = construir_embedding(serie, tau=tau, m=m)
    df_feat = engenhar_features_basicas(serie)
    df_rqa  = rqa_rolling_features(serie, cfg) if cfg.rqa_habilitar else pd.DataFrame(index=serie.index)
    feats = df_feat.join(df_rqa, how="left") if not df_rqa.empty else df_feat.copy()
    feats = feats.reindex(datas_embed).dropna()
    n = min(X_embed.shape[0], feats.shape[0])
    X_embed = X_embed[-n:]; feats = feats.iloc[-n:]; datas_embed = datas_embed[-n:]
    y_alinhado = serie.loc[datas_embed].values.astype(float)
    X_full = np.hstack([X_embed, feats.values])
    return X_full, y_alinhado, datas_embed, tau, im, m

# BRUTO (somente lags W, sem MI, sem embedding, sem RQA)
def montar_X_full_BRUTO(serie: pd.Series, cfg: Config):
    X_lag, datas_lag = build_lag_matrix(serie, cfg.bruto_W_lags)
    y_alinhado = serie.loc[datas_lag].values.astype(float)
    return X_lag, y_alinhado, datas_lag

# =========================
# ========= MAIN ==========
# =========================
if __name__ == "__main__":
    # Pastas
    root = CFG.pasta_raiz
    pasta_rqa   = os.path.join(root, "rqa")
    pasta_bruto = os.path.join(root, "bruto")
    pasta_cmp   = os.path.join(root, "comparativo")
    for p in [root, pasta_rqa, pasta_bruto, pasta_cmp]:
        os.makedirs(p, exist_ok=True)

    # Série
    serie = ler_serie_csv(CFG.caminho_csv, CFG.coluna_data, CFG.coluna_valor)

    # ===== RQA: exatamente como seu script =====
    Xfull_rqa, y_rqa, datas_rqa, tau, im, m = montar_X_full_RQA(serie, CFG)
    Xr, Yr = criar_supervisionado(Xfull_rqa, y_rqa, CFG.horizonte)
    datas_rqa_alvo = datas_rqa[:len(Xr)]

    # ===== BRUTO: apenas lags W =====
    Xfull_b, y_b, datas_b = montar_X_full_BRUTO(serie, CFG)
    Xb_all, Yb_all = criar_supervisionado(Xfull_b, y_b, CFG.horizonte)
    datas_b_alvo = datas_b[:len(Xb_all)]

    # ===== Alinha datas (mesmos t) e usa os MESMOS splits =====
    common = pd.DatetimeIndex(sorted(set(datas_rqa_alvo).intersection(set(datas_b_alvo))))
    def alinhar(X, Y, datas, common_idx):
        mask = pd.Index(datas).isin(common_idx)
        X = X[mask]; Y = Y[mask]; datas = datas[mask]
        order = pd.Series(range(len(datas)), index=datas).reindex(common_idx).values
        return X[order], Y[order], common_idx

    Xr, Yr, datas = alinhar(Xr, Yr, datas_rqa_alvo, common)
    Xb, Yb, _     = alinhar(Xb_all, Yb_all, datas_b_alvo, common)

    # Splits (idênticos para os dois)
    mask_trn, mask_val, mask_tst = dividir_treino_validacao_teste(datas, CFG.anos_validacao, CFG.anos_teste)

    # Pesos por turning points (idênticos)
    tp_flags = marcar_turning_points(serie, window=CFG.tp_window).reindex(datas).fillna(0).values.astype(float)
    w_all = 1.0 + CFG.tp_gamma * tp_flags
    w_trn = w_all[mask_trn]

    # Rótulos de direção (iguais para ambos)
    y_t   = serie.reindex(datas).values
    y_t1  = pd.Series(y_t, index=datas).shift(-1).values
    y_dir = (y_t1 - y_t > 0).astype(int)
    y_dir_trn, y_dir_val, y_dir_tst = y_dir[mask_trn], y_dir[mask_val], y_dir[mask_tst]

    # ===== Treino RQA =====
    Xr_trn, Yr_trn = Xr[mask_trn], Yr[mask_trn]
    Xr_val, Yr_val = Xr[mask_val], Yr[mask_val]
    Xr_tst, Yr_tst = Xr[mask_tst], Yr[mask_tst]

    modelos_r = fit_modelos_arvore(Xr_trn, Yr_trn, CFG, sample_weight=w_trn)
    Yr_pred_val, Yr_low_val, Yr_high_val = predict_modelos_arvore(modelos_r, Xr_val)
    Yr_pred_tst, Yr_low_tst, Yr_high_tst = predict_modelos_arvore(modelos_r, Xr_tst)

    clf_r = fit_classificador_direcao(Xr_trn, y_dir_trn, CFG, sample_weight=w_trn)
    p_dir_r_val = clf_r.predict_proba(Xr_val)[:, 1] if len(Xr_val) else np.array([])
    p_dir_r_tst = clf_r.predict_proba(Xr_tst)[:, 1] if len(Xr_tst) else np.array([])
    th_r = 0.5 if (p_dir_r_val is None or len(p_dir_r_val) == 0) else otimiza_threshold_dir_val(p_dir_r_val, y_dir_val)





    # ===== Treino BRUTO =====
    Xb_trn, Yb_trn = Xb[mask_trn], Yb[mask_trn]
    Xb_val, Yb_val = Xb[mask_val], Yb[mask_val]
    Xb_tst, Yb_tst = Xb[mask_tst], Yb[mask_tst]

    modelos_b = fit_modelos_arvore(Xb_trn, Yb_trn, CFG, sample_weight=w_trn)
    Yb_pred_val, Yb_low_val, Yb_high_val = predict_modelos_arvore(modelos_b, Xb_val)
    Yb_pred_tst, Yb_low_tst, Yb_high_tst = predict_modelos_arvore(modelos_b, Xb_tst)

    clf_b = fit_classificador_direcao(Xb_trn, y_dir_trn, CFG, sample_weight=w_trn)
    p_dir_b_val = clf_b.predict_proba(Xb_val)[:, 1] if len(Xb_val) else np.array([])
    p_dir_b_tst = clf_b.predict_proba(Xb_tst)[:, 1] if len(Xb_tst) else np.array([])
    th_b = 0.5 if (p_dir_b_val is None or len(p_dir_b_val) == 0) else otimiza_threshold_dir_val(p_dir_b_val, y_dir_val)

    # ===== Métricas agregadas =====
    def agg(Y_true, Y_pred):
        return {
            "MAE": float(mean_absolute_error(Y_true.reshape(-1), Y_pred.reshape(-1))) if len(Y_true) else np.nan,
            "RMSE": float(rmse_robusto(Y_true.reshape(-1), Y_pred.reshape(-1))) if len(Y_true) else np.nan
        }

    m_r = agg(Yr_tst, Yr_pred_tst)
    m_b = agg(Yb_tst, Yb_pred_tst)
    dir_r = float(((p_dir_r_tst >= 0.5).astype(int) == y_dir_tst).mean()) if len(p_dir_r_tst) else np.nan
    dir_b = float(((p_dir_b_tst >= 0.5).astype(int) == y_dir_tst).mean()) if len(p_dir_b_tst) else np.nan

    print("[TEST] RQA   | MAE={:.3f}, RMSE={:.3f}, DirAcc(0.5)={:.3f}, th*={:.2f}".format(m_r["MAE"], m_r["RMSE"], dir_r, th_r))
    print("[TEST] BRUTO | MAE={:.3f}, RMSE={:.3f}, DirAcc(0.5)={:.3f}, th*={:.2f}".format(m_b["MAE"], m_b["RMSE"], dir_b, th_b))

    # ===== Salvar pacotes completos de cada pipeline =====
    def salvar_pipeline(tag: str, pasta: str,
                        datas_val, Y_val, Yp_val, Yl_val, Yu_val,
                        datas_tst, Y_tst, Yp_tst, Yl_tst, Yu_tst,
                        p_dir_val, y_dir_val, p_dir_tst, y_dir_tst,
                        modelos, X_feat_last):
        os.makedirs(pasta, exist_ok=True)
        cols = [f"t+{i}" for i in range(1, CFG.horizonte + 1)]

        # CSVs val/test
        pd.DataFrame(Yp_val, index=datas_val, columns=cols).to_csv(os.path.join(pasta, "val_pred_mean.csv"), index_label="data")
        pd.DataFrame(Yl_val, index=datas_val, columns=cols).to_csv(os.path.join(pasta, "val_pred_q10.csv"), index_label="data")
        pd.DataFrame(Yu_val, index=datas_val, columns=cols).to_csv(os.path.join(pasta, "val_pred_q90.csv"), index_label="data")
        pd.DataFrame(Y_val, index=datas_val, columns=[f"y{i}" for i in range(1, CFG.horizonte + 1)]).to_csv(os.path.join(pasta, "val_true.csv"), index_label="data")

        df_pm = pd.DataFrame(Yp_tst, index=datas_tst, columns=cols)
        df_pl = pd.DataFrame(Yl_tst, index=datas_tst, columns=cols)
        df_pu = pd.DataFrame(Yu_tst, index=datas_tst, columns=cols)
        df_y  = pd.DataFrame(Y_tst, index=datas_tst, columns=[f"y{i}" for i in range(1, CFG.horizonte + 1)])
        df_pm.to_csv(os.path.join(pasta, "tst_pred_mean.csv"), index_label="data")
        df_pl.to_csv(os.path.join(pasta, "tst_pred_q10.csv"), index_label="data")
        df_pu.to_csv(os.path.join(pasta, "tst_pred_q90.csv"), index_label="data")
        df_y.to_csv(os.path.join(pasta, "tst_true.csv"), index_label="data")

        # Métricas por horizonte + plots
        y_base = serie.reindex(datas_tst).values
        dfm = per_horizon_metrics(Y_tst, Yp_tst, y_base)
        dfm.to_csv(os.path.join(pasta, "metrics_por_horizonte.csv"), index=False)
        plot_error_bars(dfm, os.path.join(pasta, "erro_barras.png"))
        plot_residuos_violin(Y_tst, Yp_tst, os.path.join(pasta, "residuos_violin.png"), f"{tag}: Resíduos por horizonte")
        plot_scatter_true_pred(Y_tst, Yp_tst, pasta, prefix=f"{tag}_")

        if len(p_dir_tst) and len(y_dir_tst):
            plot_dir_suite(y_dir_tst, p_dir_tst, pasta, f"{tag} —")

        # Fan chart (one-shot)
        Ym_, Yl_, Yu_ = predict_modelos_arvore(modelos, X_feat_last)
        plot_previsao_com_incerteza(
            serie_hist=serie, y_pred_h=Ym_.flatten(), y_lower_h=Yl_.flatten(), y_upper_h=Yu_.flatten(),
            titulo=f"{tag}: Próximos {CFG.horizonte} passos", outfile=os.path.join(pasta, "forecast_fan.png"), hist_ultimos=20
        )

        # Backtests H=6 (val+teste)
        if len(Y_val) and len(Y_tst):
            Y_true_all = np.vstack([Y_val, Y_tst]); Y_pred_all = np.vstack([Yp_val, Yp_tst])
            datas_all  = pd.DatetimeIndex(list(datas_val) + list(datas_tst))
        elif len(Y_tst):
            Y_true_all, Y_pred_all, datas_all = Y_tst, Yp_tst, datas_tst
        else:
            Y_true_all, Y_pred_all, datas_all = Y_val, Yp_val, datas_val

        backtests_h6_plots(
            serie=serie, datas_inicio=datas_all, Y_true=Y_true_all, Y_pred=Y_pred_all,
            outdir=os.path.join(pasta, "backtests"), top_n=5, hist_ultimos=20, horizonte=CFG.horizonte, titulo_prefix=tag
        )

    # Salva RQA
    salvar_pipeline(
        tag="RQA", pasta=pasta_rqa,
        datas_val=datas[mask_val], Y_val=Yr[mask_val], Yp_val=Yr_pred_val, Yl_val=Yr_low_val, Yu_val=Yr_high_val,
        datas_tst=datas[mask_tst], Y_tst=Yr[mask_tst], Yp_tst=Yr_pred_tst, Yl_tst=Yr_low_tst, Yu_tst=Yr_high_tst,
        p_dir_val=p_dir_r_val, y_dir_val=y_dir_val, p_dir_tst=p_dir_r_tst, y_dir_tst=y_dir_tst,
        modelos=modelos_r, X_feat_last=Xr[-1:].astype(float)
    )

    # Salva BRUTO
    salvar_pipeline(
        tag="BRUTO", pasta=pasta_bruto,
        datas_val=datas[mask_val], Y_val=Yb[mask_val], Yp_val=Yb_pred_val, Yl_val=Yb_low_val, Yu_val=Yb_high_val,
        datas_tst=datas[mask_tst], Y_tst=Yb[mask_tst], Yp_tst=Yb_pred_tst, Yl_tst=Yb_low_tst, Yu_tst=Yb_high_tst,
        p_dir_val=p_dir_b_val, y_dir_val=y_dir_val, p_dir_tst=p_dir_b_tst, y_dir_tst=y_dir_tst,
        modelos=modelos_b, X_feat_last=Xb[-1:].astype(float)
    )

    # ====== Comparativo lado a lado ======
    comp = pd.DataFrame([
        {"Pipeline": "RQA",   "MAE": m_r["MAE"], "RMSE": m_r["RMSE"], "DirAcc(0.5)": dir_r, "th* (val)": th_r},
        {"Pipeline": "BRUTO", "MAE": m_b["MAE"], "RMSE": m_b["RMSE"], "DirAcc(0.5)": dir_b, "th* (val)": th_b},
    ])
    comp.to_csv(os.path.join(pasta_cmp, "comparativo_geral.csv"), index=False)

    # Comparativo por horizonte
    y_base_tst = serie.reindex(datas[mask_tst]).values
    mR = per_horizon_metrics(Yr[mask_tst], Yr_pred_tst, y_base_tst); mR["Pipeline"] = "RQA"
    mB = per_horizon_metrics(Yb[mask_tst], Yb_pred_tst, y_base_tst); mB["Pipeline"] = "BRUTO"
    mh = pd.concat([mR, mB], axis=0)
    mh.to_csv(os.path.join(pasta_cmp, "comparativo_por_horizonte.csv"), index=False)

    # Gráficos comparativos (MAE/RMSE por horizonte)
    H = CFG.horizonte; idx = np.arange(1, H+1); w = 0.35
    plt.figure(figsize=(10,4.8))
    mae_r = mR.set_index("h")["MAE"].reindex(idx).values
    mae_b = mB.set_index("h")["MAE"].reindex(idx).values
    plt.bar(idx - w/2, mae_r, width=w, label="RQA")
    plt.bar(idx + w/2, mae_b, width=w, label="BRUTO")
    plt.xticks(idx, [f"t+{i}" for i in idx]); plt.ylabel("MAE"); plt.title("MAE por horizonte — RQA vs BRUTO")
    plt.grid(axis="y", alpha=0.25, linestyle="--"); plt.legend(frameon=False); plt.tight_layout()
    plt.savefig(os.path.join(pasta_cmp, "mae_por_horizonte.png"), dpi=150); plt.close()

    plt.figure(figsize=(10,4.8))
    rmse_r = mR.set_index("h")["RMSE"].reindex(idx).values
    rmse_b = mB.set_index("h")["RMSE"].reindex(idx).values
    plt.bar(idx - w/2, rmse_r, width=w, label="RQA")
    plt.bar(idx + w/2, rmse_b, width=w, label="BRUTO")
    plt.xticks(idx, [f"t+{i}" for i in idx]); plt.ylabel("RMSE"); plt.title("RMSE por horizonte — RQA vs BRUTO")
    plt.grid(axis="y", alpha=0.25, linestyle="--"); plt.legend(frameon=False); plt.tight_layout()
    plt.savefig(os.path.join(pasta_cmp, "rmse_por_horizonte.png"), dpi=150); plt.close()

    # Diagnóstico IM do RQA (como no seu script)
    xs = np.arange(1, len(im)+1)
    wl = CFG.im_savgol_window if CFG.im_savgol_window % 2 else CFG.im_savgol_window+1
    wl = min(wl, len(im)-(1-len(im)%2)) if len(im) >= 5 else max(3, len(im)//2*2+1)
    im_suav = savgol_filter(im, window_length=max(3, wl), polyorder=min(CFG.im_savgol_poly, 3)) if len(im) >= 5 else im
    plt.figure(); plt.plot(xs, im, label="IM bruta"); plt.plot(xs, im_suav, "--", label="IM suavizada")
    plt.axvline(tau, linestyle=":", label=f"τ={tau}")
    plt.xlabel("τ (meses)"); plt.ylabel("Informação Mútua"); plt.title("Informação Mútua por atraso (RQA)")
    plt.legend(); plt.tight_layout(); plt.savefig(os.path.join(pasta_rqa, "diagnostico_IM.png"), dpi=150); plt.close()

    print("\n=== RESUMO COMPARATIVO ===")
    print(comp.to_string(index=False))
    print(f"\nArquivos salvos em: {os.path.abspath(root)}")
