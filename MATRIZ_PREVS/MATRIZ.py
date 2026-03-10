# -*- coding: utf-8 -*-
"""
MATRIZ.py — PREVS: Sensibilidades por ENA com MLT_ENA (peso por posto),
relatório com %MLT (semanal e média do mês) e matrizes SE/S.

Entradas (/in):
  - prevs.rvX (ex.: prevs.rv0)
  - POSTOS.xlsx  [POSTO, SUB ∈ {SE,S,N,NE}, PROD]
  - MLT_ENA.xlsx [POSTO (ou COD) x (JAN..DEZ)] OU [POSTO, MES, MLT_ENA] — valores JÁ em ENA
  - SENSIBILIDADES.xlsx (opcional; 25 linhas, colunas SE,S,N,NE em fração; ex.: 0.05 p/ +5%)

Saídas (/out):
  - prevs-01.rvX .. prevs-25.rvX  (largura fixa: IDX=6, POSTO=5, semanas=10; alinhado à direita)
  - relatorio_percentual_MLT.csv
  - audit_pesos_XX.csv (por cenário)
  - matriz_SE_<prevs>.png, matriz_S_<prevs>.png, matriz_SES_<prevs>.png

Requisitos:
    pip install pandas openpyxl matplotlib
"""

import os, re, sys, tkinter as tk
from tkinter import ttk, messagebox
from datetime import date, timedelta, datetime
import pandas as pd
import numpy as np

# Matplotlib apenas para salvar PNGs (sem abrir janelas)
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

# ---------------- Pastas ---------------- #
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
IN_DIR   = os.path.join(BASE_DIR, "in")
OUT_DIR  = os.path.join(BASE_DIR, "out")
os.makedirs(IN_DIR, exist_ok=True)
os.makedirs(OUT_DIR, exist_ok=True)

POSTOS_PATH   = os.path.join(IN_DIR, "POSTOS.xlsx")
MLT_ENA_PATH  = os.path.join(IN_DIR, "MLT_ENA.xlsx")
SENS_PATH     = os.path.join(IN_DIR, "SENSIBILIDADES.xlsx")

VALID_SUBS = ["SE", "S", "N", "NE"]

# ===== [NOVO] Viés sistemático de 3pp no MÓDULO, preservando o sinal do delta =====
SENS_SYSTEMATIC_BIAS = 0.03  # 3 pontos percentuais

def _adjust_delta_with_bias(delta: float, bias: float = SENS_SYSTEMATIC_BIAS) -> float:
    """
    Aplica viés sistemático aumentando o módulo do delta,
    preservando o sinal e impedindo mudança de sinal.

    Regras:
      - delta > 0  → tenta delta + bias, mas não deixa ficar < 0
      - delta < 0  → tenta delta - bias, mas não deixa ficar > 0
      - delta == 0 → não ajusta
    """
    if delta > 0:
        adjusted = delta + bias
        return adjusted if adjusted > 0 else delta

    elif delta < 0:
        adjusted = delta - bias
        return adjusted if adjusted < 0 else delta

    else:
        return delta


# ---------------- Parser numérico robusto (pt/BR/en) ---------------- #
def parse_num_br_any(x):
    """Converte strings pt/BR e en para float (lida com vírgula, ponto e milhar)."""
    if pd.isna(x): return 0.0
    s = str(x).strip()
    if s == "": return 0.0
    has_dot, has_comma = "." in s, "," in s
    if has_dot and has_comma:
        s = s.replace(".", "").replace(",", ".")
    elif has_comma:
        s = s.replace(",", ".")
    try:
        return float(s)
    except:
        return 0.0

# ---------------- Utils PREVS ---------------- #
def list_prevs_candidates():
    """
    Lista arquivos PREVS no /in do tipo PREVS.RV{n}, aceitando variações de caixa.
    Ordena pelo número do RV (crescente) e retorna apenas os nomes.
    Ex.: PREVS.RV0, prevs.rv6, PREVS.RV10
    """
    pat = re.compile(r"(?i)^\s*prevs\.rv(\d+)\s*$")
    found = []
    for fname in os.listdir(IN_DIR):
        m = pat.match(fname.strip())
        if m:
            rvnum = int(m.group(1))
            found.append((rvnum, fname))
    # ordena por RV; mantém o nome original
    return [fname for _, fname in sorted(found, key=lambda t: t[0])]


def _first_nonempty_line(path):
    with open(path, "r", encoding="utf-8", errors="ignore") as f:
        for line in f:
            if line.strip():
                return line.rstrip("\n")
    raise ValueError("Arquivo PREVS vazio.")

def load_prevs(path):
    """Lê PREVS (colunas separadas por espaço) e devolve df + nomes das colunas inferidos."""
    ref = _first_nonempty_line(path)
    n_tokens = len(re.findall(r"\S+", ref))
    if n_tokens < 3:
        raise ValueError("Formato inesperado: menos de 3 colunas.")
    colnames = ["IDX", "POSTO"] + [f"W{i}" for i in range(1, n_tokens - 1)]
    df = pd.read_csv(path, sep=r"\s+", engine="python", header=None, names=colnames,
                     dtype={0: str, 1: int})
    for c in colnames[2:]:
        df[c] = pd.to_numeric(df[c], errors="coerce").fillna(0).astype(int)
    return df, colnames

