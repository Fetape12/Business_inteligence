# -*- coding: utf-8 -*-
"""
Previsão ENSO (Niño 3.4) — Pipeline limpo + Otimizador opcional

Metodologia preservada:
  MI -> τ, embedding (m), features endógenas + sazonalidade,
  RQA deslizante, árvores (GBDT/RF) p/ ponto e quantis (q10–q90),
  classificador direcional (t+1) com pesos e threshold otimizado,
  métricas por horizonte, fan chart com faixas ENSO e backtests (t+6).

Novidades/correções:
  - Otimizador de hiperparâmetros (busca aleatória temporalmente correta)
    com flags para ligar/desligar e granularidade por grupos.
  - Blindagem contra combinações inviáveis na RQA: força (m, τ) a caberem na janela.
  - Alinhamento robusto: remove colunas 100% NaN, fallback para features básicas,
    checagens de n > 0 (evita slicing [-0:]).
  - Execução "silenciosa" durante a busca (sem salvar artefatos).
  - Rodada final com salvamento completo.

Saídas: pasta "saida_ia_terr/"
Requisitos: numpy, pandas, matplotlib, scikit-learn, scipy
"""

# =========================
# ====== CONFIGURAÇÃO =====
# =========================
from dataclasses import dataclass, field
import dataclasses
from typing import Optional, Tuple, List, Dict, Any
import os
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


@dataclass
class Configuracao:
    """Parâmetros globais do experimento."""
    # ---- Dados ----
    caminho_csv: str = r"C:\Users\FelipeTartaroPereira\Documents\LIPE\SIMILARIDADE_CLIMATICA\in\psl.noaa.gov_data_correlation_nina34.anom.csv"
    coluna_data: Optional[str] = None
    coluna_valor: Optional[str] = None

    # ---- MI/Embedding ----
    max_lag_tau: int = 24
    embedding_m_fixo: int = 3
    im_nbins: int = 32
    im_savgol_window: int = 7
    im_savgol_poly: int = 2
    im_min_prominence: float = 0.02

    # ---- RQA janela móvel ----
    rqa_habilitar: bool = True
    rqa_window: int = 36
    rqa_step: int = 1
    rqa_epsilon_quantile: float = 0.1
    rqa_lmin: int = 2
    rqa_vmin: int = 2
    rqa_embed_m: int = 3
    rqa_tau: int = 1
    rqa_usar_tau_da_mi: bool = True          # usa τ da MI dentro do RQA
    rqa_usar_m_do_embedding: bool = True     # usa m do embedding dentro do RQA

    # ---- Horizonte e splits ----
    horizonte: int = 6
    anos_validacao: int = 5
    anos_teste: int = 5

    # ---- Modelos de regressão ----
    reg_ponto: str = "GBDT"              # "GBDT" | "RF"
    quantis: Tuple[float, float] = (0.10, 0.90)

    # ---- Hiperparâmetros ----
    rf_n_estimators: int = 500
    rf_max_depth: Optional[int] = None
    rf_min_samples_leaf: int = 2
    gbdt_n_estimators: int = 600
    gbdt_lr: float = 0.03
    gbdt_max_depth: int = 3
    gbdt_min_samples_leaf: int = 2

    # ---- Classificador direcional (t+1) ----
    clf_tipo: str = "GBDT"               # "GBDT" | "RF"
    tp_gamma: float = 4.0
    tp_window: int = 2

    # ---- Features endógenas ----
    janelas_features: List[int] = field(default_factory=lambda: [3, 6])

    # ---- I/O e execução ----
    pasta_saidas: str = "saida_ia_terr"
    salvar_artefatos: bool = True        # controla salvamento de CSV/plots
    verbose: bool = True

    # ---- Otimização (liga/desliga e granularidade) ----
    otimizar_habilitar: bool = True
    otimizar_n_iter: int = 25
    otimizar_seed: int = 42

    # o que otimizar (grupos)
    otimizar_embedding: bool = True
    otimizar_rqa: bool = True
    otimizar_modelo: bool = True
    otimizar_quantis: bool = False
    otimizar_clf: bool = True
    otimizar_pesos_turning: bool = True
    otimizar_features: bool = False

    # pesos no score da validação (moduladores do RMSE)
    score_peso_diracc: float = 0.05   # fator em torno de 0.5
    score_peso_tp_f1: float = 0.05    # fator em torno de 0.0


# =========================
# ==== CARREGAMENTO/IO ====
# =========================
class LeitorSerie:
    """Leitura e saneamento da série temporal a partir de CSV."""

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
        for s in sentinelas: valores = valores.replace(s, np.nan)

        serie = pd.Series(valores.values, index=datas.values).sort_index().dropna()
        try:
            serie = serie.asfreq("MS")
        except:
            serie = serie.resample("MS").mean()
        return serie.dropna()


