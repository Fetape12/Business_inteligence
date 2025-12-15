# -*- coding: utf-8 -*-
"""
Previsão AAO (índice diário → médias mensais) — Pipeline refatorado
Metodologia preservada:
  MI -> τ, embedding (m fixo), features endógenas + sazonalidade,
  RQA deslizante, árvores (GBDT/RF) para ponto e quantis (q10–q90),
  classificador direcional (t+1) com pesos e otimização de threshold,
  métricas por horizonte, fan chart (sem faixas ENSO) e backtests (t+H).

Fonte de dados (padrão):
  https://ftp.cpc.ncep.noaa.gov/cwlinks/norm.daily.aao.cdas.z700.19790101_current.csv

Saídas em: pasta "saida_aao_ia"
"""

# =========================
# ====== CONFIGURAÇÃO =====
# =========================
from dataclasses import dataclass, replace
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
import matplotlib.patheffects as pe


@dataclass
class Configuracao:
    """Parâmetros do experimento (valores fixados)."""
    # Dados
    caminho_csv: str = "https://ftp.cpc.ncep.noaa.gov/cwlinks/norm.daily.aao.cdas.z700.19790101_current.csv"
    coluna_data: Optional[str] = None
    coluna_valor: Optional[str] = None

    # Média mensal (a partir do diário)
    habilitar_media_mensal: bool = True
    metodo_media_mensal: str = "mean"   # "mean" | "median"

    # MI/Embedding
    max_lag_tau: int = 24
    embedding_m_fixo: int = 3  # m base (2, 3 ou 4)
    im_nbins: int = 32
    im_savgol_window: int = 7
    im_savgol_poly: int = 2
    im_min_prominence: float = 0.02

    # RQA janela móvel (na série mensal)
    rqa_habilitar: bool = True
    rqa_window: int = 36
    rqa_step: int = 1
    rqa_epsilon_quantile: float = 0.1
    rqa_lmin: int = 2
    rqa_vmin: int = 2
    rqa_embed_m: int = 3
    rqa_tau: int = 1

    # Horizonte e splits
    horizonte: int = 12  # avaliar M+1..M+12
    anos_validacao: int = 5
    anos_teste: int = 5

    # Modelos de regressão
    reg_ponto: str = "GBDT"              # "GBDT" | "RF"
    quantis: Tuple[float, float] = (0.10, 0.90)

    # Hiperparâmetros
    rf_n_estimators: int = 500
    rf_max_depth: Optional[int] = None
    rf_min_samples_leaf: int = 2
    gbdt_n_estimators: int = 600
    gbdt_lr: float = 0.03
    gbdt_max_depth: int = 3
    gbdt_min_samples_leaf: int = 2

    # Classificador direcional (t+1)
    clf_tipo: str = "GBDT"               # "GBDT" | "RF"
    tp_gamma: float = 4.0
    tp_window: int = 2

    # I/O
    pasta_saidas: str = "saida_aao_ia"


