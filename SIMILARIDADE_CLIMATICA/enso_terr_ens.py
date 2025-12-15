# -*- coding: utf-8 -*-
"""
Previsão ENSO (Niño 3.4) — Pipeline com cache de IA + plots completos + CSV com meses (t+1..t+12)

Inclui:
- Cache/recarga de modelos por índice e m: SIMILARIDADE_CLIMATICA/models/<indice>/m{m}/
- MI -> τ; embedding; features + sazonalidade; RQA deslizante
- Modelos por horizonte: ponto (média) + quantis (q10–q90) | RF/GBDT
- Classificador direcional (t+1) + ót. threshold
- PLots completos:
    * Fan chart com faixas ENSO + q10–q90 + valores numéricos nos pontos
    * Comparativo m2/m3/m4 (ponto)
    * Métricas estendidas por horizonte (VAL/TEST) e TABELA COMO FIGURA (PNG)
    * Curvas erro×h, direção×h, hit@tol×h, cobertura×h
    * Boxplot de erros×h
    * Backtests (melhores/piores) no passo final
    * Suite de direção: matriz de confusão, ROC, calibração

Saídas principais: pasta_saidas = ...\SIMILARIDADE_CLIMATICA\saida_ia_terr
Modelos:          ...\SIMILARIDADE_CLIMATICA\models\<indice>\m{m}\
"""

import os
import warnings
warnings.filterwarnings("ignore", category=UserWarning)

from dataclasses import dataclass, replace
from typing import Optional, Tuple, List, Dict, Any

import numpy as np
import pandas as pd
import matplotlib.pyplot as plt
import matplotlib.patheffects as pe
from scipy.signal import savgol_filter, find_peaks
from joblib import dump, load
from pandas.api.types import is_numeric_dtype
from sklearn.metrics import (
    mean_absolute_error, mean_squared_error,
    precision_recall_fscore_support, confusion_matrix,
    roc_curve, roc_auc_score
)
try:
    from sklearn.calibration import calibration_curve
except Exception:
    calibration_curve = None

from sklearn.ensemble import (
    RandomForestRegressor, RandomForestClassifier,
    GradientBoostingRegressor, GradientBoostingClassifier
)

# =========================
# ====== CONFIGURAÇÃO =====
# =========================
@dataclass
class Configuracao:
    # Dados
    caminho_csv: str = r"C:\Users\FelipeTartaroPereira\Documents\LIPE\SIMILARIDADE_CLIMATICA\in\psl.noaa.gov_data_correlation_nina34.anom.csv"
    coluna_data: Optional[str] = None
    coluna_valor: Optional[str] = None
    indice_nome: str = "nina34_anom"

    # Controle de treino/cache
    TREINAR_IA: bool = True
    pasta_modelos_root: str = r"C:\Users\FelipeTartaroPereira\Documents\LIPE\SIMILARIDADE_CLIMATICA\models"

    # MI/Embedding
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

    # Horizonte e splits
    horizonte: int = 12
    anos_validacao: int = 5
    anos_teste: int = 5

    # Modelos de regressão
    reg_ponto: str = "GBDT"   # "GBDT" | "RF"
    quantis: Tuple[float, float] = (0.10, 0.90)

    # Hiperparâmetros
    rf_n_estimators: int = 500
    rf_max_depth: Optional[int] = None
    rf_min_samples_leaf: int = 2

    gbdt_n_estimators: int = 600
    gbdt_lr: float = 0.03
    gbdt_max_depth: int = 3
    gbdt_min_samples_leaf: int = 2

    # Classificador direcional
    clf_tipo: str = "GBDT"    # "GBDT" | "RF"
    tp_gamma: float = 4.0
    tp_window: int = 2

    # I/O
    pasta_saidas: str = r"C:\Users\FelipeTartaroPereira\Documents\LIPE\SIMILARIDADE_CLIMATICA\saida_ia_terr"


# =========================
# ==== CARREGAMENTO/IO ====
# =========================
class LeitorSerie:
    @staticmethod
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
        for s in sentinelas:
            valores = valores.replace(s, np.nan)

        serie = pd.Series(valores.values, index=datas.values).sort_index().dropna()
        try:
            serie = serie.asfreq("MS")
        except Exception:
            serie = serie.resample("MS").mean()
        return serie.dropna()


# =========================
# ======== MI / τ =========
# =========================
class InfoMutua:
    @staticmethod
    def calcular(x: np.ndarray, max_lag: int = 24, nbins: int = 32) -> np.ndarray:
        x = x.astype(float)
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

    @staticmethod
    def _primeiro_minimo_robusto(curva: np.ndarray, janela: int, polinomio: int, proeminencia_min: float) -> int:
        if janela % 2 == 0: janela += 1
        if janela < 5: janela = 5
        wl = min(janela, len(curva) - (1 - len(curva) % 2)) if len(curva) >= 5 else len(curva) - 1
        wl = max(3, wl if wl % 2 else wl - 1)
        y = savgol_filter(curva, window_length=wl, polyorder=min(polinomio, 3))
        inv = -y
        picos, _ = find_peaks(inv, prominence=proeminencia_min)
        if picos.size > 0: return int(picos.min() + 1)
        for i in range(1, len(curva) - 1):
            if y[i] < y[i-1] and y[i] < y[i+1]: return i + 1
        return int(np.argmin(y) + 1)

    @staticmethod
    def otimizar_tau_por_MI(serie: pd.Series, cfg: Configuracao) -> Tuple[int, np.ndarray]:
        im = InfoMutua.calcular(serie.values, max_lag=cfg.max_lag_tau, nbins=cfg.im_nbins)
        tau = InfoMutua._primeiro_minimo_robusto(im, cfg.im_savgol_window, cfg.im_savgol_poly, cfg.im_min_prominence)
        tau = int(max(1, min(tau, cfg.max_lag_tau)))
        return tau, im


# =========================
# ======= FEATURES ========
# =========================
class EngenheiroAtributos:
    @staticmethod
    def construir_embedding(serie: pd.Series, tau: int, m: int) -> Tuple[np.ndarray, pd.DatetimeIndex]:
        x = serie.values.astype(float)
        n = len(x) - (m - 1) * tau
        if n <= 0: raise ValueError(f"Série curta para tau={tau}, m={m}. len={len(x)}")
        X = np.zeros((n, m))
        for i in range(m):
            X[:, i] = x[(m-1-i)*tau : (m-1-i)*tau + n]
        datas = serie.index[(m-1)*tau : (m-1)*tau + n]
        return X, datas

    @staticmethod
    def features_basicas(serie: pd.Series) -> pd.DataFrame:
        s = serie.astype(float).copy()
        df = pd.DataFrame({"x": s})
        df["dx"]  = df["x"].diff(1)
        df["d2x"] = df["dx"].diff(1)

        t = np.arange(len(df), dtype=float)
        def inclinacao_janela(y, w):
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
            df[f"inclinacao_{w}"] = inclinacao_janela(df["x"].values, w)

        meses = s.index.month
        df["sin_m"] = np.sin(2*np.pi*meses/12)
        df["cos_m"] = np.cos(2*np.pi*meses/12)
        return df.dropna()