# =========================
# ======== MI / τ =========
# =========================
class InfoMutua:
    """Cálculo de Informação Mútua e seleção do primeiro mínimo (τ)."""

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
    """Embedding, features endógenas e sazonalidade."""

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
    def features_basicas(serie: pd.Series, cfg: Configuracao) -> pd.DataFrame:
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

        for w in cfg.janelas_features:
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
    """Cálculo dos índices de Recurrence Quantification Analysis em janela deslizante."""

    @staticmethod
    def _embed_array(x: np.ndarray, m: int, tau: int) -> np.ndarray:
        n = len(x) - (m-1)*tau
        if n <= 0: return np.empty((0, m))
        Y = np.zeros((n, m), dtype=float)
        for i in range(m):
            Y[:, i] = x[(m-1-i)*tau:(m-1-i)*tau+n]
        return Y

    @staticmethod
    def _recurrence_matrix(Y: np.ndarray, eps: float) -> np.ndarray:
        if Y.size == 0: return np.zeros((0, 0), dtype=bool)
        d2 = np.sum((Y[:, None, :] - Y[None, :, :])**2, axis=2)
        D = np.sqrt(d2)
        return (D <= eps)

    @staticmethod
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
        R = RQA._recurrence_matrix(Y, eps)

        N = R.size
        RR = R.sum() / N

        diag_lens = RQA._comprimentos_linha(R, eixo="diag", min_len=lmin)
        vert_lens = RQA._comprimentos_linha(R, eixo="vert", min_len=vmin)
        det = (sum(diag_lens) / max(R.sum(), 1)) if R.sum() > 0 else np.nan
        lam = (sum(vert_lens) / max(R.sum(), 1)) if R.sum() > 0 else np.nan
        tt = float(np.mean(vert_lens)) if len(vert_lens) > 0 else 0.0

        if len(diag_lens) > 0:
            vals, counts = np.unique(diag_lens, return_counts=True)
            p = counts / counts.sum()
            entr = float(-(p * np.log(p + 1e-12)).sum())
        else:
            entr = 0.0

        return {"RR": RR, "DET": det, "LAM": lam, "TT": tt, "ENTR": entr}

    @staticmethod
    def rolling(serie: pd.Series, cfg: Configuracao, rqa_tau_eff: int, rqa_m_eff: int) -> pd.DataFrame:
        # blindagem de parâmetros
        rqa_m_eff = max(2, int(rqa_m_eff))
        rqa_tau_eff = max(1, int(rqa_tau_eff))

        # se inviável para a janela atual, retorna colunas NaN (alinhamento tratará)
        if (rqa_m_eff - 1) * rqa_tau_eff >= cfg.rqa_window:
            return pd.DataFrame(
                index=serie.index,
                data={"RR": np.nan, "DET": np.nan, "LAM": np.nan, "TT": np.nan, "ENTR": np.nan}
            )

        if not cfg.rqa_habilitar:
            return pd.DataFrame(index=serie.index, data={"RR": np.nan, "DET": np.nan, "LAM": np.nan, "TT": np.nan, "ENTR": np.nan})

        x = serie.values.astype(float)
        idx = serie.index
        out = {"RR": [], "DET": [], "LAM": [], "TT": [], "ENTR": [], "data": []}
        W, step = cfg.rqa_window, cfg.rqa_step
        for end in range(W, len(x)+1, step):
            win = x[end-W:end]
            dc = RQA.indices_local(
                win, m=rqa_m_eff, tau=rqa_tau_eff,
                eps_q=cfg.rqa_epsilon_quantile, lmin=cfg.rqa_lmin, vmin=cfg.rqa_vmin
            )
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
        if m_trn.sum() == 0 or m_val.sum() == 0 or m_tst.sum() == 0:
            print("[AVISO] Partição: treino/val/test =", m_trn.sum(), m_val.sum(), m_tst.sum())
        return m_trn, m_val, m_tst