# =========================
# ==== CARREGAMENTO/IO ====
# =========================
class LeitorSerie:
    """Leitura e saneamento da série temporal a partir de CSV (diário AAO → mensal)."""

    @staticmethod
    def _detectar_colunas(df: pd.DataFrame, coluna_data: Optional[str], coluna_valor: Optional[str]) -> Tuple[str, str]:
        def _norm(c: str) -> str:
            return " ".join(str(c).strip().split())
        df.columns = [_norm(c) for c in df.columns]

        # >>> NOVO: se houver year/month/day, avisamos quem é o valor e deixamos a data para o ler_serie_diaria
        cols_lower = {c.lower(): c for c in df.columns}
        if {"year", "month", "day"}.issubset(cols_lower.keys()):
            # tenta achar a coluna de valor mais provável
            for cand in ["aao_index_cdas", "aao", "index", "anom", "value", "valor", "AAO", "INDEX", "Anom", "VALUE"]:
                if cand.lower() in cols_lower:
                    return "__YMD__", cols_lower[cand.lower()]
            # fallback: qualquer coluna que não seja year/month/day
            resto = [c for c in df.columns if c.lower() not in {"year", "month", "day"}]
            if len(resto) >= 1:
                return "__YMD__", resto[0]
            raise ValueError(f"Não foi possível detectar a coluna de valor. Colunas: {df.columns.tolist()}")

        # Caso padrão (data em uma coluna só)
        if len(df.columns) == 2 and (coluna_data is None or coluna_valor is None):
            coluna_data = df.columns[0]
            coluna_valor = df.columns[1]

        if coluna_data is None:
            for cand in ["DATE", "Date", "date", "time", "TIME", "data", "Data", "YYYYMMDD", "YYYY-MM-DD"]:
                if cand in df.columns:
                    coluna_data = cand
                    break

        if coluna_valor is None:
            for cand in ["aao_index_cdas", "AAO", "aao", "index", "anom", "value", "VALUE", "INDEX", "Anom"]:
                if cand in df.columns:
                    coluna_valor = cand
                    break
            if coluna_valor is None and len(df.columns) == 2:
                coluna_valor = df.columns[1] if df.columns[0] == coluna_data else df.columns[0]

        if coluna_data is None or coluna_valor is None:
            raise ValueError(f"Não foi possível detectar colunas. Colunas: {df.columns.tolist()}")

        return coluna_data, coluna_valor

    @staticmethod
    def ler_serie_diaria(caminho_csv: str, coluna_data: Optional[str], coluna_valor: Optional[str]) -> pd.Series:
        df = pd.read_csv(caminho_csv)
        coluna_data, coluna_valor = LeitorSerie._detectar_colunas(df, coluna_data, coluna_valor)

        # >>> NOVO: construir datas a partir de year/month/day quando indicado
        if coluna_data == "__YMD__":
            cols_lower = {c.lower(): c for c in df.columns}
            y = pd.to_numeric(df[cols_lower["year"]], errors="coerce").astype("Int64")
            m = pd.to_numeric(df[cols_lower["month"]], errors="coerce").astype("Int64")
            d = pd.to_numeric(df[cols_lower["day"]], errors="coerce").astype("Int64")
            datas = pd.to_datetime(pd.DataFrame({"year": y, "month": m, "day": d}), errors="coerce")
        else:
            def _parse_data_robusto(s) -> pd.Timestamp:
                sx = str(s)
                for fmt in ["%Y%m%d", "%Y-%m-%d", "%Y/%m/%d", "%d/%m/%Y", "%m/%d/%Y", "%Y.%m.%d"]:
                    try:
                        return pd.to_datetime(sx, format=fmt)
                    except Exception:
                        pass
                return pd.to_datetime(sx, errors="coerce")
            datas = df[coluna_data].apply(_parse_data_robusto)

        valores = pd.to_numeric(df[coluna_valor], errors="coerce")

        # sentinelas comuns
        sentinelas = [-9999.0, -999.0, -99.99, -9.99e33, -9.96921e36]
        for s in sentinelas:
            valores = valores.replace(s, np.nan)

        serie_d = pd.Series(valores.values, index=datas.values).sort_index().dropna()

        # Força frequência diária, preenchendo apenas onde houver observação
        try:
            serie_d = serie_d.asfreq("D")
        except Exception:
            serie_d = serie_d.resample("D").mean()

        return serie_d.dropna()


    @staticmethod
    def _parse_data_robusto(s) -> pd.Timestamp:
        sx = str(s)
        # tentativas comuns (YYYYMMDD, YYYY-MM-DD, YYYY/MM/DD, etc.)
        for fmt in ["%Y%m%d", "%Y-%m-%d", "%Y/%m/%d", "%d/%m/%Y", "%m/%d/%Y", "%Y.%m.%d"]:
            try:
                return pd.to_datetime(sx, format=fmt)
            except Exception:
                pass
        return pd.to_datetime(sx, errors="coerce")

    @staticmethod
    def para_mensal(serie_diaria: pd.Series, metodo: str = "mean") -> pd.Series:
        if metodo.lower() == "median":
            s_m = serie_diaria.resample("MS").median()
        else:
            # padrão CPC/indices: média mensal
            s_m = serie_diaria.resample("MS").mean()
        return s_m.dropna()

    @staticmethod
    def ler_serie_aao_mensal(cfg: Configuracao) -> pd.Series:
        """Lê diário e agrega para mensal se habilitado; caso contrário, tenta coerção direta para mensal."""
        serie_d = LeitorSerie.ler_serie_diaria(cfg.caminho_csv, cfg.coluna_data, cfg.coluna_valor)
        if cfg.habilitar_media_mensal:
            serie_m = LeitorSerie.para_mensal(serie_d, metodo=cfg.metodo_media_mensal)
        else:
            # fallback: se não agregar, tenta converter a freq mensal mantendo o nível
            serie_m = serie_d.resample("MS").mean()
        return serie_m.dropna()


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
    """Métricas por horizonte e gráficos auxiliares (fan chart sem faixas ENSO)."""

    @staticmethod
    def _plot_points_with_labels(ax, x, y, color, label, y_range, annotate=True):
        ax.plot(x, y, linestyle=":", linewidth=2.0, alpha=0.55, color=color, zorder=2)
        sc = ax.scatter(
            x, y, s=64, marker="o", zorder=3,
            facecolor=color, edgecolor="black", linewidth=0.9, alpha=0.85, label=label
        )
        if annotate:
            dy = 0.02 * (y_range[1] - y_range[0] if y_range[1] > y_range[0] else 1.0)
            for xi, yi in zip(x, y):
                ax.text(
                    xi, yi + dy, f"{yi:.2f}",
                    ha="center", va="bottom", fontsize=8, color=color, zorder=4,
                    path_effects=[pe.withStroke(linewidth=2.2, foreground="white")]
                )
        return sc

    @staticmethod
    def _rmse_np(y_true, y_pred):
        diff = y_true - y_pred
        return float(np.sqrt(np.mean(diff*diff)))

    @staticmethod
    def metricas_por_horizonte(Y_true: np.ndarray, Y_pred: np.ndarray, y_base: np.ndarray) -> pd.DataFrame:
        N, H = Y_true.shape
        linhas = []
        for k in range(H):
            yt = Y_true[:, k]; yp = Y_pred[:, k]
            res = yp - yt
            mae = float(np.mean(np.abs(res)))
            rmse = AvaliacaoGraficos._rmse_np(yt, yp)
            bias = float(np.mean(res))
            corr = float(np.corrcoef(yt, yp)[0, 1]) if (np.std(yt) > 0 and np.std(yp) > 0) else np.nan
            s_true = np.sign(yt - y_base)
            s_pred = np.sign(yp - y_base)
            mask = (s_true != 0)
            dir_acc = float((s_true[mask] == s_pred[mask]).mean()) if mask.any() else np.nan
            linhas.append({"h": k+1, "N": int(N), "MAE": mae, "RMSE": rmse, "Bias": bias, "Corr": corr, "DirAcc": dir_acc})
        return pd.DataFrame(linhas)

    @staticmethod
    def metricas_estendidas(Y_true: np.ndarray,
                            Y_pred: np.ndarray,
                            y_base: np.ndarray,
                            Y_low: np.ndarray = None,
                            Y_high: np.ndarray = None,
                            set_name: str = "TEST",
                            tolerancias: Tuple[float, ...] = (0.2, 0.3, 0.5)) -> pd.DataFrame:
        assert Y_true.shape == Y_pred.shape, "Y_true e Y_pred com formas diferentes"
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
            corr = float(np.corrcoef(yt, yp)[0, 1]) if (np.std(yt) > 0 and np.std(yp) > 0) else np.nan
            smape = float(100.0 * np.mean(2.0 * np.abs(err) / (np.abs(yt) + np.abs(yp) + 1e-12)))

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
                prec = float(tp / (tp + fp)) if (tp + fp) > 0 else np.nan
                rec  = float(tp / (tp + fn)) if (tp + fn) > 0 else np.nan
                f1   = float(2*prec*rec/(prec+rec)) if (np.isfinite(prec) and np.isfinite(rec) and (prec+rec)>0) else np.nan
            else:
                prec = rec = f1 = np.nan

            hits = {f"Hit@{tol:.1f}": float(np.mean(np.abs(err) <= tol)) for tol in tolerancias}

            pi_cov = np.nan; pi_w = np.nan
            if Y_low is not None and Y_high is not None:
                yl = Y_low[:, k].astype(float); yh = Y_high[:, k].astype(float)
                pi_cov = float(np.mean((yt >= yl) & (yt <= yh)))
                pi_w   = float(np.mean(yh - yl))

            row = {"set": set_name, "h": int(k+1), "N": int(N),
                   "MAE": mae, "RMSE": rmse, "Bias": bias, "Corr": corr,
                   "DirAcc": dir_acc, "DirPrec": prec, "DirRec": rec, "DirF1": f1,
                   "sMAPE_%": smape, "PI_coverage": pi_cov, "PI_width": pi_w}
            row.update(hits)
            rows.append(row)

        return pd.DataFrame(rows)

    @staticmethod
    def diracc_global(Y_true: np.ndarray, Y_pred: np.ndarray, y_base: np.ndarray) -> float:
        s_true = np.sign(Y_true - y_base[:, None])
        s_pred = np.sign(Y_pred - y_base[:, None])
        mask = (s_true != 0)
        if not np.any(mask):
            return np.nan
        return float((s_true[mask] == s_pred[mask]).mean())

    @staticmethod
    def fan_chart(serie_hist: pd.Series,
                  y_pred_h: np.ndarray,
                  y_lower_h: np.ndarray = None,
                  y_upper_h: np.ndarray = None,
                  titulo: str = "AAO — Previsão com Incerteza",
                  ylabel: str = "AAO (índice padronizado)",
                  outfile: str = None,
                  hist_ultimos: int = 20,
                  anotar_pontos: bool = True,
                  cor_prev: str = "C0"):
        assert y_pred_h.ndim == 1, "y_pred_h deve ser vetor (H,)"
        H = len(y_pred_h)

        hist = serie_hist.tail(hist_ultimos)
        freq = (getattr(serie_hist.index, "freqstr", None) or pd.infer_freq(serie_hist.index) or "MS")
        last_ts = serie_hist.index[-1]
        future_idx = pd.date_range(start=last_ts, periods=H+1, freq=freq)[1:]

        if (y_lower_h is None) or (y_upper_h is None):
            half_band = np.full(H, max(0.05, np.nanstd(serie_hist.tail(60))*0.15))
            y_lower_h = y_pred_h - half_band
            y_upper_h = y_pred_h + half_band

        y_all = np.concatenate([hist.values, y_pred_h, y_lower_h, y_upper_h])
        y_min = float(np.nanmin(y_all)); y_max = float(np.nanmax(y_all))
        pad = max(0.1, 0.08 * (y_max - y_min if y_max > y_min else 1.0))
        y_min -= pad; y_max += pad
        y_range = (y_min, y_max)

        plt.figure(figsize=(12, 5.8))
        ax = plt.gca()
        for sp in ["top", "right"]:
            ax.spines[sp].set_visible(False)

        ax.plot(hist.index, hist.values, lw=2.0, label="Histórico", color="#444444", zorder=1)
        ax.fill_between(future_idx, y_lower_h, y_upper_h, alpha=0.18, label="Incerteza (q10–q90)", zorder=1)
        AvaliacaoGraficos._plot_points_with_labels(
            ax, future_idx, y_pred_h, color=cor_prev, label="Previsão", y_range=y_range, annotate=anotar_pontos
        )

        ax.axvline(hist.index[-1], linestyle=":", alpha=0.7, color="#666666", zorder=1)
        ax.text(hist.index[-1], y_max - 0.02*(y_max - y_min), "T0", ha="right", va="top", fontsize=8, color="#666666")

        ax.set_title(titulo)
        ax.set_ylabel(ylabel)
        ax.set_ylim(y_min, y_max)
        ax.grid(True, alpha=0.25, linestyle="--")
        ax.legend(frameon=False, ncol=2, fontsize=9, loc="upper left")

        plt.tight_layout()
        if outfile:
            plt.savefig(outfile, dpi=150); plt.close()
        else:
            plt.show()
    @staticmethod
    def fan_chart_multi_embeddings(
        serie_hist: pd.Series,
        preds_por_m: Dict[int, Dict[str, np.ndarray]],
        titulo: str = "AAO — Próximos passos (m base ±1)",
        ylabel: str = "AAO (índice padronizado)",
        outfile: str = None,
        hist_ultimos: int = 20,
        banda_m: Optional[int] = None,   # m cujo intervalo q10–q90 será desenhado
        base_m: Optional[int] = None,    # m “base” para ordenar/realçar na tabela
    ):
        import matplotlib.gridspec as gridspec

        # Paleta simples (você pode ajustar)
        cores      = {2: "#4E79A7", 3: "#E15759", 4: "#59A14F"}
        marcadores = {2: "o",       3: "s",       4: "^"}
        tamanhos   = {2: 58,        3: 74,        4: 58}
        lw_pontos  = 1.0

        # Índices de tempo (histórico + futuro)
        hist = serie_hist.tail(hist_ultimos)
        freq = (getattr(serie_hist.index, "freqstr", None) or pd.infer_freq(serie_hist.index) or "MS")
        H = len(next(iter(preds_por_m.values()))["y"])
        last_ts = serie_hist.index[-1]
        future_idx = pd.date_range(start=last_ts, periods=H+1, freq=freq)[1:]

        # Limites do eixo y
        vals = [hist.values]
        for m, d in preds_por_m.items():
            vals.append(d["y"])
            if banda_m is None or m == banda_m:
                if "lo" in d and "hi" in d:
                    vals.append(d["lo"]); vals.append(d["hi"])
        y_all = np.concatenate(vals)
        y_min = float(np.nanmin(y_all)); y_max = float(np.nanmax(y_all))
        pad = max(0.1, 0.08 * (y_max - y_min if y_max > y_min else 1.0))
        y_min -= pad; y_max += pad

        # Figura com gráfico + mini-tabela
        fig = plt.figure(figsize=(12.8, 7.2))
        gs = gridspec.GridSpec(nrows=2, ncols=1, height_ratios=[4.2, 1.0], hspace=0.18)
        ax = fig.add_subplot(gs[0, 0])
        ax_tbl = fig.add_subplot(gs[1, 0])
        ax.set_facecolor("#FBFBFB")
        for sp in ["top","right"]:
            ax.spines[sp].set_visible(False)

        # Histórico
        ax.plot(hist.index, hist.values, lw=2.2, color="#3F3F3F", label="Histórico", zorder=1)

        # Fan do membro banda_m (se existir)
        if banda_m in preds_por_m and "lo" in preds_por_m[banda_m] and "hi" in preds_por_m[banda_m]:
            cfan = cores.get(banda_m, "C0")
            ax.fill_between(
                future_idx,
                preds_por_m[banda_m]["lo"], preds_por_m[banda_m]["hi"],
                alpha=0.14, edgecolor="none",
                facecolor=cfan, label=f"Incerteza (q10–q90) m={banda_m}", zorder=1
            )

        # Ordem: base primeiro
        if base_m is not None and base_m in preds_por_m:
            ordem = [base_m] + [m for m in sorted(preds_por_m.keys()) if m != base_m]
        else:
            ordem = sorted(preds_por_m.keys())

        # Desenha cada membro
        for m in ordem:
            y = preds_por_m[m]["y"]
            cor = cores.get(m, "C0")
            mk  = marcadores.get(m, "o")
            sz  = tamanhos.get(m, 60)
            lab = preds_por_m[m].get("label", f"m={m}")

            ax.plot(
                future_idx, y,
                linestyle=(0,(3,2)), linewidth=2.0, alpha=0.80,
                color=cor, zorder=2
            )
            ax.scatter(
                future_idx, y,
                s=sz, marker=mk, zorder=3,
                facecolor=cor, edgecolor="black", linewidth=lw_pontos, alpha=0.95,
                label=lab
            )

        # Linha T0
        ax.axvline(hist.index[-1], linestyle=":", alpha=0.8, color="#666666", zorder=1)
        ax.text(hist.index[-1], y_max - 0.02*(y_max - y_min), "T0",
                ha="right", va="top", fontsize=8, color="#666666")

        # Títulos e eixos
        ax.set_title(titulo)
        ax.set_ylabel(ylabel)
        ax.set_ylim(y_min, y_max)
        ax.grid(True, alpha=0.28, linestyle="--")
        ax.legend(frameon=False, ncol=2, fontsize=9, loc="upper left")

        # ===== Tabela com valores previstos =====
        ax_tbl.axis("off")
        col_labels = [dt.strftime("%b/%y") for dt in future_idx]

        row_labels = []
        table_data = []
        row_colors = []
        for m in ordem:
            cor = cores.get(m, "black")
            base_tag = " (base)" if (base_m is not None and m == base_m) else ""
            row_labels.append(f"m={m}{base_tag}")
            table_data.append([f"{v:.2f}" for v in preds_por_m[m]["y"]])
            row_colors.append(cor)

        tbl = ax_tbl.table(
            cellText=table_data,
            rowLabels=row_labels,
            colLabels=col_labels,
            loc="center",
            cellLoc="center",
            colLoc="center"
        )
        tbl.auto_set_font_size(False)
        tbl.set_fontsize(9)
        tbl.scale(1.0, 1.25)

        # Cabeçalho
        ncols = len(col_labels)
        for j in range(ncols):
            cell = tbl[(0, j)]
            cell.set_facecolor("#F1F3F5")
            cell.get_text().set_fontweight("bold")

        # Cor nas linhas
        for i, cor in enumerate(row_colors, start=1):
            lbl_cell = tbl[(i, -1)]
            lbl_cell.get_text().set_color(cor)
            lbl_cell.get_text().set_fontweight("bold")
            for j in range(ncols):
                c = tbl[(i, j)]
                c.get_text().set_color(cor)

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
    def backtests_h6(serie: pd.Series, datas_inicio: pd.DatetimeIndex,
                     Y_true: np.ndarray, Y_pred: np.ndarray,
                     outdir: str, top_n: int = 5, hist_ultimos: int = 20,
                     horizonte: int = 6, titulo_prefixo: str = ""):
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
            yt = Y_true[ix, :]; yp = Y_pred[ix, :]; err_h = float(yt[h_idx] - yp[h_idx])
            plt.figure(figsize=(11, 4.6))
            plt.plot(hist.index, hist.values, lw=2, label="Histórico")
            plt.plot(future_idx, yt, lw=2, label=f"Verdadeiro (1..{horizonte})")
            plt.plot(future_idx, yp, lw=2, marker="o", ms=4, label=f"Previsto (1..{horizonte})")
            plt.axvline(t0, linestyle=":", alpha=0.6)
            plt.title(
                f"{titulo_prefixo} {tag} #{rank} — t0={t0.date()} | |err t+{horizonte}|={abs(err_h):.3f} "
                f"(true={yt[h_idx]:.2f}, pred={yp[h_idx]:.2f})"
            )
            plt.ylabel("AAO (índice)"); plt.grid(True, alpha=0.25, linestyle="--"); plt.legend(frameon=False); plt.tight_layout()
            fname = os.path.join(outdir, f"{tag.lower()}_{rank:02d}_t0_{t0.date()}_t{horizonte}.png")
            plt.savefig(fname, dpi=150); plt.close()

        for r, ix in enumerate(melhores_idx, start=1): _plot_case(ix, "MELHOR", r)
        for r, ix in enumerate(piores_idx, start=1):   _plot_case(ix, "PIOR", r)

    @staticmethod
    def plot_metricas_vs_h(df_ext: pd.DataFrame, outdir: str, prefix: str = "TEST"):
        os.makedirs(outdir, exist_ok=True)
        d = df_ext[df_ext["set"] == prefix].sort_values("h")

        plt.figure(figsize=(7, 4))
        plt.plot(d["h"], d["MAE"], marker="o", label="MAE")
        plt.plot(d["h"], d["RMSE"], marker="o", label="RMSE")
        plt.xlabel("Horizonte (mês)"); plt.ylabel("Erro"); plt.title(f"{prefix}: Erro por horizonte")
        plt.grid(True, alpha=0.25, linestyle="--"); plt.legend(frameon=False)
        plt.tight_layout(); plt.savefig(os.path.join(outdir, f"{prefix.lower()}_erro_vs_h.png"), dpi=150); plt.close()

        plt.figure(figsize=(7, 4))
        plt.plot(d["h"], d["DirAcc"], marker="o", label="DirAcc")
        if "DirF1" in d.columns:
            plt.plot(d["h"], d["DirF1"], marker="o", label="DirF1")
        plt.ylim(0, 1)
        plt.xlabel("Horizonte (mês)"); plt.ylabel("Score"); plt.title(f"{prefix}: Direção por horizonte")
        plt.grid(True, alpha=0.25, linestyle="--"); plt.legend(frameon=False)
        plt.tight_layout(); plt.savefig(os.path.join(outdir, f"{prefix.lower()}_direcao_vs_h.png"), dpi=150); plt.close()

        tol_cols = [c for c in d.columns if c.startswith("Hit@")]
        if tol_cols:
            plt.figure(figsize=(7, 4))
            for c in tol_cols:
                plt.plot(d["h"], d[c], marker="o", label=c)
            plt.ylim(0, 1)
            plt.xlabel("Horizonte (mês)"); plt.ylabel("Proporção")
            plt.title(f"{prefix}: Acurácia absoluta por tolerância")
            plt.grid(True, alpha=0.25, linestyle="--"); plt.legend(frameon=False, ncol=min(3, len(tol_cols)))
            plt.tight_layout(); plt.savefig(os.path.join(outdir, f"{prefix.lower()}_hit_rates_vs_h.png"), dpi=150); plt.close()

        if "PI_coverage" in d.columns:
            plt.figure(figsize=(7, 4))
            plt.plot(d["h"], d["PI_coverage"], marker="o", label="Cobertura q10–q90")
            plt.axhline(0.80, ls="--", alpha=0.5)
            plt.ylim(0, 1)
            plt.xlabel("Horizonte (mês)"); plt.ylabel("Proporção")
            plt.title(f"{prefix}: Cobertura do intervalo preditivo")
            plt.grid(True, alpha=0.25, linestyle="--"); plt.legend(frameon=False)
            plt.tight_layout(); plt.savefig(os.path.join(outdir, f"{prefix.lower()}_coverage_vs_h.png"), dpi=150); plt.close()

    @staticmethod
    def boxplot_erros_por_h(Y_true: np.ndarray, Y_pred: np.ndarray, outdir: str, prefix: str = "TEST"):
        os.makedirs(outdir, exist_ok=True)
        H = Y_true.shape[1]
        erros = [ (Y_pred[:, k] - Y_true[:, k]).astype(float) for k in range(H) ]
        labels = [f"h{k+1}" for k in range(H)]

        plt.figure(figsize=(max(6, 1.1*H), 4))
        try:
            plt.boxplot(erros, tick_labels=labels, showfliers=False)
        except TypeError:
            plt.boxplot(erros, labels=labels, showfliers=False)

        plt.axhline(0, ls="--", alpha=0.6)
        plt.xlabel("Horizonte"); plt.ylabel("Erro (prev − verdadeiro)")
        plt.title(f"{prefix}: distribuição de erros por horizonte")
        plt.tight_layout()
        plt.savefig(os.path.join(outdir, f"{prefix.lower()}_boxplot_erros.png"), dpi=150)
        plt.close()