# =========================
# =========== RQA =========
# =========================
class RQA:
    @staticmethod
    def _embed_array(x: np.ndarray, m: int, tau: int) -> np.ndarray:
        n = len(x) - (m-1)*tau
        if n <= 0: return np.empty((0, m))
        Y = np.zeros((n, m), dtype=float)
        for i in range(m):
            Y[:, i] = x[(m-1-i)*tau:(m-1-i)*tau+n]
        return Y

    @staticmethod
    def indices_local(x_win: np.ndarray, m: int, tau: int, eps_q: float, lmin: int, vmin: int) -> dict:
        Y = RQA._embed_array(x_win, m, tau)
        if Y.size == 0:
            return {"RR": np.nan, "DET": np.nan, "LAM": np.nan, "TT": np.nan, "ENTR": np.nan}
        d2 = np.sum((Y[:, None, :] - Y[None, :, :])**2, axis=2)
        D = np.sqrt(d2)
        mask = ~np.eye(D.shape[0], dtype=bool)
        dist_vals = D[mask]
        eps = np.quantile(dist_vals, eps_q) if dist_vals.size > 0 else np.nan
        if not np.isfinite(eps) or eps <= 0:
            return {"RR": np.nan, "DET": np.nan, "LAM": np.nan, "TT": np.nan, "ENTR": np.nan}

        R = (D <= eps)
        N = R.size
        RR = R.sum() / N

        def _comprimentos_linha(bool_mat: np.ndarray, eixo: str, min_len: int) -> List[int]:
            if bool_mat.size == 0: return []
            lens = []
            n = bool_mat.shape[0]
            if eixo == "diag":
                for k in range(1, n):
                    diag = np.diag(bool_mat, k=k)
                    cnt = 0
                    for v in diag:
                        if v: cnt += 1
                        elif cnt > 0:
                            if cnt >= min_len: lens.append(cnt)
                            cnt = 0
                    if cnt >= min_len: lens.append(cnt)
            elif eixo == "vert":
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

        diag_lens = _comprimentos_linha(R, eixo="diag", min_len=lmin)
        vert_lens = _comprimentos_linha(R, eixo="vert", min_len=vmin)
        det = (sum(diag_lens) / max(R.sum(), 1)) if R.sum() > 0 else np.nan
        lam = (sum(vert_lens) / max(R.sum(), 1)) if R.sum() > 0 else np.nan
        tt  = float(np.mean(vert_lens)) if len(vert_lens) > 0 else 0.0

        if len(diag_lens) > 0:
            vals, counts = np.unique(diag_lens, return_counts=True)
            p = counts / counts.sum()
            entr = float(-(p * np.log(p + 1e-12)).sum())
        else:
            entr = 0.0

        return {"RR": RR, "DET": det, "LAM": lam, "TT": tt, "ENTR": entr}

    @staticmethod
    def rolling(serie: pd.Series, cfg: Configuracao) -> pd.DataFrame:
        if not cfg.rqa_habilitar:
            return pd.DataFrame(index=serie.index, data={"RR": np.nan, "DET": np.nan, "LAM": np.nan, "TT": np.nan, "ENTR": np.nan})
        x = serie.values.astype(float)
        idx = serie.index
        out = {"RR": [], "DET": [], "LAM": [], "TT": [], "ENTR": [], "data": []}
        W, step = cfg.rqa_window, cfg.rqa_step
        for end in range(W, len(x)+1, step):
            win = x[end-W:end]
            dc = RQA.indices_local(win, m=cfg.rqa_embed_m, tau=cfg.rqa_tau,
                                   eps_q=cfg.rqa_epsilon_quantile, lmin=cfg.rqa_lmin, vmin=cfg.rqa_vmin)
            for k in ["RR","DET","LAM","TT","ENTR"]:
                out[k].append(dc[k])
            out["data"].append(idx[end-1])
        df = pd.DataFrame(out).set_index("data")
        df_all = pd.DataFrame(index=serie.index)
        for c in ["RR","DET","LAM","TT","ENTR"]:
            df_all[c] = df[c].reindex(df_all.index).ffill()
        return df_all


# =========================
# ======= UTILIDADES ======
# =========================
class Util:
    @staticmethod
    def marcar_pontos_mudanca(x: pd.Series, janela: int = 1) -> pd.Series:
        dx = x.diff(1)
        sign = np.sign(dx)
        tp_raw = (sign.shift(1) != sign) & sign.notna() & sign.shift(1).notna()
        tp = tp_raw.copy().astype(int)
        if janela > 0:
            for k in range(1, janela+1):
                tp |= tp_raw.shift(k, fill_value=False).astype(int)
                tp |= tp_raw.shift(-k, fill_value=False).astype(int)
        return tp.astype(int)

    @staticmethod
    def rmse(y_true, y_pred) -> float:
        try: return mean_squared_error(y_true, y_pred, squared=False)
        except TypeError:
            diff = y_true - y_pred
            return float(np.sqrt(np.mean(diff*diff)))

    @staticmethod
    def criar_supervisionado(X_base: np.ndarray, y: np.ndarray, horizonte: int):
        n = X_base.shape[0]
        max_i = n - horizonte
        if max_i <= 0:
            raise ValueError("Base curta para o horizonte solicitado.")
        X = X_base[:max_i]
        Y = np.array([y[i + 1 : i + 1 + horizonte] for i in range(max_i)])
        return X, Y

    @staticmethod
    def dividir_treino_validacao_teste(datas, anos_validacao: int, anos_teste: int):
        datas = pd.DatetimeIndex(datas)
        fim = datas.max()
        inicio_teste = fim - pd.DateOffset(years=anos_teste) + pd.offsets.MonthBegin(0)
        inicio_valid = inicio_teste - pd.DateOffset(years=anos_validacao)
        m_trn = np.asarray(datas < inicio_valid)
        m_val = np.asarray((datas >= inicio_valid) & (datas < inicio_teste))
        m_tst = np.asarray(datas >= inicio_teste)
        return m_trn, m_val, m_tst

    @staticmethod
    def ensure_dir(path: str):
        os.makedirs(path, exist_ok=True)

    @staticmethod
    def save_table_as_png(
        df: pd.DataFrame,
        outfile: str,
        title: Optional[str] = None,
        font_size: int = 9,
        decimals: int = 3
    ):
        """
        Salva DataFrame como figura (PNG), lidando com colunas não numéricas.
        - Colunas numéricas: arredonda p/ 'decimals'
        - Colunas não numéricas: converte para string
        """
        Util.ensure_dir(os.path.dirname(outfile))

        # Formatação segura por coluna
        df_fmt = df.copy()
        for c in df_fmt.columns:
            if is_numeric_dtype(df_fmt[c]):
                df_fmt[c] = pd.to_numeric(df_fmt[c], errors="coerce").round(decimals)
            else:
                df_fmt[c] = df_fmt[c].astype(str)

        # Tabela como lista de listas (strings e números já arredondados)
        cell_text = df_fmt.values.tolist()
        col_labels = list(df_fmt.columns)
        # Se quiser rótulos de linhas, ative a linha abaixo:
        # row_labels = [str(i) for i in df_fmt.index]  # opcional
        row_labels = None

        # Tamanho da figura em função do nº de colunas/linhas
        n_cols = max(1, len(col_labels))
        n_rows = max(1, len(df_fmt))
        fig_w = max(6, 0.45 * n_cols)
        fig_h = max(1.5, 0.35 * n_rows)

        fig, ax = plt.subplots(figsize=(fig_w, fig_h))
        ax.axis("off")
        if title:
            ax.set_title(title, pad=10)

        tbl = ax.table(
            cellText=cell_text,
            colLabels=col_labels,
            rowLabels=row_labels,
            loc="center"
        )
        tbl.auto_set_font_size(False)
        tbl.set_fontsize(font_size)
        tbl.scale(1.0, 1.15)

        plt.tight_layout()
        plt.savefig(outfile, dpi=150, bbox_inches="tight")
        plt.close()


