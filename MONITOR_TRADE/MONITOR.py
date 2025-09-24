import streamlit as st
import pandas as pd
import matplotlib.pyplot as plt
import seaborn as sns
import plotly.express as px
from sqlalchemy import create_engine, text
import config
from datetime import datetime, timedelta

# ============ CONFIGURAÇÃO STREAMLIT ============
st.set_page_config(layout="wide")
st.title("\U0001F4C8 Painel Integrado: Análise de Estudos e Simulações PLD")

# ============ CONFIGURAÇÃO DE ESTILO ============
plt.style.use('seaborn-v0_8-darkgrid')
sns.set_palette("colorblind")

# ============ FUNÇÕES DE CARGA ============
@st.cache_data
def carregar_dados_estudo_simulacao(connection_string):
    query_estudo = """
        SELECT * FROM [urca].[estudo]
        WHERE [tipo] != 'Diário'
        AND [data] >= DATEADD(MONTH, -2, CAST(GETDATE() AS DATE))
    """
    query_simulacao = """
        SELECT * FROM [urca].[simulacao]
        WHERE [data] >= DATEADD(MONTH, -2, CAST(GETDATE() AS DATE))
    """
    with create_engine(connection_string).begin() as conn:
        df_estudo = pd.read_sql(query_estudo, conn, parse_dates=['data'])
        df_simulacao = pd.read_sql(query_simulacao, conn, parse_dates=['data'])
    return df_estudo, df_simulacao

# ============ CLASSE PARA TRADE ============
class TradeMonitor:
    def __init__(self, produto, preco_compra, data_aporte, mwm_dia, connection_string):
        self.produto = produto
        self.preco_compra = preco_compra
        self.data_aporte = pd.to_datetime(data_aporte)
        self.mwm_dia = mwm_dia
        self.connection_string = connection_string
        self.df = None

    def carregar_dados_mercado(self):
        sql_command = """
            SELECT [data], [preco], [produto] FROM [portfolio].[preco_produto]
            WHERE [data] >= DATEADD(DAY, -30, CAST(GETDATE() AS DATE))
            ORDER BY [produto], [data]
        """
        with create_engine(self.connection_string).begin() as conn:
            self.df = pd.read_sql(text(sql_command), conn, parse_dates=['data'])

# ============ EXECUÇÃO PRINCIPAL ============
df_estudo, df_simulacao = carregar_dados_estudo_simulacao(config.CONNECTION_STRING_URCA)
mapeamento_subsistema = {1: "SE", 2: "S", 3: "NE", 4: "N"}
df_simulacao['subsistema'] = df_simulacao['id_subsistema'].map(mapeamento_subsistema)

# Produtos fixos em ordem cronológica
outros_produtos = [
    "SE CON MEN JUN/25", "SE CON MEN JUL/25", "SE CON MEN AGO/25", "SE CON MEN SET/25",
    "SE CON MEN OUT/25", "SE CON MEN NOV/25", "SE CON MEN DEZ/25"
]
produto_escolhido = st.sidebar.selectbox("Produto para comparação:", outros_produtos)

# Extrair mês e ano
meses_abrev = {
    "JAN": 1, "FEV": 2, "MAR": 3, "ABR": 4, "MAI": 5, "JUN": 6,
    "JUL": 7, "AGO": 8, "SET": 9, "OUT": 10, "NOV": 11, "DEZ": 12
}
try:
    partes = produto_escolhido.split()
    mes_abrev, ano_abrev = partes[-1].split("/")
    mes = meses_abrev[mes_abrev.upper()]
    ano = int("20" + ano_abrev)
except:
    st.error("Erro ao extrair mês/ano do produto.")
    st.stop()

# Filtro de tipo de dado
tipos_disponiveis = df_simulacao['dado'].drop_duplicates().sort_values()
dado_selecionado = st.sidebar.selectbox("Selecione o tipo de dado do estudo:", tipos_disponiveis)

filtro_base = (
    (df_simulacao['dado'] == dado_selecionado) &
    (df_simulacao['sensibilidade'] == 'Original') &
    (df_simulacao['data'].dt.month == mes) &
    (df_simulacao['data'].dt.year == ano)
)