# ---------------- POSTOS.xlsx ---------------- #
def load_postos(path):
    if not os.path.exists(path):
        raise FileNotFoundError(f"POSTOS.xlsx não encontrado em: {path}")
    df = pd.read_excel(path)
    norm = lambda c: str(c).strip().upper()
    df.columns = [norm(c) for c in df.columns]
    need = {"POSTO", "SUB", "PROD"}
    if not need.issubset(df.columns):
        raise ValueError(f"POSTOS.xlsx precisa conter colunas: POSTO, SUB, PROD. Encontrei: {list(df.columns)}")
    df["POSTO"] = pd.to_numeric(df["POSTO"], errors="coerce").astype("Int64")
    df["SUB"]   = df["SUB"].astype(str).str.strip().str.upper()
    df["PROD"]  = df["PROD"].apply(parse_num_br_any).astype(float)
    out = df.loc[df["POSTO"].notna(), ["POSTO","SUB","PROD"]].drop_duplicates()
    out["POSTO"] = out["POSTO"].astype(int)
    out = out[out["SUB"].isin(VALID_SUBS)]
    return out

# ---------------- MLT_ENA.xlsx ---------------- #
def load_mlt_ena(path):
    """
    Aceita:
      • largo: [POSTO (ou COD), JAN..DEZ]  (valores já em ENA)
      • longo: [POSTO, MES, MLT_ENA]      (ou qualquer nome de valor)
    Retorna DF com colunas: POSTO, MES, MLT_ENA
    """
    if not os.path.exists(path):
        raise FileNotFoundError(f"MLT_ENA.xlsx não encontrado em: {path}")
    df = pd.read_excel(path)
    norm = lambda c: str(c).strip().upper()
    df.columns = [norm(c) for c in df.columns]
    if "POSTO" not in df.columns and "COD" in df.columns:
        df = df.rename(columns={"COD":"POSTO"})
    # formato longo?
    if "POSTO" in df.columns and ("MES" in df.columns or "MÊS" in df.columns):
        mcol = "MES" if "MES" in df.columns else "MÊS"
        cand_vals = [c for c in df.columns if c not in {"POSTO", mcol}]
        if not cand_vals:
            raise ValueError("MLT_ENA.xlsx (longo) sem coluna de valores.")
        vcol = cand_vals[0]
        out = df.rename(columns={mcol:"MES", vcol:"MLT_ENA"})[["POSTO","MES","MLT_ENA"]].copy()
        out["MLT_ENA"] = out["MLT_ENA"].apply(parse_num_br_any).astype(float)
        out["POSTO"]   = pd.to_numeric(out["POSTO"], errors="coerce").astype("Int64")
        out["MES"]     = pd.to_numeric(out["MES"], errors="coerce").astype("Int64")
        out = out.dropna(subset=["POSTO","MES"]).astype({"POSTO":int,"MES":int})
        return out
    # formato largo JAN..DEZ
    month_map = {"JAN":1,"FEV":2,"MAR":3,"ABR":4,"MAI":5,"JUN":6,"JUL":7,"AGO":8,"SET":9,"OUT":10,"NOV":11,"DEZ":12,
                 "1":1,"2":2,"3":3,"4":4,"5":5,"6":6,"7":7,"8":8,"9":9,"10":10,"11":11,"12":12}
    if "POSTO" not in df.columns:
        raise ValueError("MLT_ENA.xlsx precisa ter POSTO (ou COD).")
    month_cols = [c for c in df.columns if c in month_map]
    if not month_cols:
        raise ValueError("MLT_ENA.xlsx (largo) precisa de meses (JAN..DEZ ou 1..12).")
    melt = df.melt(id_vars=["POSTO"], value_vars=month_cols, var_name="MESLAB", value_name="MLT_ENA")
    melt["MES"] = melt["MESLAB"].map(month_map).astype(int)
    melt["MLT_ENA"] = melt["MLT_ENA"].apply(parse_num_br_any).astype(float)
    melt["POSTO"] = pd.to_numeric(melt["POSTO"], errors="coerce").astype("Int64")
    melt = melt.dropna(subset=["POSTO"]).astype({"POSTO":int})
    return melt[["POSTO","MES","MLT_ENA"]]

# ---------------- Sensibilidades ---------------- #
def default_sens_25():
    # grid 5x5 típico para SE (linhas) e S (colunas)
    vals_se = [-0.10]*5 + [-0.05]*5 + [0.00]*5 + [0.05]*5 + [0.10]*5
    vals_s  = [-0.20,-0.10,0.00,0.10,0.20]*5
    return pd.DataFrame({"SE": vals_se, "S": vals_s, "N": 0.0, "NE": 0.0})

def load_sens(path):
    if not os.path.exists(path):
        return default_sens_25()
    df = pd.read_excel(path)
    need = ["SE","S","N","NE"]
    for c in need:
        if c not in df.columns: df[c] = 0.0
    df = df[need].apply(pd.to_numeric, errors="coerce").fillna(0.0)
    if len(df) < 25:
        df = pd.concat([df, pd.DataFrame(0.0, index=range(25-len(df)), columns=need)], ignore_index=True)
    return df.iloc[:25, :].reset_index(drop=True)

def save_sens(df):
    df.to_excel(SENS_PATH, index=False)

# ---------------- Semanas operativas (sáb→sex) ---------------- #
def first_friday(year, month):
    d = date(year, month, 1)
    while d.weekday() != 4:  # 0=Mon ... 4=Fri
        d += timedelta(days=1)
    return d

