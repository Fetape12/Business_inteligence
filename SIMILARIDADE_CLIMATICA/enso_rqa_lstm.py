# -*- coding: utf-8 -*-
"""
ENSO (Niño3.4) -> RQA/Embedding -> IA para prever valor e viradas (t+1..t+H)

Rodar direto no VSCode (sem argumentos).

Inclui:
- m fixo (=3), τ otimizado via Informação Mútua (IM suavizada)
- Features endógenas (dx, d2x, médias/medianas/IQR móveis, slope local)
- RQA deslizante (RR, DET, LAM, TT, ENTR) como features
- Rede multi-tarefa: y_hat (multi-step) + dir_hat (probabilidade Δx>0)
- Pesos maiores perto de turning points (amostras raras)
- Métricas: MAE/RMSE, Correlação, Acerto Direcional por horizonte, suite direcional
- Gráfico de previsão com incerteza (mostrando só últimos 20 pontos do histórico)
- Backtests (H=6): 5 piores e 5 melhores janelas históricas (val+teste)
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

    # horizonte/modelo
    horizonte: int = 6
    anos_validacao: int = 5
    anos_teste: int = 5

    # arquitetura
    modelo: str = "LSTM"               # "LSTM" | "BiLSTM" | "TCN"
    unidades: int = 64
    dropout: float = 0.1
    tcn_kernel_size: int = 3
    tcn_dilations: Tuple[int, ...] = (1, 2, 4, 8)

    # treino
    epocas: int = 200
    batch_size: int = 32
    lr: float = 1e-3
    perda_y: float = 1.0
    perda_dir: float = 0.7
    es_paciencia: int = 35
    es_monitor: str = "val_y_hat_loss"  # foca na cabeça de regressão

    # pesos de amostra (turning points)
    tp_gamma: float = 3.0
    tp_window: int = 2

    # I/O
    pasta_saidas: str = "saidas"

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

from scipy.signal import savgol_filter, find_peaks

# TensorFlow opcional (permite preparar dados mesmo sem TF)
try:
    import tensorflow as tf
    from tensorflow.keras import layers, callbacks, models, regularizers
    tf.get_logger().setLevel("ERROR")
except Exception:
    tf = None

# Seeds
random.seed(42)
np.random.seed(42)
if tf is not None:
    tf.random.set_seed(42)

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
# ===== Modelos Keras =====
# =========================
def criar_modelo_multitarefa(cfg: Config, n_features: int, horizonte: int):
    if tf is None:
        return None

    inp = layers.Input(shape=(1, n_features))

    if cfg.modelo.upper() == "BILSTM":
        x = layers.Bidirectional(layers.LSTM(cfg.unidades, return_sequences=False))(inp)
    elif cfg.modelo.upper() == "TCN":
        x = inp
        for d in cfg.tcn_dilations:
            x_res = x
            x = layers.Conv1D(filters=cfg.unidades, kernel_size=cfg.tcn_kernel_size, dilation_rate=d,
                              padding="causal", activation="relu")(x)
            x = layers.Dropout(cfg.dropout)(x)
            if x_res.shape[-1] != x.shape[-1]:
                x_res = layers.Conv1D(cfg.unidades, 1, padding="same")(x_res)
            x = layers.Add()([x, x_res])
        x = layers.GlobalMaxPool1D()(x)
    else:
        x = layers.LSTM(cfg.unidades, return_sequences=False)(inp)

    x = layers.Dropout(cfg.dropout)(x)
    h = layers.Dense(cfg.unidades, activation="relu",
                     kernel_regularizer=regularizers.l2(1e-4))(x)

    out_reg = layers.Dense(horizonte, name="y_hat", activation="linear")(h)
    out_dir = layers.Dense(1, name="dir_hat", activation="sigmoid")(h)

    model = models.Model(inp, [out_reg, out_dir])
    model.compile(
        optimizer=tf.keras.optimizers.Adam(learning_rate=cfg.lr),
        loss=["mse", "binary_crossentropy"],
        loss_weights=[cfg.perda_y, cfg.perda_dir],
        metrics=[["mae"], ["accuracy"]]
    )
    return model

# =========================
# ====== PLOT PREVISÃO ====
# =========================
def plot_previsao_com_incerteza(
    serie_hist: pd.Series,
    y_pred_h: np.ndarray,                 # (H,)
    y_lower_h: np.ndarray = None,
    y_upper_h: np.ndarray = None,
    residuais_por_h: np.ndarray = None,   # (N,H) ou (H,)
    titulo: str = "Niño 3.4 — Previsão com Incerteza",
    ylabel: str = "Anomalia (°C)",
    outfile: str = None,
    hist_ultimos: int = None
):
    assert y_pred_h.ndim == 1, "y_pred_h deve ser vetor (H,)"

    hist = (serie_hist.tail(hist_ultimos)
            if (hist_ultimos is not None and hist_ultimos > 0)
            else serie_hist)

    freq = (getattr(serie_hist.index, "freqstr", None)
            or pd.infer_freq(serie_hist.index)
            or "MS")
    last_ts = serie_hist.index[-1]
    future_idx = pd.date_range(start=last_ts, periods=len(y_pred_h)+1, freq=freq)[1:]

    if y_lower_h is None or y_upper_h is None:
        if residuais_por_h is not None:
            resid = np.asarray(residuais_por_h)
            if resid.ndim == 2 and resid.shape[1] == len(y_pred_h):
                sigmas = resid.std(axis=0)
            elif resid.ndim == 1 and resid.shape[0] == len(y_pred_h):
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
    plt.fill_between(future_idx, y_lower_h, y_upper_h, alpha=0.25, label="Incerteza")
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
# ====== MÉTRICAS/plots ===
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
    outdir: str = "saidas"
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
    """Plota as 5 piores e 5 melhores janelas para o horizonte H (default=6)."""
    os.makedirs(outdir, exist_ok=True)
    if Y_true.shape[0] == 0: 
        print("[AVISO] Sem amostras para backtest."); 
        return

    h_idx = horizonte - 1
    erros = np.abs(Y_true[:, h_idx] - Y_pred[:, h_idx])
    order = np.argsort(erros)  # asc: melhores primeiro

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
def preparar_para_lstm(X: np.ndarray) -> np.ndarray:
    return X.reshape((X.shape[0], 1, X.shape[1]))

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

    # 7) rótulos
    X_all, Y_all = criar_supervisionado(X_full, y_alinhado, horizonte=cfg.horizonte)
    datas_alvo = datas_embed[:len(X_all)]

    # cabeça direcional: 1 se (y_{t+1} - y_t) > 0
    y_next1 = np.array([y_alinhado[i+1] for i in range(len(y_alinhado)-cfg.horizonte)])
    y_curr  = y_alinhado[:len(y_next1)]
    y_dir = (y_next1 - y_curr > 0).astype(np.float32)
    y_dir = y_dir[:len(X_all)].reshape(-1, 1)

    # 8) splits
    mask_trn, mask_val, mask_tst = dividir_treino_validacao_teste(datas_alvo, cfg.anos_validacao, cfg.anos_teste)
    X_trn, Y_trn = X_all[mask_trn], Y_all[mask_trn]
    X_val, Y_val = X_all[mask_val], Y_all[mask_val]
    X_tst, Y_tst = X_all[mask_tst], Y_all[mask_tst]
    y_dir_trn, y_dir_val, y_dir_tst = y_dir[mask_trn], y_dir[mask_val], y_dir[mask_tst]
    datas_val = datas_alvo[mask_val]; datas_tst = datas_alvo[mask_tst]

    # 9) pesos por turning points
    tp_flags = marcar_turning_points(serie, window=cfg.tp_window)
    tp_flags = tp_flags.reindex(datas_alvo).fillna(0).values.astype(float)
    sample_w = 1.0 + cfg.tp_gamma * tp_flags
    w_trn, w_val = sample_w[mask_trn], sample_w[mask_val]

    # 10) escalonamento + reshape
    escalador = StandardScaler()
    X_trn_scaled = escalador.fit_transform(X_trn)
    X_val_scaled = escalador.transform(X_val)
    X_tst_scaled = escalador.transform(X_tst)
    with open(os.path.join(cfg.pasta_saidas, "escalador.pkl"), "wb") as f:
        pickle.dump(escalador, f)
    X_trn_lstm = preparar_para_lstm(X_trn_scaled)
    X_val_lstm = preparar_para_lstm(X_val_scaled)
    X_tst_lstm = preparar_para_lstm(X_tst_scaled)

    resultados: Dict[str, Any] = {
        "serie": serie, "tau": tau, "im": im, "m": m,
        "X_full": X_full, "escalador": escalador,
        "datas_alvo": datas_alvo, "mask_val": mask_val, "mask_tst": mask_tst,
        "datas_val": datas_val, "datas_tst": datas_tst,
        "Y_trn": Y_trn, "Y_val": Y_val, "Y_tst": Y_tst,
        "X_trn_lstm": X_trn_lstm, "X_val_lstm": X_val_lstm, "X_tst_lstm": X_tst_lstm,
        "y_dir_trn": y_dir_trn, "y_dir_val": y_dir_val, "y_dir_tst": y_dir_tst,
        "w_trn": w_trn, "w_val": w_val
    }

    # 11) modelo + treino (se TF disponível)
    if tf is None:
        print("[AVISO] TensorFlow não detectado. Dados prontos.")
        print(f"τ={tau}, m={m}, X_dim={X_trn_lstm.shape[-1]}")
        resultados["modelo"] = None
        return resultados

    model = criar_modelo_multitarefa(cfg, n_features=X_trn_lstm.shape[-1], horizonte=cfg.horizonte)
    es  = callbacks.EarlyStopping(
        monitor=cfg.es_monitor, patience=cfg.es_paciencia,
        min_delta=1e-4, mode="min", restore_best_weights=True, verbose=1
    )
    rlp = callbacks.ReduceLROnPlateau(monitor=cfg.es_monitor, factor=0.5, patience=10, min_lr=1e-5, mode="min", verbose=1)
    csvlog = callbacks.CSVLogger(os.path.join(cfg.pasta_saidas, "treino_log.csv"), append=False)

    assert len(X_trn_lstm) == len(Y_trn) == len(y_dir_trn) == len(w_trn)
    assert len(X_val_lstm) == len(Y_val) == len(y_dir_val) == len(w_val)

    hist = model.fit(
        X_trn_lstm,
        [Y_trn, y_dir_trn],
        validation_data=(X_val_lstm, [Y_val, y_dir_val]),
        epochs=cfg.epocas,
        batch_size=cfg.batch_size,
        verbose=2,
        callbacks=[es, rlp, csvlog],
        sample_weight=[w_trn, w_trn]
    )

    if cfg.es_monitor in hist.history:
        best_epoch = int(np.argmin(hist.history[cfg.es_monitor]))
        print(f"[INFO] Best epoch: {best_epoch+1} | {cfg.es_monitor}={hist.history[cfg.es_monitor][best_epoch]:.4f}")

    # 12) avaliação no val+teste
    Y_pred_val, P_dir_val = model.predict(X_val_lstm, verbose=0)
    Y_pred_tst, P_dir_tst = model.predict(X_tst_lstm, verbose=0)

    mae = mean_absolute_error(Y_tst.reshape(-1), Y_pred_tst.reshape(-1))
    rmse = rmse_robusto(Y_tst.reshape(-1), Y_pred_tst.reshape(-1))
    print(f"[TEST] τ={tau}, m={m} | MAE={mae:.3f}, RMSE={rmse:.3f}")

    y_dir_tst_true = y_dir_tst.reshape(-1)
    y_dir_tst_pred = (P_dir_tst.reshape(-1) >= 0.5).astype(int)
    directional_accuracy = float((y_dir_tst_true == y_dir_tst_pred).mean())
    print(f"[TEST] Directional Accuracy (t+1): {directional_accuracy:.3f}")

    # Turning-Point F1
    y_test_series = serie.reindex(datas_tst).values
    tp_true = turning_point_labels(y_test_series)
    tp_pred = (y_dir_tst_pred[1:] != y_dir_tst_pred[:-1]).astype(int) if len(y_dir_tst_pred) >= 2 else np.array([], dtype=int)
    min_len = min(len(tp_true), len(tp_pred))
    if min_len == 0:
        f = p = r = 0.0
    else:
        tp_true = tp_true[-min_len:]; tp_pred = tp_pred[-min_len:]
        p, r, f, _ = precision_recall_fscore_support(tp_true, tp_pred, average="binary", zero_division=0)
    print(f"[TEST] Turning-Point F1={f:.3f} (P={p:.3f}, R={r:.3f})")

    # 13) salvar diagnósticos IM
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

    # CSV previsões teste
    colunas = [f"t+{i}" for i in range(1, cfg.horizonte + 1)]
    df_pred_tst = pd.DataFrame(Y_pred_tst, index=datas_tst, columns=colunas)
    df_true_tst = pd.DataFrame(Y_tst, index=datas_tst, columns=[f"y{i}" for i in range(1, cfg.horizonte + 1)])
    df_out_tst = pd.concat([df_true_tst, df_pred_tst.add_prefix("pred_")], axis=1)
    df_out_tst.to_csv(os.path.join(cfg.pasta_saidas, "previsoes_6passos_teste.csv"), index_label="data")

    model.save(os.path.join(cfg.pasta_saidas, "modelo_multitarefa.keras"))

    for passo in [1, 3, 6]:
        if passo > cfg.horizonte: continue
        plt.figure()
        plt.plot(df_true_tst[f"y{passo}"], label="Verdadeiro")
        plt.plot(df_pred_tst[f"t+{passo}"], label="Previsto")
        plt.xlabel("Tempo (mês da janela)")
        plt.ylabel("Niño3.4 anomalia")
        plt.title(f"Teste: previsão t+{passo}")
        plt.legend(); plt.tight_layout()
        plt.savefig(os.path.join(cfg.pasta_saidas, f"comparacao_t+{passo}.png"), dpi=150)
        plt.close()

    resultados.update({
        "modelo": model,
        "Y_pred_val": Y_pred_val, "P_dir_val": P_dir_val, "datas_val": datas_val,
        "Y_pred_tst": Y_pred_tst, "P_dir_tst": P_dir_tst, "datas_tst": datas_tst
    })
    return resultados

# =========================
# ========= MAIN ==========
# =========================
if __name__ == "__main__":
    res = pipeline(CFG)

    if res.get("modelo", None) is not None:
        serie    = res["serie"]
        X_full   = res["X_full"]
        escalador= res["escalador"]
        model    = res["modelo"]
        X_val_lstm, X_tst_lstm = res["X_val_lstm"], res["X_tst_lstm"]
        Y_val, Y_tst           = res["Y_val"], res["Y_tst"]
        Y_pred_val, Y_pred_tst = res["Y_pred_val"], res["Y_pred_tst"]
        P_dir_tst, y_dir_tst   = res["P_dir_tst"], res["y_dir_tst"]
        datas_val, datas_tst   = res["datas_val"], res["datas_tst"]

        # Previsão "one-shot" do último estado
        X_ult = X_full[-1:].astype(float)
        X_ult_scaled = escalador.transform(X_ult)
        X_ult_lstm = preparar_para_lstm(X_ult_scaled)
        Y_pred_ult, _ = model.predict(X_ult_lstm, verbose=0)
        y_pred_h = Y_pred_ult.flatten()

        # resíduos por passo (val + teste)
        residuais_por_h = None
        try:
            residuais_por_h = (Y_val - Y_pred_val) if len(Y_val) else None
            if len(Y_tst):
                res_tst = (Y_tst - Y_pred_tst)
                residuais_por_h = res_tst if residuais_por_h is None else np.vstack([residuais_por_h, res_tst])
        except Exception:
            pass

        # Plot previsão com incerteza (últimos 20 pontos do histórico)
        plot_previsao_com_incerteza(
            serie_hist=serie,
            y_pred_h=y_pred_h,
            residuais_por_h=residuais_por_h,
            titulo="Niño 3.4 — Próximos 6 passos",
            ylabel="Anomalia (°C)",
            outfile=os.path.join(CFG.pasta_saidas, "forecast_fan.png"),
            hist_ultimos=20
        )

        # ====== Estatísticas e gráficos de erro por horizonte (teste) ======
        datas_teste = datas_tst
        y_base = serie.reindex(datas_teste).values
        compute_and_plot_error_suite(
            Y_true=Y_tst,
            Y_pred=Y_pred_tst,
            datas_teste=datas_teste,
            y_base=y_base,
            dir_prob=P_dir_tst,
            dir_true=res.get("y_dir_tst"),
            outdir=CFG.pasta_saidas
        )

        # ====== Backtests H=6: 5 melhores e 5 piores (val + teste) ======
        # Junta validação e teste para aumentar amostras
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
