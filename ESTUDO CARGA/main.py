import pandas as pd
import streamlit as st
import plotly.express as px
import plotly.graph_objects as go

# === Caminhos dos arquivos ===
ARQ_ATUAL = r"C:\Users\FelipeTartaroPereira\Documents\LIPE\ESTUDO CARGA\CargaMensal_PMO-Agosto2025.xlsx"
ARQ_ANTIGO = r"C:\Users\FelipeTartaroPereira\Documents\LIPE\ESTUDO CARGA\CargaMensal_1RevPLAN2529_Final(UHE_EOLatualizado).xlsx"

# === Carregamento ===
@st.cache_data
def carregar(caminho):
    df = pd.read_excel(caminho, sheet_name="Sheet1" if "Agosto" in caminho else 0)
    df["DATE"] = pd.to_datetime(df["DATE"])
    df["REVISION"] = pd.to_datetime(df["REVISION"])
    return df

df_atual = carregar(ARQ_ATUAL)
df_antigo = carregar(ARQ_ANTIGO)

# === Interface ===
st.title("📊 Dashboard de Carga - Revisões PMO")
coluna = st.radio("Escolha a variável de carga:", ["LOAD_cMMGD", "LOAD_sMMGD"])
source_sel = st.selectbox("Escolha a região (SOURCE):", sorted(df_atual["SOURCE"].unique()))

# === Processamento ===
def processa(df, corte, origem):
    df = df[(df["TYPE"]=="MEDIUM") & (df["DATE"].dt.year==2025)]
    rev = df["REVISION"].max()
    df = df[(df["REVISION"]==rev) & (df["SOURCE"]==source_sel)]
    df = df[["DATE", coluna]].sort_values("DATE").copy()
    df["Origem"] = f"{origem} ({rev.date()})"
    df["Tipo"] = df["DATE"].apply(lambda d: "Realizado" if d < corte else "Projeção")
    return df

dfA = processa(df_atual, pd.to_datetime("2025-07-01"), "Atual")
dfB = processa(df_antigo, pd.to_datetime("2025-04-01"), "Anterior")
df_comp = pd.concat([dfA, dfB]).sort_values("DATE")

# === Gráfico principal com valores numéricos ===
st.subheader(f"📈 {coluna} - {source_sel} (2025)")
fig = px.line(df_comp, x="DATE", y=coluna, color="Origem", markers=True)
for trace in fig.data:
    fig.add_trace(go.Scatter(
        x=trace.x, y=trace.y, mode="text",
        text=[f"{v:.2f}" for v in trace.y],
        textposition="top center", showlegend=False
    ))
fig.update_traces(hovertemplate="%{y:.2f}")
st.plotly_chart(fig, use_container_width=True)

# === Diferença ===
df_pivot = df_comp.pivot(index="DATE", columns="Origem", values=coluna).reset_index()
origem_atual = dfA["Origem"].iloc[0]
origem_antiga = dfB["Origem"].iloc[0]
df_pivot["Diferença"] = df_pivot[origem_atual] - df_pivot[origem_antiga]
df_pivot["Cor"] = df_pivot["Diferença"].apply(lambda x: "green" if x >= 0 else "red")

st.subheader("📉 Diferença Atual - Anterior")
fig2 = go.Figure()
fig2.add_trace(go.Bar(
    x=df_pivot["DATE"], y=df_pivot["Diferença"],
    marker_color=df_pivot["Cor"],
    text=df_pivot["Diferença"].round(2),
    textposition="outside",
    hovertemplate="%{y:.2f}",
    name="Diferença"
))
fig2.update_layout(xaxis_title="Data", yaxis_title="MWmédio")
st.plotly_chart(fig2, use_container_width=True)

# === SIN (soma total dos submercados) ===
def sin_total(df, corte, origem):
    df = df[(df["TYPE"]=="MEDIUM") & (df["DATE"].dt.year==2025)]
    rev = df["REVISION"].max()
    df = df[df["REVISION"]==rev]
    df = df.groupby("DATE")[coluna].sum().reset_index()
    df["Origem"] = f"{origem} ({rev.date()})"
    df["Tipo"] = df["DATE"].apply(lambda d: "Realizado" if d < corte else "Projeção")
    return df

sinA = sin_total(df_atual, pd.to_datetime("2025-07-01"), "Atual")
sinB = sin_total(df_antigo, pd.to_datetime("2025-04-01"), "Anterior")
df_sin = pd.concat([sinA, sinB]).sort_values("DATE")

st.subheader("✅ SIN - Soma Total Nacional")

# Dividir entre linha contínua e pontilhada
def add_linha_segmentada(fig, df, coluna, cor, nome):
    df_real = df[df["Tipo"] == "Realizado"]
    df_proj = df[df["Tipo"] == "Projeção"]

    if not df_real.empty:
        fig.add_trace(go.Scatter(
            x=df_real["DATE"], y=df_real[coluna], mode="lines+markers+text",
            name=nome + " Realizado",
            line=dict(dash='solid', color=cor),
            text=[f"{v:.2f}" for v in df_real[coluna]],
            textposition="top center",
            showlegend=True
        ))
    if not df_proj.empty:
        fig.add_trace(go.Scatter(
            x=df_proj["DATE"], y=df_proj[coluna], mode="lines+markers+text",
            name=nome + " Projeção",
            line=dict(dash='dot', color=cor),
            text=[f"{v:.2f}" for v in df_proj[coluna]],
            textposition="top center",
            showlegend=True
        ))

# Paleta de cores
cores = {"Atual": "royalblue", "Anterior": "orangered"}

fig3 = go.Figure()
add_linha_segmentada(fig3, sinA, coluna, cores["Atual"], sinA["Origem"].iloc[0])
add_linha_segmentada(fig3, sinB.assign(Tipo="Projeção"), coluna, cores["Anterior"], sinB["Origem"].iloc[0])
fig3.update_layout(title="Carga Total SIN - Realizado vs Projeção", xaxis_title="Data", yaxis_title="MWmédio")
st.plotly_chart(fig3, use_container_width=True)

# === Diferença do SIN ===
df_sin_pivot = df_sin.pivot(index="DATE", columns="Origem", values=coluna).reset_index()
origem_sinA = sinA["Origem"].iloc[0]
origem_sinB = sinB["Origem"].iloc[0]
df_sin_pivot["Diferença"] = df_sin_pivot[origem_sinA] - df_sin_pivot[origem_sinB]
df_sin_pivot["Cor"] = df_sin_pivot["Diferença"].apply(lambda x: "green" if x >= 0 else "red")

st.subheader("📉 Diferença no SIN entre revisões (Atual - Anterior)")
fig4 = go.Figure()
fig4.add_trace(go.Bar(
    x=df_sin_pivot["DATE"],
    y=df_sin_pivot["Diferença"],
    marker_color=df_sin_pivot["Cor"],
    text=df_sin_pivot["Diferença"].round(2),
    textposition="outside",
    hovertemplate="%{y:.2f}",
    name="Diferença SIN"
))
fig4.update_layout(xaxis_title="Data", yaxis_title="MWmédio")
st.plotly_chart(fig4, use_container_width=True)