def operational_weeks(year, month, n_weeks=6):
    """
    Semana 1: sábado anterior ao 1º Friday -> esse Friday
    Demais: blocos sáb→sex
    Retorna [(start, end, {mes:int -> fração_dias/7}), ...]
    """
    fri = first_friday(year, month)
    start1 = fri - timedelta(days=6)
    weeks = []
    for i in range(n_weeks):
        start = start1 + timedelta(days=7*i)
        end   = start + timedelta(days=6)
        counts = {}
        d = start
        for _ in range(7):
            m = d.month
            counts[m] = counts.get(m, 0) + 1
            d += timedelta(days=1)
        fracs = {m: counts[m]/7.0 for m in counts}
        weeks.append((start, end, fracs))
    return weeks

def compute_frac_mes_list(year, month, week_cols):
    weeks = operational_weeks(year, month, n_weeks=len(week_cols))
    return [fr.get(month, 0.0) for (_,_,fr) in weeks]

def days_in_month(year, month):
    if month == 12:
        return (date(year+1, 1, 1) - date(year, month, 1)).days
    else:
        return (date(year, month+1, 1) - date(year, month, 1)).days

# ---------------- ENA base e MLT_ENA ---------------- #
def compute_ENA_base_mes_por_posto(df_prevs, df_postos, week_cols, year, month):
    """
    ENA_BASE_mês por posto (média mensal coerente com a linha MES):
      ENA_BASE_mês_p = [ Σ_k ( vaz_k * PROD_p ) * dias_no_mês_na_semana_k ] / dias_do_mês
    Se PROD==0 => ENA_BASE=0.
    """
    # dias do mês presentes em cada semana (inteiros 0..7)
    weeks = operational_weeks(year, month, n_weeks=len(week_cols))
    dias_no_mes_semana = [int(round(fr.get(month, 0.0) * 7.0)) for (_,_,fr) in weeks]
    dias_mes_total = days_in_month(year, month)

    m = df_prevs.merge(df_postos, on="POSTO", how="left")
    m["PROD"] = pd.to_numeric(m["PROD"], errors="coerce").fillna(0.0)

    # acumula por posto
    ena_sum = {}
    for _, row in m.iterrows():
        posto = int(row["POSTO"])
        prod  = float(row["PROD"])
        if posto not in ena_sum:
            ena_sum[posto] = 0.0
        if prod <= 0.0:
            continue
        acc = 0.0
        for idx, wk in enumerate(week_cols):
            q = float(row[wk])
            dias = dias_no_mes_semana[idx]
            if dias > 0:
                acc += (q * prod) * dias
        ena_sum[posto] += acc

    # normaliza pela quantidade de dias do mês => média mensal
    out_idx, out_vals = [], []
    for p in m["POSTO"].drop_duplicates().astype(int).tolist():
        base = ena_sum.get(p, 0.0)
        base = (base / dias_mes_total) if dias_mes_total > 0 else 0.0
        out_idx.append(p); out_vals.append(base)
    return pd.Series(out_vals, index=out_idx)

def compute_MLT_ENA_mes_por_posto(df_postos, mlt_ena_df, mes):
    """
    MLT_ENA mensal por posto (já em ENA) — pega direto de MLT_ENA.xlsx.
    """
    pivot = mlt_ena_df.pivot_table(index="POSTO", columns="MES", values="MLT_ENA", aggfunc="first").fillna(0.0)
    idx = []; vals = []
    for _, r in df_postos.iterrows():
        p = int(r["POSTO"])
        val = float(pivot.loc[p, mes]) if (p in pivot.index and mes in pivot.columns) else 0.0
        idx.append(p); vals.append(val)
    return pd.Series(vals, index=idx)

def compute_pesos_por_posto(df_prevs, df_postos, mlt_ena_df, year, month, week_cols):
    """
    Pré-cálculos para os PESOS (por posto). Retorna:
      - ena_base_mes_posto (Series)  [média mensal coerente com o relatório MES]
      - mlt_ena_mes_posto  (Series)  [mensal a partir do MLT_ENA.xlsx]
      - sub_map (posto -> SUB)
      - dias_no_mes_semana (lista com os dias do mês em cada semana, se precisar)
    """
    ena_base = compute_ENA_base_mes_por_posto(df_prevs, df_postos, week_cols, year, month)
    mlt_ena  = compute_MLT_ENA_mes_por_posto(df_postos, mlt_ena_df, month)
    sub_map  = df_postos.set_index("POSTO")["SUB"].to_dict()
    weeks = operational_weeks(year, month, n_weeks=len(week_cols))
    dias_no_mes_semana = [int(round(fr.get(month, 0.0)*7.0)) for (_,_,fr) in weeks]
    return ena_base, mlt_ena, sub_map, dias_no_mes_semana

def apply_pesos(df_prevs, df_postos, pesos_por_posto, week_cols):
    """
    Aplica PESO_p (float) a todas as semanas do posto p. Arredonda p/ inteiro.
    """
    df = df_prevs.merge(df_postos, on="POSTO", how="left")
    for p, w in pesos_por_posto.items():
        if w == 1.0: continue
        mask = df["POSTO"].eq(p)
        if mask.any():
            df.loc[mask, week_cols] = (df.loc[mask, week_cols].astype(float) * w).round(0).astype(int)
    return df.drop(columns=["SUB","PROD"])

