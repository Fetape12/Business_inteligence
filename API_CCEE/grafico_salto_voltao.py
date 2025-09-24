from pathlib import Path
import pandas as pd
import numpy as np
import matplotlib.pyplot as plt

# ===== CONFIG =====
ARQ_XLSX = r"C:\Users\FelipeTartaroPereira\Documents\LIPE\API_CCEE\geracao_horaria\SALTO_VOLTAO_geracao_horaria_202403_202507.xlsx"
SHEET = "Geracao_Horaria"
COL_VALOR = "GERACAO_CENTRO_GRAVIDADE"     # MWmed/h
COL_DATA  = "DATA"                         # data (sem hora)
COL_PC    = "PERIODO_COMERCIALIZACAO"      # 1..24 (hora = PC-1)
COL_PARC  = "CODIGO_PARCELA_USINA"         # para consolidar por parcela
CONTRATO_MW = 7.306                        # contrato em MWmed

# ===== HELPERS =====
def to_datetime_pt(s: pd.Series) -> pd.Series:
    dt = pd.to_datetime(s, errors="coerce", dayfirst=True)
    if dt.isna().all():
        dt = pd.to_datetime(s, errors="coerce")
    return dt

def montar_timestamp(df: pd.DataFrame) -> pd.DataFrame:
    if COL_DATA not in df.columns or COL_PC not in df.columns:
        raise RuntimeError(f"Faltam colunas obrigatórias: '{COL_DATA}' e '{COL_PC}'.")

    out = df.copy()

    # DATA -> datetime (aceita dd/mm/aaaa)
    dt = pd.to_datetime(out[COL_DATA], errors="coerce", dayfirst=True)
    if dt.isna().all():
        dt = pd.to_datetime(out[COL_DATA], errors="coerce")  # fallback

    # PC como inteiro (NÃO faça clip 0..23!)
    pc = pd.to_numeric(out[COL_PC], errors="coerce").astype("Int64")

    # Mês de referência a partir da DATA
    ano = dt.dt.year
    mes = dt.dt.month
    base_mes = pd.to_datetime(ano.astype(str) + "-" + mes.astype(str) + "-01")

    # Detecta se PC é mensal (1..720/744) ou diário (1..24)
    pc_max = pc.max(skipna=True)
    is_mensal = pc_max is not pd.NA and pc_max > 24

    if is_mensal:
        # índice do mês: 1..720/744
        ts = base_mes + pd.to_timedelta(pc.fillna(1) - 1, unit="h")
    else:
        # índice do dia: 1..24
        ts = dt.dt.normalize() + pd.to_timedelta(pc.fillna(1) - 1, unit="h")

    out["timestamp"] = ts
    out[COL_VALOR] = pd.to_numeric(out[COL_VALOR], errors="coerce")

    out["Ano"] = out["timestamp"].dt.year
    out["Mes"] = out["timestamp"].dt.month
    out["AnoMes"] = out["timestamp"].dt.to_period("M").astype(str)
    return out


def consolidar_sem_reindex(df: pd.DataFrame) -> pd.DataFrame:
    """
    Sem preencher buracos:
      - remove duplicatas exatas,
      - agrega por (timestamp, parcela) com max (protege de repetição idêntica),
      - soma entre parcelas por timestamp.
    """
    if COL_PARC in df.columns:
        base = (df.dropna(subset=["timestamp"])
                  .drop_duplicates(subset=["timestamp", COL_PARC, COL_VALOR]))
        por_parcela = (base.groupby(["timestamp", COL_PARC], as_index=False)[COL_VALOR]
                            .max())
        hora_total = (por_parcela.groupby("timestamp", as_index=False)[COL_VALOR]
                                 .sum())
    else:
        base = (df.dropna(subset=["timestamp"])
                  .drop_duplicates(subset=["timestamp", COL_VALOR]))
        # se não há coluna de parcela, não some "linhas repetidas" — mantenha max por hora
        hora_total = (base.groupby("timestamp", as_index=False)[COL_VALOR]
                           .max())

    # reexpõe chaves de calendário a partir do timestamp (sem reindexar)
    hora_total["Ano"] = hora_total["timestamp"].dt.year
    hora_total["Mes"] = hora_total["timestamp"].dt.month
    hora_total["AnoMes"] = hora_total["timestamp"].dt.to_period("M").astype(str)
    return hora_total