# =========================
# ======== PIPELINE =======
# =========================
class PipelineAAO:
    """Orquestra o fluxo do experimento para AAO (diário → mensal) mantendo a metodologia original."""

    def __init__(self, cfg: Configuracao):
        self.cfg = cfg
        os.makedirs(cfg.pasta_saidas, exist_ok=True)

    def rodar(self) -> Dict[str, Any]:
        # 1) Série (diário → mensal)
        serie = LeitorSerie.ler_serie_aao_mensal(self.cfg)

        # 2) τ por MI e embedding
        tau, im = InfoMutua.otimizar_tau_por_MI(serie, self.cfg)
        m = self.cfg.embedding_m_fixo
        X_embed, datas_embed = EngenheiroAtributos.construir_embedding(serie, tau=tau, m=m)

        # 3) Features endógenas
        df_feat = EngenheiroAtributos.features_basicas(serie)

        # 4) RQA deslizante
        df_rqa = RQA.rolling(serie, self.cfg) if self.cfg.rqa_habilitar else pd.DataFrame(index=serie.index)

        # 5) Alinhamento e base final
        feats = df_feat.join(df_rqa, how="left") if not df_rqa.empty else df_feat.copy()
        feats = feats.reindex(datas_embed).dropna()
        n = min(X_embed.shape[0], feats.shape[0])
        X_embed = X_embed[-n:]; feats = feats.iloc[-n:]; datas_embed = datas_embed[-n:]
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

        # 12) Classificador direcional (treinado no TREINO)
        clf = ClassificadorDirecional(self.cfg)
        clf.treinar(X_trn, y_dir_trn, pesos=w_trn)
        p_dir_val = clf.prever_prob(X_val)
        p_dir_tst = clf.prever_prob(X_tst)

        # 13) Métricas agregadas TEST
        mae = mean_absolute_error(Y_tst.reshape(-1), Y_pred_tst.reshape(-1)) if len(Y_tst) else np.nan
        rmse = Util.rmse(Y_tst.reshape(-1), Y_pred_tst.reshape(-1)) if len(Y_tst) else np.nan
        print(f"[TEST] Árvores | τ={tau}, m={m} | MAE={mae:.3f}, RMSE={rmse:.3f}")

        if len(p_dir_tst):
            dir_acc_tst = float(((p_dir_tst >= 0.5).astype(int) == y_dir_tst).mean())
            print(f"[TEST] Directional Accuracy (t+1) (th=0.5): {dir_acc_tst:.3f}")

        th_otimo = ClassificadorDirecional.otimizar_threshold(p_dir_val, y_dir_val) if len(p_dir_val) else 0.5
        if len(p_dir_tst) >= 2:
            dir_pred_tst = (p_dir_tst >= th_otimo).astype(int)
            tp_true = (y_dir_tst[1:] != y_dir_tst[:-1]).astype(int)
            tp_pred = (dir_pred_tst[1:] != dir_pred_tst[:-1]).astype(int)
            mlen = min(len(tp_true), len(tp_pred))
            if mlen > 0:
                p_, r_, f_ = precision_recall_fscore_support(tp_true[-mlen:], tp_pred[-mlen:], average="binary", zero_division=0)[:3]
            else:
                p_ = r_ = f_ = 0.0
            print(f"[TEST] Turning-Point F1={f_:.3f} (P={p_:.3f}, R={r_:.3f}) | th*={th_otimo:.2f}")
        else:
            th_otimo = 0.5

        # 14) Diagnóstico IM (gráfico)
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

        # 15) CSVs de previsões (VAL/TEST)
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

        # 16) Gráficos simples (teste)
        passos_plot = [1, 3, 6, 9, 12]
        for passo in [p for p in passos_plot if p <= self.cfg.horizonte]:
            plt.figure()
            plt.plot(df_true_tst[f"y{passo}"], label="Verdadeiro")
            plt.plot(df_pred_tst[f"t+{passo}"], label="Previsto (ponto)")
            plt.fill_between(df_pred_tst.index, df_low_tst[f"t+{passo}"], df_high_tst[f"t+{passo}"],
                             alpha=0.20, label="Incerteza (q10–q90)")
            plt.xlabel("Tempo (mês da janela)"); plt.ylabel("AAO (índice)")
            plt.title(f"Teste: previsão t+{passo}")
            plt.legend(); plt.tight_layout()
            plt.savefig(os.path.join(self.cfg.pasta_saidas, f"comparacao_t+{passo}.png"), dpi=150); plt.close()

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
# =========== MAIN ========
# =========================
if __name__ == "__main__":
    CFG = Configuracao()
    base_m = CFG.embedding_m_fixo  # <<< m BASE dinâmico

    # roda o pipeline com o m base
    pipeline = PipelineAAO(CFG)
    res = pipeline.rodar()

    # --- Fan chart (one-shot) do m base ---
    serie  = res["serie"]
    X_full = res["X_full"]
    modelos: ModelosArvore = res["modelos"]

    X_ult = X_full[-1:].astype(float)
    Y_mu_ult, Y_lo_ult, Y_hi_ult = modelos.prever(X_ult)
    y_pred_h = Y_mu_ult.flatten()
    y_low_h  = Y_lo_ult.flatten()
    y_high_h = Y_hi_ult.flatten()

    # AvaliacaoGraficos.fan_chart(
    #     serie_hist=serie,
    #     y_pred_h=y_pred_h,
    #     y_lower_h=y_low_h,
    #     y_upper_h=y_high_h,
    #     titulo=f"AAO — Próximos {CFG.horizonte} passos (m base={base_m})",
    #     ylabel="AAO (índice padronizado)",
    #     outfile=os.path.join(CFG.pasta_saidas, f"forecast_fan_arvores_m{base_m}.png"),
    #     hist_ultimos=20,
    #     anotar_pontos=True
    # )

    # --- Suite de erro & direção (teste) ---
    datas_tst = res["datas_tst"]
    Y_tst, Y_pred_tst = res["Y_tst"], res["Y_pred_tst"]
    y_base = serie.reindex(datas_tst).values

    dfm = AvaliacaoGraficos.metricas_por_horizonte(Y_tst, Y_pred_tst, y_base)
    dfm.to_csv(os.path.join(CFG.pasta_saidas, "metrics_por_horizonte.csv"), index=False)

    if len(res["p_dir_tst"]):
        AvaliacaoGraficos.plot_dir_suite(res["y_dir_tst_true"], res["p_dir_tst"], CFG.pasta_saidas, "Teste —")

    # --- Métricas detalhadas por horizonte (VAL & TEST) e gráficos resumidos ---
    H_eval = min(CFG.horizonte, 12)
    y_base_val  = serie.reindex(res["datas_val"]).values[:len(res["Y_val"])]
    y_base_test = serie.reindex(res["datas_tst"]).values[:len(res["Y_tst"])]

    df_val_ext = AvaliacaoGraficos.metricas_estendidas(
        Y_true=res["Y_val"][:, :H_eval],
        Y_pred=res["Y_pred_val"][:, :H_eval],
        y_base=y_base_val,
        Y_low=res["Y_low_val"][:, :H_eval],
        Y_high=res["Y_high_val"][:, :H_eval],
        set_name="VAL"
    )
    df_test_ext = AvaliacaoGraficos.metricas_estendidas(
        Y_true=res["Y_tst"][:, :H_eval],
        Y_pred=res["Y_pred_tst"][:, :H_eval],
        y_base=y_base_test,
        Y_low=res["Y_low_tst"][:, :H_eval],
        Y_high=res["Y_high_tst"][:, :H_eval],
        set_name="TEST"
    )

    df_val_ext.to_csv(os.path.join(CFG.pasta_saidas, "metrics_ext_por_horizonte_VAL.csv"), index=False)
    df_test_ext.to_csv(os.path.join(CFG.pasta_saidas, "metrics_ext_por_horizonte_TEST.csv"), index=False)
    pd.concat([df_val_ext, df_test_ext], ignore_index=True).to_csv(
        os.path.join(CFG.pasta_saidas, "metrics_ext_por_horizonte_ALL.csv"), index=False
    )

    AvaliacaoGraficos.plot_metricas_vs_h(df_test_ext, CFG.pasta_saidas, prefix="TEST")
    AvaliacaoGraficos.boxplot_erros_por_h(res["Y_tst"][:, :H_eval], res["Y_pred_tst"][:, :H_eval], CFG.pasta_saidas, prefix="TEST")

    # --- Backtests t+H (val + teste) ---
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

    # === Forecast comparativo (m base ±1) no mesmo gráfico + métricas no rótulo ===
    def _glob_metrics(res_local, serie_local):
        Y_tst_ = res_local["Y_tst"]
        Y_pred_tst_ = res_local["Y_pred_tst"]
        datas_tst_ = res_local["datas_tst"]
        if len(Y_tst_) == 0:
            return np.nan, np.nan, np.nan
        y_base_test_ = serie_local.reindex(datas_tst_).values[:len(Y_tst_)]
        mae_ = mean_absolute_error(Y_tst_.ravel(), Y_pred_tst_.ravel())
        rmse_ = Util.rmse(Y_tst_.ravel(), Y_pred_tst_.ravel())
        diracc_ = AvaliacaoGraficos.diracc_global(Y_tst_, Y_pred_tst_, y_base_test_)
        return mae_, rmse_, diracc_

    def _pack_preds(res_m: Dict[str, Any], m_rotulo: int, tag: str) -> Dict[str, np.ndarray]:
        X_ult_m = res_m["X_full"][-1:].astype(float)
        Y_mu_m, Y_lo_m, Y_hi_m = res_m["modelos"].prever(X_ult_m)
        mae_m, rmse_m, dir_m = _glob_metrics(res_m, res_m["serie"])
        return {
            "y": Y_mu_m.flatten(),
            "lo": Y_lo_m.flatten(),
            "hi": Y_hi_m.flatten(),
            "label": f"{tag}  •  MAE={mae_m:.2f}  RMSE={rmse_m:.2f}  DirAcc={dir_m:.2f}"
        }

    preds_por_m: Dict[int, Dict[str, np.ndarray]] = {}
    preds_por_m[base_m] = _pack_preds(res, base_m, f"m={base_m} (BASE)")

    cand_ms = [base_m-1, base_m+1]
    sens_list = [m for m in cand_ms if m in (2,3,4)]
    for mm in sens_list:
        cfg_m = replace(CFG, embedding_m_fixo=mm, pasta_saidas=os.path.join(CFG.pasta_saidas, f"m{mm}"))
        res_m = PipelineAAO(cfg_m).rodar()
        rel = "m-1" if mm == base_m-1 else "m+1"
        preds_por_m[mm] = _pack_preds(res_m, mm, f"m={mm} (sens. {rel})")

    # Fan chart comparativo (usa fan do m base)
    # Reaproveitamos a função 'fan_chart' para desenhar cada membro separadamente? Aqui mantemos apenas o do m base.
    # Se quiser o comparativo completo com tabela, podemos portar a versão "multi_embeddings" depois.
    # Fan chart comparativo (3 curvas) — usa o fan do m base
    AvaliacaoGraficos.fan_chart_multi_embeddings(
        serie_hist=serie,
        preds_por_m=preds_por_m,                 # contém m=base e (opcional) m±1
        titulo=f"AAO — Próximos {CFG.horizonte} passos (BASE=m={base_m}; sens=m±1)",
        ylabel="AAO (índice padronizado)",
        outfile=os.path.join(CFG.pasta_saidas, f"forecast_fan_arvores_MULTI_base_m{base_m}.png"),
        hist_ultimos=20,
        banda_m=base_m,
        base_m=base_m
    )