# =========================
# ========= MODELOS =======
# =========================
class ModelosArvore:
    """Treina modelos por horizonte: ponto (média) + quantis (inferior/superior)."""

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
            min_samples_leaf=self.cfg.gbdt_min_samples_leaf,
            loss="squared_error",
            random_state=42
        )

    def _reg_quantil(self, alpha: float):
        return GradientBoostingRegressor(
            n_estimators=self.cfg.gbdt_n_estimators,
            learning_rate=self.cfg.gbdt_lr,
            max_depth=self.cfg.gbdt_max_depth,
            min_samples_leaf=self.cfg.gbdt_min_samples_leaf,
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
        Y_low  = np.zeros((N, H), dtype=float)
        Y_high = np.zeros((N, H), dtype=float)
        for k in range(H):
            Y_mean[:, k] = self.modelos_ponto[k].predict(X)
            Y_low[:, k]  = self.modelos_q_low[k].predict(X)
            Y_high[:, k] = self.modelos_q_high[k].predict(X)
        return Y_mean, Y_low, Y_high


class ClassificadorDirecional:
    """Classificador (t+1 sobe?) com otimização simples de threshold via turning-points na validação."""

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
            if f > f1_best: f1_best, melhor = f, float(th)
        return melhor

    def prever_prob(self, X: np.ndarray) -> np.ndarray:
        if self.modelo is None or len(X) == 0: return np.array([])
        return self.modelo.predict_proba(X)[:, 1]


# =========================
# ======= AVALIAÇÃO =======
# =========================
class AvaliacaoGraficos:
    """Métricas por horizonte e gráficos auxiliares (inclui fan chart com faixas ENSO)."""

    @staticmethod
    def metricas_por_horizonte(Y_true: np.ndarray, Y_pred: np.ndarray, y_base: np.ndarray) -> pd.DataFrame:
        def _rmse_np(y_true, y_pred):
            diff = y_true - y_pred
            return float(np.sqrt(np.mean(diff*diff)))
        N, H = Y_true.shape
        linhas = []
        for k in range(H):
            yt = Y_true[:, k]; yp = Y_pred[:, k]
            res = yp - yt
            mae = float(np.mean(np.abs(res)))
            rmse = _rmse_np(yt, yp)
            bias = float(np.mean(res))
            corr = float(np.corrcoef(yt, yp)[0, 1]) if (np.std(yt) > 0 and np.std(yp) > 0) else np.nan
            s_true = np.sign(yt - y_base)
            s_pred = np.sign(yp - y_base)
            mask = (s_true != 0)
            dir_acc = float((s_true[mask] == s_pred[mask]).mean()) if mask.any() else np.nan
            linhas.append({"h": k+1, "N": int(N), "MAE": mae, "RMSE": rmse, "Bias": bias, "Corr": corr, "DirAcc": dir_acc})
        return pd.DataFrame(linhas)

    @staticmethod
    def fan_chart_com_faixas_enso(serie_hist: pd.Series,
                                  y_pred_h: np.ndarray,
                                  y_lower_h: np.ndarray = None,
                                  y_upper_h: np.ndarray = None,
                                  titulo: str = "Niño 3.4 — Previsão com Incerteza (Árvores)",
                                  ylabel: str = "Anomalia (°C)",
                                  outfile: str = None,
                                  hist_ultimos: int = 20,
                                  anotar_pontos: bool = True,
                                  bandas_enso: bool = True):
        assert y_pred_h.ndim == 1, "y_pred_h deve ser vetor (H,)"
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
                (0.5, 0.9,  "#F6B1B1", "El Niño fraco (0.5–0.9)"),
                (1.0, 1.4,  "#F18D8D", "El Niño moderado (1.0–1.4)"),
                (1.5, 1.9,  "#E85D5D", "El Niño forte (1.5–1.9)"),
                (2.0, y_max, "#CC2E2E", "El Niño muito forte (≥2.0)")
            ]
            for a0,b0,color,label in el_bands:
                a,b = span(a0,b0)
                if a < b:
                    ax.axhspan(a, b, color=color, alpha=0.15, zorder=0)
                    handles.append(Patch(facecolor=color, alpha=0.15, label=label))
            ln_bands = [
                (-0.9, -0.5,  "#B7D2F4", "La Niña fraca (-0.9 a -0.5)"),
                (-1.4, -1.0,  "#8BB8EF", "La Niña moderada (-1.4 a -1.0)"),
                (-1.9, -1.5,  "#5E9EEA", "La Niña forte (-1.9 a -1.5)"),
                (y_min, -2.0, "#2E7BD3", "La Niña muito forte (≤-2.0)")
            ]
            for a0,b0,color,label in ln_bands:
                a,b = span(a0,b0)
                if a < b:
                    ax.axhspan(a, b, color=color, alpha=0.15, zorder=0)
                    handles.append(Patch(facecolor=color, alpha=0.15, label=label))

        # Séries
        plt.plot(hist.index, hist.values, lw=2.0, label="Histórico", color="#444444")
        plt.fill_between(future_idx, y_lower_h, y_upper_h, alpha=0.25, label="Incerteza (q10–q90)")
        plt.plot(future_idx, y_pred_h, lw=2.4, marker="o", ms=5.2, label="Previsão")

        plt.axvline(hist.index[-1], linestyle=":", alpha=0.7, color="#666666")
        plt.text(hist.index[-1], y_max - 0.02*(y_max - y_min), "T0", ha="right", va="top", fontsize=8, color="#666666")

        if anotar_pontos:
            for x, y in zip(future_idx, y_pred_h):
                plt.text(x, y + 0.02*(y_max - y_min), f"{y:.2f}", ha="center", va="bottom", fontsize=8, alpha=0.85)

        plt.title(titulo); plt.ylabel(ylabel); plt.ylim(y_min, y_max)
        plt.grid(True, alpha=0.25, linestyle="--")

        # Legenda combinada
        h_lines, l_lines = ax.get_legend_handles_labels()
        visto = set(l_lines)
        for h in handles:
            if h.get_label() not in visto:
                h_lines.append(h); l_lines.append(h.get_label()); visto.add(h.get_label())
        plt.legend(h_lines, l_lines, frameon=False, ncol=2, fontsize=9, loc="upper left")

        plt.tight_layout()
        if outfile:
            plt.savefig(outfile, dpi=150); plt.close()
        else:
            plt.show()

    @staticmethod
    def plot_dir_suite(y_true_bin: np.ndarray, p_pred: np.ndarray, outdir: str, titulo_prefixo: str = ""):
        y = y_true_bin.reshape(-1).astype(int)
        p = p_pred.reshape(-1).astype(float)
        yhat = (p >= 0.5).astype(int)
        cm = confusion_matrix(y, yhat, labels=[0,1])
        plt.figure(figsize=(4.8,4.2)); plt.imshow(cm, cmap="Blues")
        for (i,j), v in np.ndenumerate(cm): plt.text(j, i, str(v), ha="center", va="center")
        plt.xticks([0,1], ["<=0", ">0"]); plt.xlabel("Previsto")
        plt.yticks([0,1], ["<=0", ">0"]); plt.ylabel("Verdadeiro")
        plt.title(f"{titulo_prefixo} Matriz de confusão (t+1)"); plt.tight_layout()
        plt.savefig(os.path.join(outdir, "dir_confusion_matrix.png"), dpi=150); plt.close()

        try:
            fpr, tpr, _ = roc_curve(y, p); auc = roc_auc_score(y, p)
            plt.figure(figsize=(4.8,4.2)); plt.plot(fpr, tpr, label=f"AUC={auc:.3f}"); plt.plot([0,1],[0,1], "--")
            plt.xlabel("FPR"); plt.ylabel("TPR"); plt.title(f"{titulo_prefixo} ROC direção (t+1)")
            plt.legend(frameon=False); plt.tight_layout(); plt.savefig(os.path.join(outdir, "dir_roc.png"), dpi=150); plt.close()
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
    def backtests_h6(serie: pd.Series, datas_inicio: pd.DatetimeIndex, Y_true: np.ndarray, Y_pred: np.ndarray,
                     outdir: str, top_n: int = 5, hist_ultimos: int = 20, horizonte: int = 6, titulo_prefixo: str = ""):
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
            plt.title(f"{titulo_prefixo} {tag} #{rank} — t0={t0.date()} | |err t+6|={abs(err6):.3f}  (true={yt[h_idx]:.2f}, pred={yp[h_idx]:.2f})")
            plt.ylabel("Anomalia (°C)")
            plt.grid(True, alpha=0.25, linestyle="--"); plt.legend(frameon=False); plt.tight_layout()
            fname = os.path.join(outdir, f"{tag.lower()}_{rank:02d}_t0_{t0.date()}.png")
            plt.savefig(fname, dpi=150); plt.close()

        for r, ix in enumerate(melhores_idx, start=1): _plot_case(ix, "MELHOR", r)
        for r, ix in enumerate(piores_idx, start=1):   _plot_case(ix, "PIOR", r)