# ---------------- ENA e MLT_ENA para Relatório ---------------- #
def compute_ENA_weekly_by_sub(df_prevs_like, df_postos, week_cols):
    """
    ENA semanal por SUB (vazão × PROD). PROD==0 ⇒ ENA==0.
    """
    m = df_prevs_like.merge(df_postos, on="POSTO", how="left")
    m["PROD"] = pd.to_numeric(m["PROD"], errors="coerce").fillna(0.0)
    res = {sub: pd.Series([0.0]*len(week_cols), index=week_cols, dtype="float64")
           for sub in VALID_SUBS}
    for sub in VALID_SUBS:
        mask = m["SUB"].eq(sub)
        if mask.any():
            block = m.loc[mask, week_cols].astype(float).multiply(m.loc[mask, "PROD"].values.reshape(-1,1))
            res[sub] = block.sum(axis=0)
    return res

def compute_MLT_ENA_weekly_by_sub(df_postos, mlt_ena_df, year, month, week_cols):
    """
    MLT_ENA semanal por SUB:
      Para cada semana (sáb→sex) e para cada posto p:
        MLT_ENA_p_semana = Σ_m [ MLT_ENA(p, m) * frac_semana_no_mes[m] ]
      Depois soma por SUB.
    Também retorna 'mlt_month_by_sub' = soma MENSAL (apenas do mês de estudo) por SUB,
    para a linha "MES" do relatório.
    """
    pivot = mlt_ena_df.pivot_table(index="POSTO", columns="MES", values="MLT_ENA", aggfunc="first").fillna(0.0)
    weeks = operational_weeks(year, month, n_weeks=len(week_cols))
    res = {sub: pd.Series([0.0]*len(week_cols), index=week_cols, dtype="float64") for sub in VALID_SUBS}
    for wi, (_, _, fr) in enumerate(weeks):
        for _, row in df_postos.iterrows():
            posto = int(row["POSTO"]); sub = row["SUB"]
            eff = 0.0
            if posto in pivot.index:
                for m, w in fr.items():
                    if m in pivot.columns:
                        eff += float(pivot.loc[posto, m]) * float(w)
            res[sub].iat[wi] += eff
    # Soma mensal por SUB (mês de estudo)
    mlt_month_by_sub = {sub: 0.0 for sub in VALID_SUBS}
    for _, row in df_postos.iterrows():
        posto = int(row["POSTO"]); sub = row["SUB"]
        v = float(pivot.loc[posto, month]) if (posto in pivot.index and month in pivot.columns) else 0.0
        mlt_month_by_sub[sub] += v
    return res, mlt_month_by_sub

# ---------------- Gráficos de matriz SE×S (%MLT mensal) ---------------- #
def plot_matrix_percent(prevs_name, df_sens, map_se_val_to_row, map_s_val_to_col, values, title, out_path):
    """
    values: dict[(se_val, s_val)] -> %MLT_mensal (float)
    Cria heatmap 5x5 com anotações do cenário (01..25) quando disponível.
    """
    se_vals = sorted(map_se_val_to_row.keys())
    s_vals  = sorted(map_s_val_to_col.keys())
    n = len(se_vals); m = len(s_vals)
    mat = np.full((n, m), np.nan)
    mat_label = [["" for _ in range(m)] for __ in range(n)]
    pair_to_idx = {(float(row.SE), float(row.S)): idx+1 for idx, row in df_sens.reset_index(drop=True).iterrows()}
    for se in se_vals:
        for s in s_vals:
            r = map_se_val_to_row[se]; c = map_s_val_to_col[s]
            mat[r, c] = values.get((se, s), np.nan)
            cid = pair_to_idx.get((se, s))
            if cid is not None:
                mat_label[r][c] = f"{cid:02d}"
    fig, ax = plt.subplots(figsize=(7.5, 6.5), dpi=140)
    im = ax.imshow(mat, aspect="equal", origin="upper")
    ax.set_xticks(range(m)); ax.set_xticklabels([f"{v:+.2f}" for v in s_vals])
    ax.set_yticks(range(n)); ax.set_yticklabels([f"{v:+.2f}" for v in se_vals])
    ax.set_xlabel("S (sensibilidade)"); ax.set_ylabel("SE (sensibilidade)")
    ax.set_title(f"{title} — {prevs_name}")
    for i in range(n):
        for j in range(m):
            lab = mat_label[i][j]
            if not np.isnan(mat[i,j]):
                txt = f"{lab}\n{mat[i,j]:.1f}%"
            else:
                txt = lab if lab else ""
            ax.text(j, i, txt, ha="center", va="center", fontsize=9)
    cbar = fig.colorbar(im, ax=ax, fraction=0.046, pad=0.04)
    cbar.set_label("%MLT mensal")
    plt.tight_layout()
    fig.savefig(out_path, bbox_inches="tight")
    plt.close(fig)