# =========================
# ========= MODELOS =======
# =========================
class ModelosArvore:
    """
    Regressão por horizonte:
      - ponto (média)
      - quantis (q10–q90)
    """
    def __init__(self, cfg: Configuracao):
        self.cfg = cfg
        self.modelos_ponto: List[Any] = []
        self.modelos_q_low: List[Any] = []
        self.modelos_q_high: List[Any] = []

    def _reg_ponto(self):
        if self.cfg.reg_ponto.upper() == "RF":
            return RandomForestRegressor(
                n_estimators=self.cfg.rf_n_estimators,
                max_depth=self.cfg.rf_max_depth,
                min_samples_leaf=self.cfg.rf_min_samples_leaf,
                random_state=42, n_jobs=-1
            )
        return GradientBoostingRegressor(
            n_estimators=self.cfg.gbdt_n_estimators,
            learning_rate=self.cfg.gbdt_lr,
            max_depth=self.cfg.gbdt_max_depth,
            loss="squared_error",
            random_state=42
        )

    def _reg_quantil(self, alpha: float):
        return GradientBoostingRegressor(
            n_estimators=self.cfg.gbdt_n_estimators,
            learning_rate=self.cfg.gbdt_lr,
            max_depth=self.cfg.gbdt_max_depth,
            loss="quantile",
            alpha=alpha,
            random_state=42
        )

    def treinar(self, X_trn: np.ndarray, Y_trn: np.ndarray, pesos: np.ndarray = None):
        H = Y_trn.shape[1]
        ql, qh = self.cfg.quantis
        self.modelos_ponto, self.modelos_q_low, self.modelos_q_high = [], [], []
        for k in range(H):
            yk = Y_trn[:, k]
            reg_p = self._reg_ponto()
            reg_l = self._reg_quantil(ql)
            reg_u = self._reg_quantil(qh)
            reg_p.fit(X_trn, yk, sample_weight=pesos)
            reg_l.fit(X_trn, yk, sample_weight=pesos)
            reg_u.fit(X_trn, yk, sample_weight=pesos)
            self.modelos_ponto.append(reg_p)
            self.modelos_q_low.append(reg_l)
            self.modelos_q_high.append(reg_u)

    def prever(self, X: np.ndarray) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
        H = len(self.modelos_ponto); N = X.shape[0]
        Y_mean = np.zeros((N, H), dtype=float)
        Y_low = np.zeros((N, H), dtype=float)
        Y_high = np.zeros((N, H), dtype=float)
        for k in range(H):
            Y_mean[:, k] = self.modelos_ponto[k].predict(X)
            Y_low[:,  k] = self.modelos_q_low[k].predict(X)
            Y_high[:, k] = self.modelos_q_high[k].predict(X)
        return Y_mean, Y_low, Y_high


class ClassificadorDirecional:
    def __init__(self, cfg: Configuracao):
        self.cfg = cfg
        self.modelo = None

    def _criar(self):
        if self.cfg.clf_tipo.upper() == "RF":
            return RandomForestClassifier(n_estimators=600, max_depth=None, min_samples_leaf=2, random_state=42, n_jobs=-1)
        return GradientBoostingClassifier(n_estimators=600, learning_rate=0.03, max_depth=3, random_state=42)

    def treinar(self, X_trn: np.ndarray, y_dir_trn: np.ndarray, pesos: np.ndarray = None):
        self.modelo = self._criar()
        self.modelo.fit(X_trn, y_dir_trn.astype(int), sample_weight=pesos)

    @staticmethod
    def otimizar_threshold(p_dir_val: np.ndarray, y_dir_val_true: np.ndarray) -> float:
        p = np.asarray(p_dir_val, dtype=float).reshape(-1)
        y = np.asarray(y_dir_val_true, dtype=float).reshape(-1)
        m = min(len(p), len(y))
        if m < 3: return 0.5
        p = p[:m]; y = y[:m]
        mask = np.isfinite(p) & np.isfinite(y)
        p = p[mask]; y = y[mask].astype(int)
        if len(p) < 3 or len(np.unique(y)) < 2: return 0.5
        tp_true = (y[1:] != y[:-1]).astype(int)
        if tp_true.size == 0 or tp_true.sum() == 0: return 0.5
        melhor, f1_best = 0.5, -1.0
        for th in np.linspace(0.1, 0.9, 17):
            dir_pred = (p >= th).astype(int)
            tp_pred = (dir_pred[1:] != dir_pred[:-1]).astype(int)
            m2 = min(len(tp_true), len(tp_pred))
            if m2 == 0: continue
            f = precision_recall_fscore_support(tp_true[-m2:], tp_pred[-m2:], average="binary", zero_division=0)[2]
            if f > f1_best:
                f1_best, melhor = f, float(th)
        return melhor

    def prever_prob(self, X: np.ndarray) -> np.ndarray:
        if self.modelo is None or len(X) == 0: return np.array([])
        return self.modelo.predict_proba(X)[:, 1]