# =========================
# ======== PIPELINE =======
# =========================
class PipelineENSO:
    """Orquestra o fluxo do experimento mantendo a metodologia original."""

    def __init__(self, cfg: Configuracao):
        self.cfg = cfg
        os.makedirs(cfg.pasta_saidas, exist_ok=True)

    def rodar(self, salvar: Optional[bool] = None, silencioso: bool = False) -> Dict[str, Any]:
        """Executa a pipeline. Se salvar=False, não grava CSV/plots (útil para otimização)."""
        salvar_artefatos = self.cfg.salvar_artefatos if salvar is None else bool(salvar)

        # 1) Série
        serie = LeitorSerie.ler_serie_csv(self.cfg.caminho_csv, self.cfg.coluna_data, self.cfg.coluna_valor)

        # 2) τ por MI e embedding
        tau, im = InfoMutua.otimizar_tau_por_MI(serie, self.cfg)
        m = self.cfg.embedding_m_fixo
        X_embed, datas_embed = EngenheiroAtributos.construir_embedding(serie, tau=tau, m=m)

        # 3) Features endógenas
        df_feat = EngenheiroAtributos.features_basicas(serie, self.cfg)

        # 4) RQA deslizante (τ e m efetivos conforme flags) + ajuste de viabilidade
        rqa_tau_eff = tau if self.cfg.rqa_usar_tau_da_mi else self.cfg.rqa_tau
        rqa_m_eff   = m   if self.cfg.rqa_usar_m_do_embedding else self.cfg.rqa_embed_m

        # Ajuste de viabilidade: (m-1)*tau <= rqa_window-1
        W = int(self.cfg.rqa_window)
        rqa_m_eff = int(max(2, rqa_m_eff))
        rqa_tau_eff = int(max(1, rqa_tau_eff))
        if (rqa_m_eff - 1) * rqa_tau_eff >= W:
            if (rqa_m_eff - 1) > 0:
                tau_max = max(1, (W - 1) // (rqa_m_eff - 1))
                rqa_tau_eff = min(rqa_tau_eff, tau_max)
            while (rqa_m_eff - 1) * rqa_tau_eff >= W and rqa_m_eff > 2:
                rqa_m_eff -= 1
                if (rqa_m_eff - 1) > 0:
                    tau_max = max(1, (W - 1) // (rqa_m_eff - 1))
                    rqa_tau_eff = min(rqa_tau_eff, tau_max)

        df_rqa = (
            RQA.rolling(serie, self.cfg, rqa_tau_eff=rqa_tau_eff, rqa_m_eff=rqa_m_eff)
            if self.cfg.rqa_habilitar else
            pd.DataFrame(index=serie.index)
        )

        # 5) Alinhamento e base final (robusto)
        feats = df_feat.join(df_rqa, how="left") if not df_rqa.empty else df_feat.copy()
        feats = feats.reindex(datas_embed)

        # remove colunas 100% NaN (p.ex., RQA inviável)
        cols_all_nan = feats.columns[feats.isna().all()]
        if len(cols_all_nan):
            feats = feats.drop(columns=list(cols_all_nan))

        # remove linhas com NaN restantes
        feats = feats.dropna(how="any")

        # fallback: se zerou (por causa de RQA), usa só as features básicas
        if feats.shape[0] == 0:
            feats_core = df_feat.reindex(datas_embed).dropna(how="any")
            if feats_core.shape[0] == 0:
                raise ValueError("Sem amostras após alinhamento (embedding x features). Revise janelas/τ/m/RQA.")
            feats = feats_core

        # agora truncamos PARA O MESMO N nas duas bases
        n = min(X_embed.shape[0], feats.shape[0])
        if n <= 0:
            raise ValueError("Nenhuma amostra restante após alinhamento.")

        X_embed = X_embed[-n:]
        feats = feats.iloc[-n:]
        datas_embed = datas_embed[-n:]

        y_alinhado = serie.loc[datas_embed].values.astype(float)
        X_full = np.hstack([X_embed, feats.values])

        # 6) Supervisionado multi-step
        X_all, Y_all = Util.criar_supervisionado(X_full, y_alinhado, horizonte=self.cfg.horizonte)
        datas_alvo = datas_embed[:len(X_all)]

        # 7) Rótulos direção t+1 (y_{t+1}-y_t > 0)
        y_next1 = np.array([y_alinhado[i+1] for i in range(len(y_alinhado)-self.cfg.horizonte)])
        y_curr  = y_alinhado[:len(y_next1)]
        y_dir_all = (y_next1 - y_curr > 0).astype(int)
        y_dir_all = y_dir_all[:len(X_all)].reshape(-1)

        # 8) Splits
        m_trn, m_val, m_tst = Util.dividir_treino_validacao_teste(datas_alvo, self.cfg.anos_validacao, self.cfg.anos_teste)
        X_trn, Y_trn = X_all[m_trn], Y_all[m_trn]
        X_val, Y_val = X_all[m_val], Y_all[m_val]
        X_tst, Y_tst = X_all[m_tst], Y_all[m_tst]
        datas_val = datas_alvo[m_val]; datas_tst = datas_alvo[m_tst]
        y_dir_trn = y_dir_all[m_trn]; y_dir_val = y_dir_all[m_val]; y_dir_tst = y_dir_all[m_tst]

        # 9) Pesos por turning points (TREINO)
        tp_flags = Util.marcar_pontos_mudanca(serie, janela=self.cfg.tp_window)
        tp_flags = tp_flags.reindex(datas_alvo).fillna(0).values.astype(float)
        w_all = 1.0 + self.cfg.tp_gamma * tp_flags
        w_trn = w_all[m_trn]

        # 10) Modelos em árvore (ponto + quantis)
        modelos = ModelosArvore(self.cfg)
        modelos.treinar(X_trn, Y_trn, pesos=w_trn)

        # 11) Predições (VAL/TEST)
        Y_pred_val, Y_low_val, Y_high_val = modelos.prever(X_val)
        Y_pred_tst, Y_low_tst, Y_high_tst = modelos.prever(X_tst)

        # 12) Classificador direcional (TREINO)
        clf = ClassificadorDirecional(self.cfg)
        clf.treinar(X_trn, y_dir_trn, pesos=w_trn)
        p_dir_val = clf.prever_prob(X_val)
        p_dir_tst = clf.prever_prob(X_tst)

        # 13) Métricas agregadas TEST (prints opcionais)
        mae = mean_absolute_error(Y_tst.reshape(-1), Y_pred_tst.reshape(-1)) if len(Y_tst) else np.nan
        rmse = Util.rmse(Y_tst.reshape(-1), Y_pred_tst.reshape(-1)) if len(Y_tst) else np.nan
        if (self.cfg.verbose and not silencioso):
            print(f"[TEST] Árvores | τ={tau}, m={m} | MAE={mae:.3f}, RMSE={rmse:.3f}")
        if len(p_dir_tst) and (self.cfg.verbose and not silencioso):
            dir_acc_tst = float(((p_dir_tst >= 0.5).astype(int) == y_dir_tst).mean())
            print(f"[TEST] Directional Accuracy (t+1) (th=0.5): {dir_acc_tst:.3f}")

        th_otimo = ClassificadorDirecional.otimizar_threshold(p_dir_val, y_dir_val) if len(p_dir_val) else 0.5
        if len(p_dir_tst) >= 2 and (self.cfg.verbose and not silencioso):
            dir_pred_tst = (p_dir_tst >= th_otimo).astype(int)
            tp_true = (y_dir_tst[1:] != y_dir_tst[:-1]).astype(int)
            tp_pred = (dir_pred_tst[1:] != dir_pred_tst[:-1]).astype(int)
            mlen = min(len(tp_true), len(tp_pred))
            if mlen > 0:
                p_, r_, f_ = precision_recall_fscore_support(tp_true[-mlen:], tp_pred[-mlen:], average="binary", zero_division=0)[:3]
            else:
                p_ = r_ = f_ = 0.0
            print(f"[TEST] Turning-Point F1={f_:.3f} (P={p_:.3f}, R={r_:.3f}) | th*={th_otimo:.2f}")

        # 14) Salvar artefatos (se habilitado)
        if salvar_artefatos:
            xs = np.arange(1, len(im)+1)
            wl = self.cfg.im_savgol_window if self.cfg.im_savgol_window % 2 else self.cfg.im_savgol_window+1
            wl = min(wl, len(im)-(1-len(im)%2)) if len(im) >= 5 else max(3, len(im)//2*2+1)
            im_suav = savgol_filter(im, window_length=max(3, wl), polyorder=min(self.cfg.im_savgol_poly, 3)) if len(im) >= 5 else im
            plt.figure()
            plt.plot(xs, im, label="IM bruta"); plt.plot(xs, im_suav, "--", label="IM suavizada")
            plt.axvline(tau, linestyle=":", label=f"τ={tau}")
            plt.xlabel("τ (meses)"); plt.ylabel("Informação Mútua")
            plt.title("Informação Mútua por atraso")
            plt.legend(); plt.tight_layout()
            plt.savefig(os.path.join(self.cfg.pasta_saidas, "diagnostico_IM.png"), dpi=150); plt.close()

            colunas = [f"t+{i}" for i in range(1, self.cfg.horizonte + 1)]
            pd.DataFrame(Y_pred_val, index=datas_val, columns=colunas).to_csv(os.path.join(self.cfg.pasta_saidas, "val_pred_mean.csv"), index_label="data")
            pd.DataFrame(Y_low_val,  index=datas_val, columns=colunas).to_csv(os.path.join(self.cfg.pasta_saidas, "val_pred_q10.csv"),  index_label="data")
            pd.DataFrame(Y_high_val, index=datas_val, columns=colunas).to_csv(os.path.join(self.cfg.pasta_saidas, "val_pred_q90.csv"),  index_label="data")
            pd.DataFrame(Y_val,      index=datas_val, columns=[f"y{i}" for i in range(1, self.cfg.horizonte + 1)]).to_csv(os.path.join(self.cfg.pasta_saidas, "val_true.csv"), index_label="data")

            df_pred_tst = pd.DataFrame(Y_pred_tst, index=datas_tst, columns=colunas)
            df_low_tst  = pd.DataFrame(Y_low_tst,  index=datas_tst, columns=colunas)
            df_high_tst = pd.DataFrame(Y_high_tst, index=datas_tst, columns=colunas)
            df_true_tst = pd.DataFrame(Y_tst,      index=datas_tst, columns=[f"y{i}" for i in range(1, self.cfg.horizonte + 1)])
            df_pred_tst.to_csv(os.path.join(self.cfg.pasta_saidas, "tst_pred_mean.csv"),  index_label="data")
            df_low_tst.to_csv(os.path.join(self.cfg.pasta_saidas,  "tst_pred_q10.csv"),   index_label="data")
            df_high_tst.to_csv(os.path.join(self.cfg.pasta_saidas, "tst_pred_q90.csv"),   index_label="data")
            df_true_tst.to_csv(os.path.join(self.cfg.pasta_saidas, "tst_true.csv"),       index_label="data")

        # pacote de resultados
        return {
            "serie": serie, "tau": tau, "im": im, "m": m,
            "X_full": X_full,
            "datas_val": datas_val, "datas_tst": datas_tst,
            "Y_val": Y_val, "Y_pred_val": Y_pred_val, "Y_low_val": Y_low_val, "Y_high_val": Y_high_val,
            "Y_tst": Y_tst, "Y_pred_tst": Y_pred_tst, "Y_low_tst": Y_low_tst, "Y_high_tst": Y_high_tst,
            "p_dir_val": p_dir_val, "y_dir_val_true": y_dir_val,
            "p_dir_tst": p_dir_tst, "y_dir_tst_true": y_dir_tst,
            "th_otimo": th_otimo,
            "modelos": modelos,
            "clf": clf
        }


# =========================
# ======= OTIMIZADOR ======
# =========================
class Otimizador:
    """Busca aleatória com validação temporal (mesmo split do pipeline)."""

    def __init__(self, cfg_base: Configuracao):
        self.cfg_base = dataclasses.replace(cfg_base)
        self.rng = np.random.default_rng(cfg_base.otimizar_seed)

    def _espaco(self) -> Dict[str, List[Any]]:
        cfg = self.cfg_base
        esp: Dict[str, List[Any]] = {}

        if cfg.otimizar_embedding:
            esp["embedding_m_fixo"] = [2, 3, 4]  # conservador

        if cfg.otimizar_rqa:
            esp["rqa_window"] = [24, 36, 48]
            esp["rqa_epsilon_quantile"] = [0.05, 0.10, 0.15]
            esp["rqa_usar_tau_da_mi"] = [True]
            esp["rqa_usar_m_do_embedding"] = [True]

        if cfg.otimizar_modelo:
            esp["reg_ponto"] = ["GBDT", "RF"]
            # GBDT
            esp["gbdt_lr"] = [0.02, 0.03, 0.05]
            esp["gbdt_n_estimators"] = [400, 600, 800]
            esp["gbdt_max_depth"] = [2, 3, 4]
            esp["gbdt_min_samples_leaf"] = [1, 2, 4]
            # RF
            esp["rf_n_estimators"] = [400, 600, 800]
            esp["rf_max_depth"] = [None, 6, 10]
            esp["rf_min_samples_leaf"] = [1, 2, 4]

        if cfg.otimizar_quantis:
            esp["quantis"] = [(0.10,0.90), (0.05,0.95), (0.20,0.80)]

        if cfg.otimizar_clf:
            esp["clf_tipo"] = ["GBDT", "RF"]

        if cfg.otimizar_pesos_turning:
            esp["tp_gamma"] = [0.0, 2.0, 4.0, 8.0]
            esp["tp_window"] = [0, 1, 2, 3]

        if cfg.otimizar_features:
            esp["janelas_features"] = [[3,6], [3,6,12], [6,12]]

        return esp

    def _amostra_cfg(self, espaco: Dict[str, List[Any]]) -> Configuracao:
        params = {}
        for k, vs in espaco.items():
            params[k] = vs[self.rng.integers(0, len(vs))]
        return dataclasses.replace(self.cfg_base, **params)

    @staticmethod
    def _score_validacao(res: Dict[str, Any], peso_diracc: float, peso_tp_f1: float) -> float:
        Yv, Ypv = res["Y_val"], res["Y_pred_val"]
        rmse = float(np.sqrt(np.mean((Ypv - Yv)**2))) if len(Yv) else np.inf

        fator_dir = 1.0
        if len(res.get("p_dir_val", [])):
            dir_acc = float(((res["p_dir_val"] >= 0.5).astype(int) == res["y_dir_val_true"]).mean())
            fator_dir = 1.0 - peso_diracc * (dir_acc - 0.5)
            fator_dir = max(0.5, fator_dir)

        fator_tp = 1.0
        if len(res.get("p_dir_val", [])) >= 2:
            th = ClassificadorDirecional.otimizar_threshold(res["p_dir_val"], res["y_dir_val_true"])
            dir_pred = (res["p_dir_val"] >= th).astype(int)
            tp_true = (res["y_dir_val_true"][1:] != res["y_dir_val_true"][:-1]).astype(int)
            tp_pred = (dir_pred[1:] != dir_pred[:-1]).astype(int)
            m = min(len(tp_true), len(tp_pred))
            if m > 0:
                f1 = precision_recall_fscore_support(tp_true[-m:], tp_pred[-m:], average="binary", zero_division=0)[2]
                fator_tp = 1.0 - peso_tp_f1 * (f1 - 0.0)
                fator_tp = max(0.5, fator_tp)

        return rmse * fator_dir * fator_tp

    def buscar_melhor(self) -> Tuple[Configuracao, float, List[Tuple[Configuracao, float]]]:
        espaco = self._espaco()
        historico: List[Tuple[Configuracao, float]] = []
        melhor_cfg, melhor_score = self.cfg_base, np.inf

        for it in range(self.cfg_base.otimizar_n_iter):
            cfg_try = self._amostra_cfg(espaco) if len(espaco) else dataclasses.replace(self.cfg_base)
            cfg_tmp = dataclasses.replace(cfg_try, salvar_artefatos=False, verbose=False)
            res = PipelineENSO(cfg_tmp).rodar(salvar=False, silencioso=True)
            score = self._score_validacao(res, self.cfg_base.score_peso_diracc, self.cfg_base.score_peso_tp_f1)
            historico.append((cfg_try, score))
            if score < melhor_score:
                melhor_cfg, melhor_score = cfg_try, score
            if self.cfg_base.verbose:
                print(f"[Busca] it={it+1}/{self.cfg_base.otimizar_n_iter} score={score:.4f}  melhor={melhor_score:.4f}")

        return melhor_cfg, float(melhor_score), historico


# =========================
# =========== MAIN ========
# =========================
if __name__ == "__main__":
    CFG = Configuracao()

    # --- (Opcional) Rodada de otimização ---
    if CFG.otimizar_habilitar:
        print(">>> Otimização habilitada — iniciando busca aleatória...")
        otz = Otimizador(CFG)
        melhor_cfg, melhor_score, _hist = otz.buscar_melhor()
        print("\n>>> Melhor configuração encontrada (score validação = {:.4f}):".format(melhor_score))
        for f in dataclasses.fields(melhor_cfg):
            if f.name in ["caminho_csv", "pasta_saidas"]:  # evita prints longos
                continue
            print(f" - {f.name}: {getattr(melhor_cfg, f.name)}")
        # usa a melhor configuração para a rodada final
        CFG = dataclasses.replace(melhor_cfg, salvar_artefatos=True, verbose=True)

    # --- Execução final com salvamento/plots ---
    pipeline = PipelineENSO(CFG)
    res = pipeline.rodar(salvar=True, silencioso=False)

    # -------- Fan chart (one-shot) com faixas ENSO e rótulos nos pontos --------
    serie  = res["serie"]
    X_full = res["X_full"]
    modelos: ModelosArvore = res["modelos"]

    X_ult = X_full[-1:].astype(float)
    Y_mu_ult, Y_lo_ult, Y_hi_ult = modelos.prever(X_ult)
    y_pred_h = Y_mu_ult.flatten()
    y_low_h  = Y_lo_ult.flatten()
    y_high_h = Y_hi_ult.flatten()

    AvaliacaoGraficos.fan_chart_com_faixas_enso(
        serie_hist=serie,
        y_pred_h=y_pred_h,
        y_lower_h=y_low_h,
        y_upper_h=y_high_h,
        titulo=f"Niño 3.4 — Próximos {CFG.horizonte} passos (Árvores)",
        ylabel="Anomalia (°C)",
        outfile=os.path.join(CFG.pasta_saidas, "forecast_fan_arvores.png"),
        hist_ultimos=20,
        anotar_pontos=True,
        bandas_enso=True
    )

    # -------- Suite de erro & direção (teste) --------
    datas_tst = res["datas_tst"]
    Y_tst, Y_pred_tst = res["Y_tst"], res["Y_pred_tst"]
    y_base = serie.reindex(datas_tst).values

    dfm = AvaliacaoGraficos.metricas_por_horizonte(Y_tst, Y_pred_tst, y_base)
    dfm.to_csv(os.path.join(CFG.pasta_saidas, "metrics_por_horizonte.csv"), index=False)

    # Matriz/ROC/Calibração da direção t+1
    if len(res["p_dir_tst"]):
        AvaliacaoGraficos.plot_dir_suite(res["y_dir_tst_true"], res["p_dir_tst"], CFG.pasta_saidas, "Teste —")

    # -------- Backtests t+6 (val + teste) --------
    if len(res["Y_val"]) and len(res["Y_tst"]):
        Y_true_all = np.vstack([res["Y_val"], res["Y_tst"]])
        Y_pred_all = np.vstack([res["Y_pred_val"], res["Y_pred_tst"]])
        datas_all  = pd.DatetimeIndex(list(res["datas_val"]) + list(res["datas_tst"]))
    elif len(res["Y_tst"]):
        Y_true_all = res["Y_tst"]; Y_pred_all = res["Y_pred_tst"]; datas_all = res["datas_tst"]
    else:
        Y_true_all = res["Y_val"]; Y_pred_all = res["Y_pred_val"]; datas_all = res["datas_val"]

    AvaliacaoGraficos.backtests_h6(
        serie=serie,
        datas_inicio=datas_all,
        Y_true=Y_true_all,
        Y_pred=Y_pred_all,
        outdir=os.path.join(CFG.pasta_saidas, "backtests"),
        top_n=5,
        hist_ultimos=20,
        horizonte=CFG.horizonte,
        titulo_prefixo="Pipeline"
    )