def plot_matrix_both(prevs_name, df_sens, map_se_val_to_row, map_s_val_to_col,
                     values_se, values_s, title, out_path):
    """
    values_se/s: dict[(se_val, s_val)] -> %MLT mensal do sub correspondente
    Anota cada célula com:
       "<cenário>\nSE: xx.x% | S: yy.y%"
    Cores baseadas na % de SE (apenas para contraste).
    """
    se_vals = sorted(map_se_val_to_row.keys())
    s_vals  = sorted(map_s_val_to_col.keys())
    n = len(se_vals); m = len(s_vals)
    mat = np.full((n, m), np.nan)
    labels = [["" for _ in range(m)] for __ in range(n)]
    pair_to_idx = {(float(row.SE), float(row.S)): idx+1 for idx, row in df_sens.reset_index(drop=True).iterrows()}
    for se in se_vals:
        for s in s_vals:
            r = map_se_val_to_row[se]; c = map_s_val_to_col[s]
            v_se = values_se.get((se, s), np.nan)
            v_s  = values_s .get((se, s), np.nan)
            mat[r, c] = v_se
            cid = pair_to_idx.get((se, s))
            cid_txt = f"{cid:02d}" if cid is not None else ""
            se_txt = f"{v_se:.1f}%" if not np.isnan(v_se) else "--"
            s_txt  = f"{v_s:.1f}%"  if not np.isnan(v_s)  else "--"
            labels[r][c] = f"{cid_txt}\nSE: {se_txt} | S: {s_txt}"
    fig, ax = plt.subplots(figsize=(8.6, 7.2), dpi=140)
    im = ax.imshow(mat, aspect="equal", origin="upper")
    ax.set_xticks(range(m)); ax.set_xticklabels([f"{v:+.2f}" for v in s_vals])
    ax.set_yticks(range(n)); ax.set_yticklabels([f"{v:+.2f}" for v in se_vals])
    ax.set_xlabel("S (sensibilidade)"); ax.set_ylabel("SE (sensibilidade)")
    ax.set_title(f"{title} — {prevs_name}")
    for i in range(n):
        for j in range(m):
            ax.text(j, i, labels[i][j], ha="center", va="center", fontsize=8)
    cbar = fig.colorbar(im, ax=ax, fraction=0.046, pad=0.04)
    cbar.set_label("%MLT (SE) — coloração")
    plt.tight_layout()
    fig.savefig(out_path, bbox_inches="tight")
    plt.close(fig)

# ---------------- Escrita largura fixa ---------------- #
def fixed_layout(colnames): return [6, 5] + [10]*(len(colnames)-2)

def write_fixed_right(df, out_path, colnames):
    widths = fixed_layout(colnames)
    with open(out_path, "w", encoding="utf-8") as f:
        for _, row in df[colnames].iterrows():
            parts = []
            for w, col in zip(widths, colnames):
                s = str(row[col]) if col in ("IDX","POSTO") else str(int(row[col]))
                if len(s) > w: s = s[-w:]
                parts.append(s.rjust(w))
            f.write("".join(parts) + "\n")