# --- Gráfico de simulações ---
df_dado_filtrado = df_simulacao[filtro_base][['data', 'valor', 'estudo', 'id_subsistema']]
df_dado_filtrado = df_dado_filtrado.merge(
    df_estudo[['id_estudo', 'data']].rename(columns={'id_estudo': 'estudo', 'data': 'data_rodada'}),
    on='estudo', how='left'
)
df_dado_agg = df_dado_filtrado.groupby(['data_rodada', 'id_subsistema']).agg({'valor': 'mean'}).reset_index()
df_dado_agg['subsistema'] = df_dado_agg['id_subsistema'].map(mapeamento_subsistema)

fig_dado = px.line(
    df_dado_agg,
    x="data_rodada", y="valor", color="subsistema", markers=True,
    labels={"data_rodada": "Rodada", "valor": dado_selecionado, "subsistema": "Subsistema"},
    title=f"{dado_selecionado} por Subsistema e Rodada"
)
fig_dado.update_layout(hovermode="x unified")
st.plotly_chart(fig_dado, use_container_width=True)

# --- Produto e PLD ---
df_produto = TradeMonitor(produto_escolhido, 0, datetime(ano, mes, 1), 1, config.CONNECTION_STRING_PORTFOLIO)
df_produto.carregar_dados_mercado()

# Filtrar PLD
df_pld = df_simulacao[(df_simulacao['dado'] == 'PLD (Sem limite)') &
                      (df_simulacao['sensibilidade'] == 'Original') &
                      (df_simulacao['data'].dt.month == mes) &
                      (df_simulacao['data'].dt.year == ano)][['data', 'valor', 'estudo']]
df_pld = df_pld.merge(
    df_estudo[['id_estudo', 'data']].rename(columns={'id_estudo': 'estudo', 'data': 'data_rodada'}),
    on='estudo', how='left'
)
df_pld_agg = df_pld.groupby('data_rodada')['valor'].mean().reset_index()

fig_comp = px.line()
fig_comp.add_scatter(x=df_pld_agg['data_rodada'], y=df_pld_agg['valor'], mode='lines+markers', name='PLD (Sem limite)')
fig_comp.add_scatter(x=df_produto.df[df_produto.df['produto'] == produto_escolhido]['data'],
                     y=df_produto.df[df_produto.df['produto'] == produto_escolhido]['preco'],
                     mode='lines+markers', name='Preço Produto')
fig_comp.update_layout(title="Comparativo: PLD (Sem limite) vs. Produto", xaxis_title="Data", yaxis_title="Preço (R$/MWh)", hovermode="x unified")
st.plotly_chart(fig_comp, use_container_width=True)

# --- Correlação entre Produtos ---
st.sidebar.header("\U0001F4CA Correlação entre Produtos")
dias_correlacao = st.sidebar.number_input("Número de dias para correlação:", min_value=1, max_value=90, value=10)

produtos_fixos = [
    "SE CON MEN JUN/25", "SE CON MEN JUL/25", "SE CON MEN AGO/25", "SE CON MEN SET/25",
    "SE CON MEN OUT/25", "SE CON MEN NOV/25", "SE CON MEN DEZ/25"
]

produtos_selecionados = st.sidebar.multiselect("Produtos a correlacionar:", produtos_fixos, default=produtos_fixos)

hoje = df_produto.df['data'].max()
inicio = hoje - timedelta(days=dias_correlacao)

df_filtrado = df_produto.df[
    (df_produto.df['produto'].isin(produtos_selecionados)) &
    (df_produto.df['data'] >= inicio)
]

# --- Heatmap de Correlação ---
df_pivot = df_filtrado.pivot(index='data', columns='produto', values='preco')
df_pivot = df_pivot[sorted(df_pivot.columns)]  # Ordenar colunas por nome

df_corr = df_pivot.corr()

fig_corr, ax = plt.subplots(figsize=(10, 6))
sns.heatmap(df_corr, annot=True, cmap="coolwarm", vmin=-1, vmax=1, ax=ax)
ax.set_title(f"Correlação de Preços - últimos {dias_correlacao} dias")
st.pyplot(fig_corr)


# --- Gráfico Histórico Completo ---
df_historico = df_produto.df[df_produto.df['produto'].isin(produtos_fixos)]

fig_hist = px.line(
    df_historico,
    x='data',
    y='preco',
    color='produto',
    markers=True,
    title="Histórico Completo dos Produtos",
    labels={'data': 'Data', 'preco': 'Preço (R$/MWh)', 'produto': 'Produto'}
)
fig_hist.update_layout(
    hovermode="x unified",
    xaxis=dict(rangeslider=dict(visible=True), type="date"),
    yaxis=dict(fixedrange=False)
)
st.plotly_chart(fig_hist, use_container_width=True)