# =========================
# ======= AVALIAÇÃO =======
# =========================
class AvaliacaoGraficos:
    @staticmethod
    def fan_chart_com_faixas_enso(serie_hist: pd.Series,
                                  y_pred_h: np.ndarray,
                                  y_lower_h: np.ndarray = None,
                                  y_upper_h: np.ndarray = None,
                                  titulo: str = "Niño 3.4 — Previsão com Incerteza",
                                  ylabel: str = "Anomalia (°C)",
                                  outfile: str = None,
                                  hist_ultimos: int = 20,
                                  anotar_pontos: bool = True,
                                  bandas_enso: bool = True):
        assert y_pred_h.ndim == 1
        H = len(y_pred_h)
        hist = serie_hist.tail(hist_ultimos)
        freq = (getattr(serie_hist.index, "freqstr", None) or pd.infer_freq(serie_hist.index) or "MS")
        last_ts = serie_hist.index[-1]
        future_idx = pd.date_range(start=last_ts, periods=H+1, freq=freq)[1:]

        if (y_lower_h is None) or (y_upper_h is None):
            half_band = np.full(H, max(0.1, np.nanstd(serie_hist.tail(60))*0.15))
            y_lower_h = y_pred_h - half_band
            y_upper_h = y_pred_h + half_band

        y_all = np.concatenate([hist.values, y_pred_h, y_lower_h, y_upper_h])
        y_min = float(np.nanmin(y_all)); y_max = float(np.nanmax(y_all))
        pad = max(0.2, 0.08 * (y_max - y_min if y_max > y_min else 1.0))
        y_min -= pad; y_max += pad

        plt.figure(figsize=(12, 5.8))
        ax = plt.gca()
        for sp in ["top", "right"]:
            ax.spines[sp].set_visible(False)

        # Bandas ENSO
        handles = []
        if bandas_enso:
            from matplotlib.patches import Patch
            def span(a, b): return max(y_min, a), min(y_max, b)
            a,b = span(-0.5, 0.5)
            if a < b:
                ax.axhspan(a, b, color="#C9CED6", alpha=0.25, zorder=0)
                handles.append(Patch(facecolor="#C9CED6", alpha=0.25, label="Neutro (-0.5 a 0.5)"))
            el_bands = [
                (0.5, 0.9, "#F6B1B1", "El Niño fraco (0.5–0.9)"),
                (1.0, 1.4, "#F18D8D", "El Niño moderado (1.0–1.4)"),
                (1.5, 1.9, "#E85D5D", "El Niño forte (1.5–1.9)"),
                (2.0, y_max, "#CC2E2E", "El Niño muito forte (≥2.0)")
            ]
            for a0,b0,color,label in el_bands:
                a,b = span(a0,b0)
                if a < b:
                    ax.axhspan(a, b, color=color, alpha=0.15, zorder=0)
                    handles.append(Patch(facecolor=color, alpha=0.15, label=label))
            ln_bands = [
                (-0.9, -0.5, "#B7D2F4", "La Niña fraca (-0.9 a -0.5)"),
                (-1.4, -1.0, "#8BB8EF", "La Niña moderada (-1.4 a -1.0)"),
                (-1.9, -1.5, "#5E9EEA", "La Niña forte (-1.9 a -1.5)"),
                (y_min, -2.0, "#2E7BD3", "La Niña muito forte (≤-2.0)")
            ]
            for a0,b0,color,label in ln_bands:
                a,b = span(a0,b0)
                if a < b:
                    ax.axhspan(a, b, color=color, alpha=0.15, zorder=0)
                    handles.append(Patch(facecolor=color, alpha=0.15, label=label))

        # Histórico e previsão com incerteza
        ax.plot(hist.index, hist.values, lw=2.0, label="Histórico", color="#444444")
        ax.fill_between(future_idx, y_lower_h, y_upper_h, alpha=0.25, label="Incerteza (q10–q90)")
        ax.plot(future_idx, y_pred_h, lw=2.4, marker="o", ms=5.2, label="Previsão")

        ax.axvline(hist.index[-1], linestyle=":", alpha=0.7, color="#666666")
        ax.text(hist.index[-1], y_max - 0.02*(y_max - y_min), "T0", ha="right", va="top", fontsize=8, color="#666666")

        if anotar_pontos:
            for x, y in zip(future_idx, y_pred_h):
                ax.text(x, y + 0.02*(y_max - y_min), f"{y:.2f}",
                        ha="center", va="bottom", fontsize=8, alpha=0.88,
                        path_effects=[pe.withStroke(linewidth=2.2, foreground="white")])

        ax.set_title(titulo); ax.set_ylabel(ylabel); ax.set_ylim(y_min, y_max)
        ax.grid(True, alpha=0.25, linestyle="--")

        # Legenda combinada (faixas ENSO + séries)
        h_lines, l_lines = ax.get_legend_handles_labels()
        visto = set(l_lines)
        for h in handles:
            if h.get_label() not in visto:
                h_lines.append(h); l_lines.append(h.get_label()); visto.add(h.get_label())
        ax.legend(h_lines, l_lines, frameon=False, ncol=2, fontsize=9, loc="upper left")

        plt.tight_layout()
        if outfile:
            plt.savefig(outfile, dpi=150); plt.close()
        else:
            plt.show()

    @staticmethod
    def metricas_por_horizonte(Y_true: np.ndarray, Y_pred: np.ndarray, y_base: np.ndarray) -> pd.DataFrame:
        N, H = Y_true.shape
        linhas = []
        for k in range(H):
            yt = Y_true[:, k]; yp = Y_pred[:, k]
            res = yp - yt
            mae = float(np.mean(np.abs(res)))
            rmse = float(np.sqrt(np.mean(res*res)))
            bias = float(np.mean(res))
            corr = float(np.corrcoef(yt, yp)[0, 1]) if (np.std(yt)>0 and np.std(yp)>0) else np.nan
            s_true = np.sign(yt - y_base)
            s_pred = np.sign(yp - y_base)
            mask = (s_true != 0)
            dir_acc = float((s_true[mask] == s_pred[mask]).mean()) if mask.any() else np.nan
            linhas.append({"h": k+1, "N": int(N), "MAE": mae, "RMSE": rmse, "Bias": bias, "Corr": corr, "DirAcc": dir_acc})
        return pd.DataFrame(linhas)

    @staticmethod
    def metricas_estendidas(Y_true: np.ndarray, Y_pred: np.ndarray, y_base: np.ndarray,
                            Y_low: np.ndarray = None, Y_high: np.ndarray = None,
                            set_name: str = "TEST",
                            tolerancias: Tuple[float, ...] = (0.2, 0.3, 0.5)) -> pd.DataFrame:
        N, H = Y_true.shape
        rows = []
        for k in range(H):
            yt = Y_true[:, k].astype(float)
            yp = Y_pred[:, k].astype(float)
            base = y_base.astype(float)
            err = yp - yt
            mae = float(np.mean(np.abs(err)))
            rmse = float(np.sqrt(np.mean(err * err)))
            bias = float(np.mean(err))
            corr = float(np.corrcoef(yt, yp)[0, 1]) if (np.std(yt)>0 and np.std(yp)>0) else np.nan
            smape = float(100.0 * np.mean(2.0*np.abs(err)/(np.abs(yt)+np.abs(yp)+1e-12)))

            dir_true = np.sign(yt - base)
            dir_pred = np.sign(yp - base)
            mask = (dir_true != 0)
            dir_acc = float((dir_true[mask] == dir_pred[mask]).mean()) if mask.any() else np.nan

            ybin = (dir_true > 0).astype(int)[mask]
            pbin = (dir_pred > 0).astype(int)[mask]
            if len(ybin) > 0:
                tp = int(np.sum((pbin == 1) & (ybin == 1)))
                fp = int(np.sum((pbin == 1) & (ybin == 0)))
                fn = int(np.sum((pbin == 0) & (ybin == 1)))
                prec = float(tp/(tp+fp)) if (tp+fp)>0 else np.nan
                rec  = float(tp/(tp+fn)) if (tp+fn)>0 else np.nan
                f1   = float(2*prec*rec/(prec+rec)) if (np.isfinite(prec) and np.isfinite(rec) and (prec+rec)>0) else np.nan
            else:
                prec = rec = f1 = np.nan

            hits = {f"Hit@{tol:.1f}C": float(np.mean(np.abs(err) <= tol)) for tol in tolerancias}

            pi_cov = np.nan; pi_w = np.nan
            if Y_low is not None and Y_high is not None:
                yl = Y_low[:, k].astype(float); yh = Y_high[:, k].astype(float)
                pi_cov = float(np.mean((yt >= yl) & (yt <= yh)))
                pi_w = float(np.mean(yh - yl))

            row = {"set": set_name, "h": int(k+1), "N": int(N), "MAE": mae, "RMSE": rmse,
                   "Bias": bias, "Corr": corr, "DirAcc": dir_acc, "DirPrec": prec, "DirRec": rec,
                   "DirF1": f1, "sMAPE_%": smape, "PI_coverage": pi_cov, "PI_width": pi_w}
            row.update(hits)
            rows.append(row)
        return pd.DataFrame(rows)

    @staticmethod
    def plot_metricas_vs_h(df_ext: pd.DataFrame, outdir: str, prefix: str = "TEST"):
        Util.ensure_dir(outdir)
        d = df_ext[df_ext["set"] == prefix].sort_values("h")

        # Erro
        plt.figure(figsize=(7, 4))
        plt.plot(d["h"], d["MAE"], marker="o", label="MAE")
        plt.plot(d["h"], d["RMSE"], marker="o", label="RMSE")
        plt.xlabel("Horizonte (mês)"); plt.ylabel("Erro")
        plt.title(f"{prefix}: Erro por horizonte")
        plt.grid(True, alpha=0.25, linestyle="--"); plt.legend(frameon=False)
        plt.tight_layout(); plt.savefig(os.path.join(outdir, f"{prefix.lower()}_erro_vs_h.png"), dpi=150); plt.close()

        # Direção
        plt.figure(figsize=(7, 4))
        plt.plot(d["h"], d["DirAcc"], marker="o", label="DirAcc")
        if "DirF1" in d.columns:
            plt.plot(d["h"], d["DirF1"], marker="o", label="DirF1")
        plt.ylim(0, 1); plt.xlabel("Horizonte (mês)"); plt.ylabel("Score")
        plt.title(f"{prefix}: Direção por horizonte")
        plt.grid(True, alpha=0.25, linestyle="--"); plt.legend(frameon=False)
        plt.tight_layout(); plt.savefig(os.path.join(outdir, f"{prefix.lower()}_direcao_vs_h.png"), dpi=150); plt.close()

        # Hit@tol
        tol_cols = [c for c in d.columns if c.startswith("Hit@")]
        if tol_cols:
            plt.figure(figsize=(7, 4))
            for c in tol_cols:
                plt.plot(d["h"], d[c], marker="o", label=c)
            plt.ylim(0, 1); plt.xlabel("Horizonte (mês)"); plt.ylabel("Proporção")
            plt.title(f"{prefix}: Acurácia absoluta por tolerância")
            plt.grid(True, alpha=0.25, linestyle="--"); plt.legend(frameon=False, ncol=min(3, len(tol_cols)))
            plt.tightLayout = plt.tight_layout; plt.tight_layout()
            plt.savefig(os.path.join(outdir, f"{prefix.lower()}_hit_rates_vs_h.png"), dpi=150); plt.close()

        # Cobertura PI
        if "PI_coverage" in d.columns:
            plt.figure(figsize=(7, 4))
            plt.plot(d["h"], d["PI_coverage"], marker="o", label="Cobertura q10–q90")
            plt.axhline(0.80, ls="--", alpha=0.5)
            plt.ylim(0, 1); plt.xlabel("Horizonte (mês)"); plt.ylabel("Proporção")
            plt.title(f"{prefix}: Cobertura do intervalo preditivo")
            plt.grid(True, alpha=0.25, linestyle="--"); plt.legend(frameon=False)
            plt.tight_layout(); plt.savefig(os.path.join(outdir, f"{prefix.lower()}_coverage_vs_h.png"), dpi=150); plt.close()

    @staticmethod
    def boxplot_erros_por_h(Y_true: np.ndarray, Y_pred: np.ndarray, outdir: str, prefix: str = "TEST"):
        Util.ensure_dir(outdir)
        H = Y_true.shape[1]
        erros = [(Y_pred[:, k] - Y_true[:, k]).astype(float) for k in range(H)]
        labels = [f"h{k+1}" for k in range(H)]
        plt.figure(figsize=(max(6, 1.1*H), 4))
        try:
            plt.boxplot(erros, tick_labels=labels, showfliers=False)  # mpl >=3.9
        except TypeError:
            plt.boxplot(erros, labels=labels, showfliers=False)        # fallback
        plt.axhline(0, ls="--", alpha=0.6)
        plt.xlabel("Horizonte"); plt.ylabel("Erro (prev − verdadeiro)")
        plt.title(f"{prefix}: distribuição de erros por horizonte")
        plt.tight_layout(); plt.savefig(os.path.join(outdir, f"{prefix.lower()}_boxplot_erros.png"), dpi=150); plt.close()

    @staticmethod
    def plot_dir_suite(y_true_bin: np.ndarray, p_pred: np.ndarray, outdir: str, titulo_prefixo: str = ""):
        Util.ensure_dir(outdir)
        y = y_true_bin.reshape(-1).astype(int)
        p = p_pred.reshape(-1).astype(float)
        yhat = (p >= 0.5).astype(int)

        cm = confusion_matrix(y, yhat, labels=[0,1])
        plt.figure(figsize=(4.8,4.2)); plt.imshow(cm, cmap="Blues")
        for (i,j), v in np.ndenumerate(cm):
            plt.text(j, i, str(v), ha="center", va="center")
        plt.xticks([0,1], ["<=0", ">0"]); plt.xlabel("Previsto")
        plt.yticks([0,1], ["<=0", ">0"]); plt.ylabel("Verdadeiro")
        plt.title(f"{titulo_prefixo} Matriz de confusão (t+1)")
        plt.tight_layout(); plt.savefig(os.path.join(outdir, "dir_confusion_matrix.png"), dpi=150); plt.close()

        try:
            fpr, tpr, _ = roc_curve(y, p); auc = roc_auc_score(y, p)
            plt.figure(figsize=(4.8,4.2)); plt.plot(fpr, tpr, label=f"AUC={auc:.3f}")
            plt.plot([0,1],[0,1], "--")
            plt.xlabel("FPR"); plt.ylabel("TPR"); plt.title(f"{titulo_prefixo} ROC direção (t+1)")
            plt.legend(frameon=False); plt.tight_layout()
            plt.savefig(os.path.join(outdir, "dir_roc.png"), dpi=150); plt.close()
        except Exception:
            pass

        if calibration_curve is not None:
            try:
                n_bins = max(5, min(10, len(y)//5))
                prob_true, prob_pred = calibration_curve(y, p, n_bins=n_bins, strategy="quantile")
                plt.figure(figsize=(4.8,4.2)); plt.plot(prob_pred, prob_true, marker="o"); plt.plot([0,1],[0,1], "--")
                plt.xlabel("p previsto"); plt.ylabel("freq. observada"); plt.title(f"{titulo_prefixo} Calibração (t+1)")
                plt.tight_layout(); plt.savefig(os.path.join(outdir, "dir_calibration.png"), dpi=150); plt.close()
            except Exception:
                pass

    @staticmethod
    def backtests_h_final(serie: pd.Series, datas_inicio: pd.DatetimeIndex, Y_true: np.ndarray, Y_pred: np.ndarray,
                          outdir: str, top_n: int = 5, hist_ultimos: int = 20, horizonte: int = 6, titulo_prefixo: str = ""):
        Util.ensure_dir(outdir)
        if Y_true.shape[0] == 0: return
        h_idx = horizonte - 1
        erros = np.abs(Y_true[:, h_idx] - Y_pred[:, h_idx])
        order = np.argsort(erros)
        melhores_idx = order[:min(top_n, len(order))]
        piores_idx = order[::-1][:min(top_n, len(order))]

        def _plot_case(ix: int, tag: str, rank: int):
            t0 = datas_inicio[ix]
            hist = serie[serie.index <= t0].tail(hist_ultimos)
            freq = (getattr(serie.index, "freqstr", None) or pd.infer_freq(serie.index) or "MS")
            future_idx = pd.date_range(start=t0, periods=horizonte+1, freq=freq)[1:]
            yt = Y_true[ix, :]; yp = Y_pred[ix, :]
            err_h = float(yt[h_idx] - yp[h_idx])

            plt.figure(figsize=(11, 4.6))
            plt.plot(hist.index, hist.values, lw=2, label="Histórico")
            plt.plot(future_idx, yt, lw=2, label=f"Verdadeiro (1..{horizonte})")
            plt.plot(future_idx, yp, lw=2, marker="o", ms=4, label=f"Previsto (1..{horizonte})")
            plt.axvline(t0, linestyle=":", alpha=0.6)
            plt.title(f"{titulo_prefixo} {tag} #{rank} — t0={t0.date()} | |err t+{horizonte}|={abs(err_h):.3f} "
                      f"(true={yt[h_idx]:.2f}, pred={yp[h_idx]:.2f})")
            plt.ylabel("Anomalia (°C)")
            plt.grid(True, alpha=0.25, linestyle="--"); plt.legend(frameon=False); plt.tight_layout()
            fname = os.path.join(outdir, f"{tag.lower()}_{rank:02d}_t0_{t0.date()}_t{horizonte}.png")
            plt.savefig(fname, dpi=150); plt.close()

        for r, ix in enumerate(melhores_idx, start=1): _plot_case(ix, "MELHOR", r)
        for r, ix in enumerate(piores_idx,  start=1): _plot_case(ix, "PIOR",   r)


# =========================
# ======== PIPELINE =======
# =========================
class PipelineENSO:
    def __init__(self, cfg: Configuracao):
        self.cfg = cfg
        Util.ensure_dir(cfg.pasta_saidas)

    # caminhos modelos
    def _dir_modelo_m(self, m: int) -> str:
        d = os.path.join(self.cfg.pasta_modelos_root, self.cfg.indice_nome, f"m{m}")
        Util.ensure_dir(d)
        return d

    def _bundle_paths(self, m: int) -> Dict[str, str]:
        d = self._dir_modelo_m(m)
        return {
            "modelos_arvore": os.path.join(d, "reg_arvores_quantis.joblib"),
            "clf_dir":        os.path.join(d, "clf_dir.joblib"),
            "meta":           os.path.join(d, "meta.json"),
        }

    def salvar_modelos(self, m: int, modelos: ModelosArvore, clf: Optional[ClassificadorDirecional], meta: dict):
        paths = self._bundle_paths(m)
        dump(modelos, paths["modelos_arvore"])
        if clf is not None:
            dump(clf, paths["clf_dir"])
        try:
            import json
            with open(paths["meta"], "w", encoding="utf-8") as f:
                json.dump(meta, f, ensure_ascii=False, indent=2)
        except Exception:
            pass

    def carregar_modelos(self, m: int) -> Tuple[Optional[ModelosArvore], Optional[ClassificadorDirecional], dict]:
        paths = self._bundle_paths(m)
        modelos = None; clf = None; meta = {}
        try:
            if os.path.exists(paths["modelos_arvore"]):
                modelos = load(paths["modelos_arvore"])
            if os.path.exists(paths["clf_dir"]):
                clf = load(paths["clf_dir"])
            if os.path.exists(paths["meta"]):
                import json
                with open(paths["meta"], "r", encoding="utf-8") as f:
                    meta = json.load(f)
        except Exception:
            modelos = None; clf = None; meta = {}
        return modelos, clf, meta

    def rodar(self, m_forcado: Optional[int] = None) -> Dict[str, Any]:
        # Série
        serie = LeitorSerie.ler_serie_csv(self.cfg.caminho_csv, self.cfg.coluna_data, self.cfg.coluna_valor)

        # τ e embedding
        tau, im = InfoMutua.otimizar_tau_por_MI(serie, self.cfg)
        m = m_forcado if m_forcado is not None else self.cfg.embedding_m_fixo
        X_embed, datas_embed = EngenheiroAtributos.construir_embedding(serie, tau=tau, m=m)

        # Features + RQA
        df_feat = EngenheiroAtributos.features_basicas(serie)
        df_rqa = RQA.rolling(serie, self.cfg) if self.cfg.rqa_habilitar else pd.DataFrame(index=serie.index)
        feats = df_feat.join(df_rqa, how="left") if not df_rqa.empty else df_feat.copy()
        feats = feats.reindex(datas_embed).dropna()
        n = min(X_embed.shape[0], feats.shape[0])
        X_embed = X_embed[-n:]; feats = feats.iloc[-n:]; datas_embed = datas_embed[-n:]
        y_alinhado = serie.loc[datas_embed].values.astype(float)
        X_full = np.hstack([X_embed, feats.values])

        # Supervisionado
        X_all, Y_all = Util.criar_supervisionado(X_full, y_alinhado, horizonte=self.cfg.horizonte)
        datas_alvo = datas_embed[:len(X_all)]

        # Direção t+1
        y_next1 = np.array([y_alinhado[i+1] for i in range(len(y_alinhado)-self.cfg.horizonte)])
        y_curr  = y_alinhado[:len(y_next1)]
        y_dir_all = (y_next1 - y_curr > 0).astype(int)[:len(X_all)].reshape(-1)

        # Splits
        m_trn, m_val, m_tst = Util.dividir_treino_validacao_teste(datas_alvo, self.cfg.anos_validacao, self.cfg.anos_teste)
        X_trn, Y_trn = X_all[m_trn], Y_all[m_trn]
        X_val, Y_val = X_all[m_val], Y_all[m_val]
        X_tst, Y_tst = X_all[m_tst], Y_all[m_tst]
        datas_val = datas_alvo[m_val]; datas_tst = datas_alvo[m_tst]
        y_dir_trn = y_dir_all[m_trn]; y_dir_val = y_dir_all[m_val]; y_dir_tst = y_dir_all[m_tst]

        # Pesos por turning points
        tp_flags = Util.marcar_pontos_mudanca(serie, janela=self.cfg.tp_window).reindex(datas_alvo).fillna(0).values.astype(float)
        w_trn = (1.0 + self.cfg.tp_gamma * tp_flags)[m_trn]

        # Treinar ou carregar
        modelos: Optional[ModelosArvore] = None
        clf: Optional[ClassificadorDirecional] = None
        meta = {"indice": self.cfg.indice_nome, "m": m, "tau": int(tau), "horizonte": int(self.cfg.horizonte)}

        if not self.cfg.TREINAR_IA:
            modelos, clf, meta_loaded = self.carregar_modelos(m)
            if modelos is not None:
                print(f"[INFO] Modelos carregados do cache para m={m}.")
                meta.update(meta_loaded or {})
            else:
                print(f"[AVISO] Cache não encontrado para m={m}. Treinando agora...")

        if modelos is None:
            modelos = ModelosArvore(self.cfg)
            modelos.treinar(X_trn, Y_trn, pesos=w_trn)
            clf = ClassificadorDirecional(self.cfg)
            clf.treinar(X_trn, y_dir_trn, pesos=w_trn)
            self.salvar_modelos(m, modelos, clf, meta)
            print(f"[OK] Modelos treinados e salvos para m={m}.")

        # Predições
        Y_pred_val, Y_low_val, Y_high_val = modelos.prever(X_val)
        Y_pred_tst, Y_low_tst, Y_high_tst = modelos.prever(X_tst)

        # Direção
        if clf is None:
            clf = ClassificadorDirecional(self.cfg)
            clf.treinar(X_trn, y_dir_trn, pesos=w_trn)
        p_dir_val = clf.prever_prob(X_val)
        p_dir_tst = clf.prever_prob(X_tst)

        # Métricas rápidas
        mae = mean_absolute_error(Y_tst.reshape(-1), Y_pred_tst.reshape(-1)) if len(Y_tst) else np.nan
        rmse = Util.rmse(Y_tst.reshape(-1), Y_pred_tst.reshape(-1)) if len(Y_tst) else np.nan
        print(f"[TEST] Árvores | τ={tau}, m={m} | MAE={mae:.3f}, RMSE={rmse:.3f}")

        th_otimo = ClassificadorDirecional.otimizar_threshold(p_dir_val, y_dir_val) if len(p_dir_val) else 0.5
        if len(p_dir_tst) >= 2:
            dir_pred_tst = (p_dir_tst >= th_otimo).astype(int)
            tp_true = (y_dir_tst[1:] != y_dir_tst[:-1]).astype(int)
            tp_pred = (dir_pred_tst[1:] != dir_pred_tst[:-1]).astype(int)
            mlen = min(len(tp_true), len(tp_pred))
            if mlen > 0:
                p_, r_, f_ = precision_recall_fscore_support(tp_true[-mlen:], tp_pred[-mlen:], average="binary", zero_division=0)[:3]
                print(f"[TEST] Turning-Point F1={f_:.3f} (P={p_:.3f}, R={r_:.3f}) | th*={th_otimo:.2f}")

        # Diagnóstico IM
        xs = np.arange(1, len(im)+1)
        wl = self.cfg.im_savgol_window if self.cfg.im_savgol_window % 2 else self.cfg.im_savgol_window+1
        wl = min(wl, len(im)-(1-len(im)%2)) if len(im) >= 5 else max(3, len(im)//2*2+1)
        im_suav = savgol_filter(im, window_length=max(3, wl), polyorder=min(self.cfg.im_savgol_poly, 3)) if len(im) >= 5 else im
        plt.figure(); plt.plot(xs, im, label="IM bruta"); plt.plot(xs, im_suav, "--", label="IM suavizada")
        plt.axvline(tau, linestyle=":", label=f"τ={tau}")
        plt.xlabel("τ (meses)"); plt.ylabel("Informação Mútua"); plt.title("Informação Mútua por atraso")
        plt.legend(); plt.tight_layout()
        plt.savefig(os.path.join(self.cfg.pasta_saidas, f"diagnostico_IM_m{m}.png"), dpi=150); plt.close()

        return {
            "serie": serie, "tau": tau, "im": im, "m": m,
            "X_full": X_full, "datas_val": datas_val, "datas_tst": datas_tst,
            "Y_val": Y_val, "Y_pred_val": Y_pred_val, "Y_low_val": Y_low_val, "Y_high_val": Y_high_val,
            "Y_tst": Y_tst, "Y_pred_tst": Y_pred_tst, "Y_low_tst": Y_low_tst, "Y_high_tst": Y_high_tst,
            "p_dir_val": p_dir_val, "y_dir_val_true": y_dir_val,
            "p_dir_tst": p_dir_tst, "y_dir_tst_true": y_dir_tst,
            "th_otimo": th_otimo, "modelos": modelos, "clf": clf
        }


# =========================
# =========== MAIN ========
# =========================
if __name__ == "__main__":
    CFG = Configuracao(
        TREINAR_IA=False,          # coloque False para usar apenas modelos salvos
        embedding_m_fixo=3
    )

    Util.ensure_dir(CFG.pasta_saidas)

    # ========= m base =========
    pipe_base = PipelineENSO(CFG)
    res = pipe_base.rodar(m_forcado=CFG.embedding_m_fixo)

    serie = res["serie"]
    X_full = res["X_full"]
    modelos: ModelosArvore = res["modelos"]

    # Último vetor de features para prever T0→T0+H
    X_ult = X_full[-1:].astype(float)
    Y_mu_ult, Y_lo_ult, Y_hi_ult = modelos.prever(X_ult)
    y_pred_h = Y_mu_ult.flatten()
    y_low_h  = Y_lo_ult.flatten()
    y_high_h = Y_hi_ult.flatten()

    # Fan chart completo (com faixas ENSO, q10–q90 e números nos pontos)
    AvaliacaoGraficos.fan_chart_com_faixas_enso(
        serie_hist=serie,
        y_pred_h=y_pred_h, y_lower_h=y_low_h, y_upper_h=y_high_h,
        titulo=f"Niño 3.4 — Próximos {CFG.horizonte} passos (m={res['m']}, τ={res['tau']})",
        ylabel="Anomalia (°C)",
        outfile=os.path.join(CFG.pasta_saidas, "forecast_fan_arvores.png"),
        hist_ultimos=20, anotar_pontos=True, bandas_enso=True
    )

    # ========= Métricas + TABELA COMO FIGURA =========
    datas_tst = res["datas_tst"]; datas_val = res["datas_val"]
    Y_tst, Y_pred_tst = res["Y_tst"], res["Y_pred_tst"]
    Y_val, Y_pred_val = res["Y_val"], res["Y_pred_val"]
    y_base_val  = serie.reindex(datas_val).values[:len(Y_val)] if len(datas_val) else np.array([])
    y_base_test = serie.reindex(datas_tst).values[:len(Y_tst)] if len(datas_tst) else np.array([])

    df_val_ext = AvaliacaoGraficos.metricas_estendidas(
        Y_true=Y_val, Y_pred=Y_pred_val, y_base=y_base_val,
        Y_low=res["Y_low_val"], Y_high=res["Y_high_val"], set_name="VAL"
    ) if len(Y_val) else pd.DataFrame()

    df_test_ext = AvaliacaoGraficos.metricas_estendidas(
        Y_true=Y_tst, Y_pred=Y_pred_tst, y_base=y_base_test,
        Y_low=res["Y_low_tst"], Y_high=res["Y_high_tst"], set_name="TEST"
    ) if len(Y_tst) else pd.DataFrame()

    if not df_val_ext.empty:
        df_val_ext.to_csv(os.path.join(CFG.pasta_saidas, "metrics_ext_por_horizonte_VAL.csv"), index=False)
        Util.save_table_as_png(df_val_ext.round(3), os.path.join(CFG.pasta_saidas, "metrics_ext_por_horizonte_VAL.png"),
                               title="Métricas Estendidas por Horizonte — VAL")
    if not df_test_ext.empty:
        df_test_ext.to_csv(os.path.join(CFG.pasta_saidas, "metrics_ext_por_horizonte_TEST.csv"), index=False)
        Util.save_table_as_png(df_test_ext.round(3), os.path.join(CFG.pasta_saidas, "metrics_ext_por_horizonte_TEST.png"),
                               title="Métricas Estendidas por Horizonte — TEST")

    if not df_test_ext.empty:
        AvaliacaoGraficos.plot_metricas_vs_h(df_test_ext, CFG.pasta_saidas, prefix="TEST")
        AvaliacaoGraficos.boxplot_erros_por_h(res["Y_tst"], res["Y_pred_tst"], CFG.pasta_saidas, prefix="TEST")

    # ========= Suite de direção =========
    if len(res["p_dir_tst"]):
        AvaliacaoGraficos.plot_dir_suite(res["y_dir_tst_true"], res["p_dir_tst"], CFG.pasta_saidas, "Teste —")

    # ========= Backtests (passo final) =========
    if len(res["Y_val"]) and len(res["Y_tst"]):
        Y_true_all = np.vstack([res["Y_val"], res["Y_tst"]])
        Y_pred_all = np.vstack([res["Y_pred_val"], res["Y_pred_tst"]])
        datas_all = pd.DatetimeIndex(list(res["datas_val"]) + list(res["datas_tst"]))
    elif len(res["Y_tst"]):
        Y_true_all = res["Y_tst"]; Y_pred_all = res["Y_pred_tst"]; datas_all = res["datas_tst"]
    else:
        Y_true_all = res["Y_val"]; Y_pred_all = res["Y_pred_val"]; datas_all = res["datas_val"]

    AvaliacaoGraficos.backtests_h_final(
        serie=serie, datas_inicio=datas_all, Y_true=Y_true_all, Y_pred=Y_pred_all,
        outdir=os.path.join(CFG.pasta_saidas, "backtests"),
        top_n=5, hist_ultimos=20, horizonte=CFG.horizonte, titulo_prefixo="Pipeline"
    )

    # ========= Comparativo m2/m3/m4 (ponto) =========
    ms_desejados = [2, 3, 4]
    preds_por_m: Dict[int, np.ndarray] = {}

    def _reconstroi_Xult_para_m(serie_local: pd.Series, tau_k: int, m_k: int) -> np.ndarray:
        X_embed_k, datas_embed_k = EngenheiroAtributos.construir_embedding(serie_local, tau=tau_k, m=m_k)
        df_feat_k = EngenheiroAtributos.features_basicas(serie_local)
        df_rqa_k = RQA.rolling(serie_local, CFG) if CFG.rqa_habilitar else pd.DataFrame(index=serie_local.index)
        feats_k = df_feat_k.join(df_rqa_k, how="left") if not df_rqa_k.empty else df_feat_k.copy()
        feats_k = feats_k.reindex(datas_embed_k).dropna()
        n_k = min(X_embed_k.shape[0], feats_k.shape[0])
        X_embed_k = X_embed_k[-n_k:]; feats_k = feats_k.iloc[-n_k:]
        X_full_k = np.hstack([X_embed_k, feats_k.values])
        return X_full_k[-1:].astype(float)

    for m_k in ms_desejados:
        cfg_k = replace(CFG, embedding_m_fixo=m_k)
        pipe_k = PipelineENSO(cfg_k)
        res_k = pipe_k.rodar(m_forcado=m_k)
        X_ult_k = _reconstroi_Xult_para_m(serie, res_k["tau"], m_k)
        modelos_k: ModelosArvore = res_k["modelos"]
        y_mu_k, _, _ = modelos_k.prever(X_ult_k)
        preds_por_m[m_k] = y_mu_k.flatten()

    # Figura comparativa (m2, m3, m4) — série pontual
    def _comparativo_m(serie_hist: pd.Series, preds_por_m: Dict[int, np.ndarray], outfile: str, hist_ultimos: int = 20):
        hist = serie_hist.tail(hist_ultimos)
        H = len(next(iter(preds_por_m.values())))
        freq = (getattr(serie_hist.index, "freqstr", None) or pd.infer_freq(serie_hist.index) or "MS")
        future_idx = pd.date_range(start=serie_hist.index[-1], periods=H+1, freq=freq)[1:]

        y_all = [hist.values] + [preds_por_m[m] for m in preds_por_m]
        y_all = np.concatenate(y_all)
        y_min = float(np.nanmin(y_all)); y_max = float(np.nanmax(y_all))
        pad = max(0.2, 0.08 * (y_max - y_min if y_max > y_min else 1.0))
        y_min -= pad; y_max += pad

        plt.figure(figsize=(12.8, 6.6))
        ax = plt.gca()
        ax.set_facecolor("#FBFBFB")
        for sp in ["top","right"]: ax.spines[sp].set_visible(False)

        # faixas ENSO
        def span(a,b): return max(y_min,a), min(y_max,b)
        a,b = span(-0.5,0.5)
        if a<b: ax.axhspan(a,b,color="#C9CED6",alpha=0.25,zorder=0)
        for a0,b0,color in [(0.5,0.9,"#F6B1B1"),(1.0,1.4,"#F18D8D"),(1.5,1.9,"#E85D5D"),(2.0,y_max,"#CC2E2E")]:
            a,b=span(a0,b0); 
            if a<b: ax.axhspan(a,b,color=color,alpha=0.15,zorder=0)
        for a0,b0,color in [(-0.9,-0.5,"#B7D2F4"),(-1.4,-1.0,"#8BB8EF"),(-1.9,-1.5,"#5E9EEA"),(y_min,-2.0,"#2E7BD3")]:
            a,b=span(a0,b0); 
            if a<b: ax.axhspan(a,b,color=color,alpha=0.15,zorder=0)

        ax.plot(hist.index, hist.values, lw=2.2, color="#3F3F3F", label="Histórico", zorder=1)

        cores = {2: "#4E79A7", 3: "#E15759", 4: "#59A14F"}
        for m in sorted(preds_por_m.keys()):
            y = preds_por_m[m]
            cor = cores.get(m, None)
            ax.plot(future_idx, y, linestyle=(0,(3,2)), linewidth=2.0, alpha=0.9, color=cor, zorder=2, label=f"m={m}")
            ax.scatter(future_idx, y, s=58, marker="o", facecolor=cor, edgecolor="black", linewidth=1.0, alpha=0.95, zorder=3)
            # valores nos pontos
            dy = 0.02*(y_max - y_min)
            for xi, yi in zip(future_idx, y):
                ax.text(xi, yi + dy, f"{yi:.2f}", ha="center", va="bottom", fontsize=8,
                        path_effects=[pe.withStroke(linewidth=2.2, foreground="white")])

        ax.axvline(hist.index[-1], linestyle=":", alpha=0.8, color="#666666", zorder=1)
        ax.text(hist.index[-1], y_max - 0.02*(y_max - y_min), "T0", ha="right", va="top", fontsize=8, color="#666666")
        ax.set_title(f"Niño 3.4 — Próximos {CFG.horizonte} passos (m=2,3,4)")
        ax.set_ylabel("Anomalia (°C)")
        ax.set_ylim(y_min, y_max)
        ax.grid(True, alpha=0.28, linestyle="--")
        ax.legend(frameon=False, ncol=3, fontsize=9, loc="upper left")
        plt.tight_layout(); plt.savefig(outfile, dpi=150); plt.close()

    _comparativo_m(serie, preds_por_m, os.path.join(CFG.pasta_saidas, "forecast_comparativo_m2_m3_m4.png"))

    # A coluna 'ref_month' traz os meses alvo, calculados a partir do último índice da série,
    # respeitando a frequência mensal detectada.
    # === CSV consolidado com meses de referência (YYYY-MM-DD) para t+1..t+12 ===
    H = CFG.horizonte
    # preserva a frequência mensal (MS); se não encontrar, força "MS"
    freq = (getattr(serie.index, "freqstr", None) or pd.infer_freq(serie.index) or "MS")
    last_ts = serie.index[-1]
    future_idx = pd.date_range(start=last_ts, periods=H+1, freq=freq)[1:]

    # garante as chaves (se algum m não existir por qualquer motivo)
    m2 = preds_por_m.get(2, np.full(H, np.nan))
    m3 = preds_por_m.get(3, np.full(H, np.nan))
    m4 = preds_por_m.get(4, np.full(H, np.nan))

    # q10 e q90: usamos os intervalos do modelo base (m = CFG.embedding_m_fixo)
    # y_low_h  e y_high_h já foram obtidos acima a partir de Y_lo_ult / Y_hi_ult
    q10 = y_low_h
    q90 = y_high_h

    df_forecast = pd.DataFrame({
        "ref_month": future_idx.strftime("%Y-%m-%d"),  # YYYY-MM-DD
        "t_plus":    np.arange(1, H+1, dtype=int),
        "m2":        m2,
        "m3":        m3,
        "m4":        m4,
        "q10":       q10,
        "q90":       q90,
    })

    outfile_csv = os.path.join(CFG.pasta_saidas, "forecast_nina34_anom_m2_m3_m4.csv")
    df_forecast.to_csv(outfile_csv, index=False)
    print(f"[OK] CSV salvo: {outfile_csv}")