# ---------------- UI ---------------- #
class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("Gerador de Sensibilidades ENA (/in → /out)")
        self.geometry("1100x900")

        self.df_prevs   = None
        self.colnames   = None
        self.df_postos  = None
        self.df_sens    = None
        self.df_mlt_ena = None
        self.prevs_name = None

        self._build_ui()
        self._init_load()

    def _build_ui(self):
        top = ttk.Frame(self); top.pack(fill="x", padx=10, pady=8)

        ttk.Label(top, text="Arquivo PREVS em /in:").grid(row=0, column=0, sticky="w")
        self.cmb_prevs = ttk.Combobox(top, state="readonly", width=42)
        self.cmb_prevs.grid(row=0, column=1, padx=6)
        ttk.Button(top, text="Recarregar", command=self._refresh_list).grid(row=0, column=2, padx=4)
        ttk.Button(top, text="Carregar", command=self._load_prevs).grid(row=0, column=3, padx=4)

        ttk.Label(top, text=f"POSTOS: {POSTOS_PATH}").grid(row=1, column=0, columnspan=4, sticky="w", pady=(6,0))
        ttk.Label(top, text=f"MLT_ENA: {MLT_ENA_PATH}").grid(row=2, column=0, columnspan=4, sticky="w")
        ttk.Label(top, text=f"SENS: {SENS_PATH}").grid(row=3, column=0, columnspan=4, sticky="w")

        now = datetime.now()
        ttk.Label(top, text="Mês do estudo (1–12):").grid(row=4, column=0, sticky="w", pady=(6,0))
        self.cmb_mes = ttk.Combobox(top, values=list(range(1,13)), state="readonly", width=6)
        self.cmb_mes.grid(row=4, column=1, sticky="w", padx=6, pady=(6,0))
        self.cmb_mes.set(now.month)

        ttk.Label(top, text="Ano do estudo (ex.: 2025):").grid(row=4, column=2, sticky="w", pady=(6,0))
        years = list(range(now.year-3, now.year+4))
        self.cmb_ano = ttk.Combobox(top, values=years, state="readonly", width=8)
        self.cmb_ano.grid(row=4, column=3, sticky="w", padx=6, pady=(6,0))
        self.cmb_ano.set(now.year)

        btns = ttk.Frame(top); btns.grid(row=5, column=0, columnspan=4, sticky="e", pady=8)
        ttk.Button(btns, text="Salvar SENS", command=self._save_sens).pack(side="left", padx=4)
        ttk.Button(btns, text="Gerar /out (25)", command=self._generate).pack(side="left", padx=4)

        box = ttk.LabelFrame(self, text="Sensibilidades (alvo de ENA; ex.: 0.05 = +5%) — edite SE, S, N, NE")
        box.pack(fill="both", expand=True, padx=10, pady=8)
        self.tree = ttk.Treeview(box, columns=VALID_SUBS, show="headings", height=18)
        for c in VALID_SUBS:
            self.tree.heading(c, text=c); self.tree.column(c, width=120, anchor="center")
        self.tree.pack(side="left", fill="both", expand=True)
        vsb = ttk.Scrollbar(box, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=vsb.set)
        vsb.pack(side="right", fill="y")
        self.tree.bind("<Double-1>", self._edit_cell)

        logf = ttk.LabelFrame(self, text="Log")
        logf.pack(fill="both", padx=10, pady=6)
        self.txt = tk.Text(logf, height=16)
        self.txt.pack(fill="both", expand=True)

    def _log(self, msg):
        self.txt.insert("end", msg + "\n"); self.txt.see("end")

    def _init_load(self):
        self._refresh_list()
        try:
            self.df_postos = load_postos(POSTOS_PATH)
            self._log(f"POSTOS.xlsx carregado: {len(self.df_postos)} postos mapeados.")
            try:
                n_total = len(self.df_postos)
                n_zero  = int((self.df_postos["PROD"].fillna(0.0) == 0.0).sum())
                self._log(f"PROD: {n_total} postos | zeros={n_zero}")
            except Exception:
                pass
        except Exception as e:
            self._log(f"[ERRO] POSTOS.xlsx: {e}")

        try:
            self.df_mlt_ena = load_mlt_ena(MLT_ENA_PATH)
            self._log(f"MLT_ENA.xlsx carregado: {self.df_mlt_ena['POSTO'].nunique()} postos, {self.df_mlt_ena['MES'].nunique()} meses.")
        except Exception as e:
            self._log(f"[ERRO] MLT_ENA.xlsx: {e}")
            self.df_mlt_ena = None

        try:
            self.df_sens = load_sens(SENS_PATH)
        except Exception as e:
            self._log(f"[ERRO] SENSIBILIDADES.xlsx: {e}")
            self.df_sens = default_sens_25()
        self._refresh_sens_table()

    def _refresh_list(self):
        files = list_prevs_candidates()
        self.cmb_prevs["values"] = files
        if files:
            # seleciona o MAIOR RV automaticamente (último da lista ordenada)
            self.cmb_prevs.current(len(files) - 1)
        self._log(f"Em /in: {files or 'nenhum PREVS.RVx encontrado'}")


    def _load_prevs(self):
        sel = self.cmb_prevs.get()
        if not sel:
            messagebox.showerror("Falta PREVS", "Nenhum prevs.rvX em /in."); return
        self.prevs_name = sel
        prevs_path = os.path.join(IN_DIR, sel)
        try:
            self.df_prevs, self.colnames = load_prevs(prevs_path)
            self._log(f"{sel} carregado. Linhas={len(self.df_prevs)} | Colunas={self.colnames}")
            messagebox.showinfo("OK", f"Carregado: {sel}")
        except Exception as e:
            messagebox.showerror("Erro PREVS", str(e)); self._log(f"[ERRO] PREVS: {e}")

    def _refresh_sens_table(self):
        self.tree.delete(*self.tree.get_children())
        for _, row in self.df_sens.iterrows():
            self.tree.insert("", "end", values=[row[c] for c in VALID_SUBS])

    def _collect_sens(self):
        rows = []
        for iid in self.tree.get_children():
            vals = self.tree.item(iid, "values")
            rows.append({c: float(str(v).replace(",", ".")) if str(v).strip() != "" else 0.0
                         for c, v in zip(VALID_SUBS, vals)})
        self.df_sens = pd.DataFrame(rows, columns=VALID_SUBS)
        if len(self.df_sens) < 25:
            add = pd.DataFrame(0.0, index=range(25-len(self.df_sens)), columns=VALID_SUBS)
            self.df_sens = pd.concat([self.df_sens, add], ignore_index=True)
        elif len(self.df_sens) > 25:
            self.df_sens = self.df_sens.iloc[:25, :]

    def _edit_cell(self, event):
        if self.tree.identify("region", event.x, event.y) != "cell": return
        row_id = self.tree.identify_row(event.y); col_id = self.tree.identify_column(event.x)
        if not row_id or not col_id: return
        col_idx = int(col_id.replace("#","")) - 1
        x, y, w, h = self.tree.bbox(row_id, col_id)
        old = self.tree.item(row_id, "values")[col_idx]
        e = tk.Entry(self.tree); e.insert(0, old); e.place(x=x, y=y, width=w, height=h)
        def _commit(_=None):
            val = e.get(); e.destroy()
            vals = list(self.tree.item(row_id, "values")); vals[col_idx] = val
            self.tree.item(row_id, values=vals)
        e.bind("<Return>", _commit); e.bind("<FocusOut>", _commit); e.focus_set()

    def _save_sens(self):
        self._collect_sens()
        save_sens(self.df_sens)
        self._log(f"SENSIBILIDADES salvas em {SENS_PATH}")
        messagebox.showinfo("Salvo", "SENSIBILIDADES.xlsx salvo em /in")

    def _generate(self):
        if self.df_prevs is None or self.colnames is None:
            messagebox.showerror("Falta PREVS", "Carregue um prevs.rvX em /in."); return
        if self.df_postos is None or self.df_postos.empty:
            messagebox.showerror("Falta POSTOS", "Verifique POSTOS.xlsx (POSTO,SUB,PROD)."); return
        if self.df_mlt_ena is None or self.df_mlt_ena.empty:
            messagebox.showerror("Falta MLT_ENA", "Verifique MLT_ENA.xlsx."); return

        try:
            mes_ref = int(self.cmb_mes.get()); ano_ref = int(self.cmb_ano.get())
            if not (1 <= mes_ref <= 12): raise ValueError
        except Exception:
            messagebox.showerror("Dados inválidos", "Informe mês (1–12) e ano (ex.: 2025)."); return

        self._collect_sens()
        week_cols = [c for c in self.colnames if c.startswith("W")]

        # Pré-cálculos (ENA_BASE mês por posto = média mensal ponderada; MLT_ENA mês por posto)
        ena_base_mes_posto, mlt_ena_mes_posto, sub_map, _ = compute_pesos_por_posto(
            self.df_prevs, self.df_postos, self.df_mlt_ena, ano_ref, mes_ref, week_cols
        )
        # MLT_ENA semanal e mensal por SUB para relatório
        mlt_weekly, mlt_month_by_sub = compute_MLT_ENA_weekly_by_sub(
            self.df_postos, self.df_mlt_ena, ano_ref, mes_ref, week_cols
        )

        # aviso de postos sem SUB/PROD
        merged_chk = self.df_prevs.merge(self.df_postos, on="POSTO", how="left")
        not_mapped = merged_chk[merged_chk["SUB"].isna()]["POSTO"].unique().tolist()
        if not_mapped:
            self._log(f"Aviso: {len(not_mapped)} postos sem SUB/PROD (mantidos). Ex.: {not_mapped[:12]}")

        rel_rows = []
        prefix, ext = os.path.splitext(self.prevs_name)

        # Preparar estrutura para gráficos de matriz
        se_vals_sorted = sorted(self.df_sens["SE"].unique())
        s_vals_sorted  = sorted(self.df_sens["S"].unique())
        map_se_to_row = {v:i for i,v in enumerate(se_vals_sorted)}
        map_s_to_col  = {v:i for i,v in enumerate(s_vals_sorted)}
        matrix_month_pct_SE = {}  # (se,s) -> %MLT mensal do sub SE
        matrix_month_pct_S  = {}  # (se,s) -> %MLT mensal do sub S

        # [NOVO] informar no log que o ajuste está ativo
        self._log(f"Ajuste sistemático ativo: ±{int(SENS_SYSTEMATIC_BIAS*100)}pp no módulo do delta (preserva sinal).")

        try:
            for i in range(25):
                sens = self.df_sens.iloc[i].to_dict()  # {'SE':..., 'S':...,'N':...,'NE':...}

                # monta pesos por posto conforme δ do sub do posto, com ajuste de ±3pp no módulo
                pesos_por_posto = {}
                for p in ena_base_mes_posto.index:
                    base = float(ena_base_mes_posto.get(p, 0.0))
                    if base <= 0.0:
                        pesos_por_posto[p] = 1.0
                        continue
                    sub_p = sub_map.get(p, "SE")
                    delta_bruto = float(sens.get(sub_p, 0.0))
                    delta_ajust = _adjust_delta_with_bias(delta_bruto)  # <-- única alteração relevante
                    mlt_p = float(mlt_ena_mes_posto.get(p, 0.0))
                    # peso = (base + delta * MLT) / base  -> com delta ajustado
                    pesos_por_posto[p] = (base + delta_ajust * mlt_p) / base

                # auditoria dos pesos
                audit = pd.DataFrame({
                    "POSTO": list(ena_base_mes_posto.index),
                    "SUB":   [sub_map.get(p, "") for p in ena_base_mes_posto.index],
                    "ENA_BASE_MES": [float(ena_base_mes_posto.get(p, 0.0)) for p in ena_base_mes_posto.index],
                    "MLT_ENA_MES":  [float(mlt_ena_mes_posto.get(p, 0.0))  for p in ena_base_mes_posto.index],
                    "DELTA_BRUTO":  [float(sens.get(sub_map.get(p, "SE"), 0.0)) for p in ena_base_mes_posto.index],  # informativo
                    "DELTA_AJUST":  [float(_adjust_delta_with_bias(float(sens.get(sub_map.get(p, "SE"), 0.0)))) for p in ena_base_mes_posto.index],  # informativo
                    "PESO":  [float(pesos_por_posto.get(p, 1.0)) for p in ena_base_mes_posto.index],
                })
                audit_path = os.path.join(OUT_DIR, f"audit_pesos_{i+1:02d}.csv")
                audit.to_csv(audit_path, index=False, encoding="utf-8-sig")
                self._log(f"Auditoria de pesos: {audit_path}")

                # aplica pesos nas vazões semanais
                df_out = apply_pesos(self.df_prevs, self.df_postos, pesos_por_posto, week_cols)

                # escreve PREVS
                out_name = f"{prefix}-{i+1:02d}{ext}"
                out_path = os.path.join(OUT_DIR, out_name)
                write_fixed_right(df_out, out_path, self.colnames)
                self._log(f"Gerado: /out/{out_name} | sensibilidades={sens}")

                # ENA semanal por sub
                ena_weekly = compute_ENA_weekly_by_sub(df_out, self.df_postos, week_cols)

                # linhas semanais no relatório
                for sub in VALID_SUBS:
                    mlt_series = mlt_weekly[sub]
                    for wk in week_cols:
                        ena_val = float(ena_weekly[sub][wk])
                        mlt_val = float(mlt_series[wk])
                        pct = (ena_val/mlt_val*100.0) if mlt_val>0 else 0.0
                        rel_rows.append({
                            "cenario": f"{i+1:02d}",
                            "arquivo": out_name,
                            "sub": sub,
                            "semana": wk,
                            "ENA": int(round(ena_val)),
                            "ENA_MLT": int(round(mlt_val)),
                            "%MLT": round(pct, 2)
                        })

                # --------- linha "MES" (MÉDIA mensal ponderada pelos dias do MÊS de estudo) ---------
                weeks = operational_weeks(ano_ref, mes_ref, n_weeks=len(week_cols))
                dias_mes_total = days_in_month(ano_ref, mes_ref)

                # média mensal: ENA_MES = Σ(ENA_semana * dias_no_mes_na_semana) / total_dias_do_mes
                ena_month_avg_by_sub = {sub: 0.0 for sub in VALID_SUBS}
                for idx_wk, wk in enumerate(week_cols):
                    fr_dict = weeks[idx_wk][2]  # {mes:int -> frac(=dias/7)}
                    dias_no_mes = int(round(fr_dict.get(mes_ref, 0.0) * 7.0))
                    if dias_no_mes <= 0:
                        continue
                    for sub in VALID_SUBS:
                        ena_week_val = float(ena_weekly[sub][wk])
                        ena_month_avg_by_sub[sub] += ena_week_val * dias_no_mes

                for sub in VALID_SUBS:
                    if dias_mes_total > 0:
                        ena_month_avg_by_sub[sub] = ena_month_avg_by_sub[sub] / dias_mes_total
                    else:
                        ena_month_avg_by_sub[sub] = 0.0

                # compara média ENA_MES vs MLT_ENA mensal (que já é média)
                for sub in VALID_SUBS:
                    ena_mes_media = ena_month_avg_by_sub[sub]
                    mlt_mes_media = mlt_month_by_sub.get(sub, 0.0)
                    pct_mes = (ena_mes_media / mlt_mes_media * 100.0) if mlt_mes_media > 0 else 0.0
                    rel_rows.append({
                        "cenario": f"{i+1:02d}",
                        "arquivo": out_name,
                        "sub": sub,
                        "semana": "MES",
                        "ENA": int(round(ena_mes_media)),
                        "ENA_MLT": int(round(mlt_mes_media)),
                        "%MLT": round(pct_mes, 2)
                    })

                # dados para as matrizes (usar %MLT mensal)
                se_delta = float(sens["SE"]); s_delta = float(sens["S"])
                pct_mes_SE = (ena_month_avg_by_sub["SE"]/mlt_month_by_sub["SE"]*100.0) if mlt_month_by_sub["SE"]>0 else 0.0
                pct_mes_S  = (ena_month_avg_by_sub["S"] /mlt_month_by_sub["S"] *100.0) if mlt_month_by_sub["S"] >0 else 0.0
                matrix_month_pct_SE[(se_delta, s_delta)] = pct_mes_SE
                matrix_month_pct_S [(se_delta, s_delta)] = pct_mes_S
                # -----------------------------------------------------------------------------------

            # salva relatório
            if rel_rows:
                rel_df = pd.DataFrame(rel_rows, columns=["cenario","arquivo","sub","semana","ENA","ENA_MLT","%MLT"])
                rel_csv = os.path.join(OUT_DIR, "relatorio_percentual_MLT.csv")
                rel_df.to_csv(rel_csv, index=False, encoding="utf-8-sig")
                self._log(f"Relatório salvo em: {rel_csv}")

            # gráficos das matrizes (SE e S) + combinado SE&S
            if se_vals_sorted and s_vals_sorted:
                prevs_base = os.path.splitext(self.prevs_name)[0]
                path_se = os.path.join(OUT_DIR, f"matriz_SE_{prevs_base}.png")
                path_s  = os.path.join(OUT_DIR, f"matriz_S_{prevs_base}.png")
                path_both = os.path.join(OUT_DIR, f"matriz_SES_{prevs_base}.png")

                plot_matrix_percent(self.prevs_name, self.df_sens, map_se_to_row, map_s_to_col,
                                    matrix_month_pct_SE, "Matriz %MLT (SE) — mensal", path_se)
                plot_matrix_percent(self.prevs_name, self.df_sens, map_se_to_row, map_s_to_col,
                                    matrix_month_pct_S,  "Matriz %MLT (S) — mensal", path_s)
                plot_matrix_both(self.prevs_name, self.df_sens, map_se_to_row, map_s_to_col,
                                 matrix_month_pct_SE, matrix_month_pct_S,
                                 "Matriz %MLT mensal (SE & S)", path_both)

                self._log(f"Gráficos gerados: {path_se} | {path_s} | {path_both}")

            messagebox.showinfo("Concluído", "25 arquivos + relatório + auditorias + matrizes SE/S gerados em /out")
        except Exception as e:
            messagebox.showerror("Erro ao gerar", str(e))
            self._log(f"[ERRO] gerar: {e}")

# ---------------- Execução ---------------- #
if __name__ == "__main__":
    try:
        App().mainloop()
    except Exception as exc:
        print("Erro fatal:", exc)
        sys.exit(1)