def medias_mensais_step(df_full: pd.DataFrame) -> pd.DataFrame:
    m = (df_full.groupby("AnoMes", as_index=False)[COL_VALOR]
         .mean()
         .rename(columns={COL_VALOR: "Media_Mensal_MW"}))
    return df_full[["timestamp","AnoMes"]].merge(m, on="AnoMes", how="left")

def plot_ano(df_full: pd.DataFrame, ano: int, out_png: Path):
    dfa = df_full[df_full["Ano"] == ano]
    if dfa.empty:
        print(f"[aviso] Sem dados para {ano}.")
        return
    x = dfa["timestamp"]
    y = dfa[COL_VALOR].astype(float).values
    contrato = np.full(len(dfa), CONTRATO_MW, dtype=float)
    mstep = medias_mensais_step(dfa)

    plt.figure(figsize=(14, 5))
    ax = plt.gca()
    ax.plot(x, y, label="Geração (CG) [MWmed]")
    ax.plot(x, contrato, "--", label=f"Contrato {CONTRATO_MW:.3f} MWmed")
    ax.plot(x, mstep["Media_Mensal_MW"], ":", label="Média mensal (degrau)")
    ax.set_title(f"Salto Voltão — Série horária • {ano}")
    ax.set_xlabel("Data/hora")
    ax.set_ylabel("MWmed")
    ax.grid(True, alpha=0.3)
    ax.legend(loc="upper left")
    plt.tight_layout()
    plt.savefig(out_png, dpi=160)
    plt.close()
    print(f"Gráfico salvo: {out_png}")

# ===== MAIN =====
def main():
    in_path = Path(ARQ_XLSX)
    df_raw = pd.read_excel(in_path, sheet_name=SHEET)

    df_ts = montar_timestamp(df_raw)
    df_hour = consolidar_sem_reindex(df_ts)

    # diffs por hora (sem completar nada)
    df_hour["Contrato_MW"] = CONTRATO_MW
    df_hour["Diff_MW"] = df_hour[COL_VALOR] - df_hour["Contrato_MW"]

    # sanity check
    print("Sanidade MWmed — min:", df_hour[COL_VALOR].min(),
          "max:", df_hour[COL_VALOR].max(),
          "mean:", df_hour[COL_VALOR].mean())

    # resumo mensal
    resumo = (df_hour.groupby("AnoMes", as_index=False)
              .agg(Horas=("timestamp","count"),
                   Media_MWmed=(COL_VALOR,"mean"),
                   Media_Diff_MW=("Diff_MW","mean"),
                   Energia_Gerada_MWh=(COL_VALOR,"sum"),
                   Energia_Contrato_MWh=("Contrato_MW","sum"),
                   Energia_Diff_MWh=("Diff_MW","sum")))

    # exporta tabelas
    out_xlsx = in_path.with_name(f"{in_path.stem}_diffs_resumo_sem_reindex.xlsx")
    with pd.ExcelWriter(out_xlsx, engine="xlsxwriter") as xw:
        cols = ["timestamp","Ano","Mes","AnoMes",COL_VALOR,"Contrato_MW","Diff_MW"]
        df_hour[cols].to_excel(xw, sheet_name="Diferencas_por_Hora", index=False)
        resumo.to_excel(xw, sheet_name="Resumo_Mensal", index=False)
    print(f"Tabelas salvas em: {out_xlsx}")

    # gráficos 2024 e 2025
    out_dir = in_path.parent
    for ano in (2024, 2025):
        out_png = out_dir / f"{in_path.stem}_serie_horaria_{ano}_sem_reindex.png"
        plot_ano(df_hour, ano, out_png)

if __name__ == "__main__":
    main()
