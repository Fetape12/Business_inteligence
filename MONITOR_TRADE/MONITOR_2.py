import streamlit as st
import pandas as pd
import plotly.express as px
from sqlalchemy import create_engine
import config

# ============ CONFIGURAÇÃO STREAMLIT ============
st.set_page_config(layout="wide")
st.title("📊 Estudo Intersemanal e Simulação por Subsistema")

# ============ FUNÇÃO PARA CARREGAR DADOS ============
@st.cache_data
def carregar_dados_estudo_simulacao(connection_string):
    query_estudo = """
        SELECT *
        FROM [urca].[estudo]
        WHERE [tipo] = 'Intersemanal'
          AND [data] >= DATEADD(MONTH, -1, CAST(GETDATE() AS DATE))
    """

    query_simulacao = """
        SELECT *
        FROM [urca].[simulacao]
        WHERE [data] >= DATEADD(MONTH, -1, CAST(GETDATE() AS DATE))
    """

    with create_engine(connection_string).begin() as conn:
        df_estudo = pd.read_sql(query_estudo, conn, parse_dates=['data'])
        df_simulacao = pd.read_sql(query_simulacao, conn, parse_dates=['data'])

    return df_estudo, df_simulacao

# ============ CARREGAMENTO ============
st.subheader("📥 Carregando Dados")
df_estudo, df_simulacao = carregar_dados_estudo_simulacao(config.CONNECTION_STRING_URCA)

# ============ MAPEAMENTO DE SUBSISTEMAS ============
mapeamento_subsistema = {1: "SE", 2: "S", 3: "NE", 4: "N"}
df_simulacao['subsistema'] = df_simulacao['id_subsistema'].map(mapeamento_subsistema)

# ============ FILTROS: DATA E TÍTULO ============
datas_disponiveis = df_estudo['data'].dt.date.drop_duplicates().sort_values(ascending=False)
data_selecionada = st.selectbox("Selecione a data do estudo:", datas_disponiveis)

estudos_filtrados = df_estudo[df_estudo['data'].dt.date == data_selecionada]
titulos_disponiveis = estudos_filtrados['titulo'].drop_duplicates().sort_values()
titulo_selecionado = st.selectbox("Selecione o título do estudo:", titulos_disponiveis)

estudo_especifico = estudos_filtrados[estudos_filtrados['titulo'] == titulo_selecionado]
id_estudo_especifico = estudo_especifico['id_estudo'].iloc[0]

# ============ FILTRAGEM DA SIMULAÇÃO ============
df_simulacao_filtrada = df_simulacao[df_simulacao['estudo'] == id_estudo_especifico]

# ============ FILTRO DE TIPO DE DADO ============
tipos_dado = df_simulacao_filtrada['dado'].drop_duplicates().sort_values()
dado_selecionado = st.selectbox("Selecione o tipo de dado para visualização:", tipos_dado)

# ============ FILTRO DE SUBSISTEMAS ============
subsistemas_disponiveis = df_simulacao_filtrada['subsistema'].drop_duplicates().sort_values()
subsistemas_selecionados = st.multiselect(
    "Filtrar subsistemas:",
    options=subsistemas_disponiveis,
    default=subsistemas_disponiveis
)

# ============ PLOTAGEM INTERATIVA ============
df_dado = df_simulacao_filtrada[
    (df_simulacao_filtrada['dado'] == dado_selecionado) &
    (df_simulacao_filtrada['subsistema'].isin(subsistemas_selecionados))
]

fig = px.line(
    df_dado,
    x="data",
    y="valor",
    color="subsistema",
    markers=True,
    labels={"valor": "Valor", "data": "Data", "subsistema": "Subsistema"},
    title=f"Evolução do {dado_selecionado} por Subsistema",
    hover_data={"valor": ".2f", "data": False, "subsistema": False}
)
fig.update_layout(
    xaxis_title="Data",
    yaxis_title="Valor",
    hovermode="x",
    legend_title="Subsistemas"
)

st.plotly_chart(fig, use_container_width=True)

# ============ EXPORTAÇÃO OPCIONAL ============
st.markdown("### 📤 Exportar Dados")
exportar = st.checkbox("Exportar dados filtrados para CSV")
if exportar:
    st.download_button(
        label="📥 Baixar CSV",
        data=df_dado.to_csv(index=False).encode('utf-8'),
        file_name=f"simulacao_{dado_selecionado}.csv",
        mime="text/csv"
    )
