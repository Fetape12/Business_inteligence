import pandas as pd
import matplotlib.pyplot as plt
import seaborn as sns
import plotly.express as px
from sqlalchemy import create_engine, text
import config
from datetime import datetime

# ============ CONFIGURAÇÃO DE ESTILO ============
plt.style.use('seaborn-v0_8-darkgrid')
sns.set_palette("colorblind")

# ============ FUNÇÕES DE CARGA ============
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
            SELECT [data], [preco] FROM [portfolio].[preco_produto]
            WHERE [produto] = :produto
            AND [data] >= DATEADD(MONTH, -2, (
                SELECT MAX([data]) FROM [portfolio].[preco_produto] WHERE [produto] = :produto))
            ORDER BY [data]
        """
        with create_engine(self.connection_string).begin() as conn:
            self.df = pd.read_sql(text(sql_command), conn, params={"produto": self.produto}, parse_dates=['data'])

# ============ EXECUÇÃO PRINCIPAL ============
df_estudo, df_simulacao = carregar_dados_estudo_simulacao(config.CONNECTION_STRING_URCA)
mapeamento_subsistema = {1: "SE", 2: "S", 3: "NE", 4: "N"}
df_simulacao['subsistema'] = df_simulacao['id_subsistema'].map(mapeamento_subsistema)

# Produto fixado para teste
produto_escolhido = "SE CON MEN JUN/25"

# Extrair mês e ano
meses_abrev = {
    "JAN": 1, "FEV": 2, "MAR": 3, "ABR": 4, "MAI": 5, "JUN": 6,
    "JUL": 7, "AGO": 8, "SET": 9, "OUT": 10, "NOV": 11, "DEZ": 12
}

partes = produto_escolhido.split()
mes_abrev, ano_abrev = partes[-1].split("/")
mes = meses_abrev[mes_abrev.upper()]
ano = int("20" + ano_abrev)

# Tipo de dado fixado para teste
dado_selecionado = 'ENA MENSAL (%MLT)'

# Filtrar dados da simulação
filtro_base = (
    (df_simulacao['dado'] == dado_selecionado) &
    (df_simulacao['sensibilidade'] == 'Original') &
    (df_simulacao['data'].dt.month == mes) &
    (df_simulacao['data'].dt.year == ano)
)

df_dado_filtrado = df_simulacao[filtro_base][['data', 'valor', 'estudo', 'id_subsistema']]

# Adicionar data_rodada
df_dado_filtrado = df_dado_filtrado.merge(
    df_estudo[['id_estudo', 'data']].rename(columns={'id_estudo': 'estudo', 'data': 'data_rodada'}),
    on='estudo', how='left'
)

# Agrupar por rodada e subsistema
df_dado_agg = df_dado_filtrado.groupby(['data_rodada', 'id_subsistema']).agg({'valor': 'mean'}).reset_index()
df_dado_agg['subsistema'] = df_dado_agg['id_subsistema'].map(mapeamento_subsistema)

# Visualização
fig = px.line(
    df_dado_agg,
    x="data_rodada",
    y="valor",
    color="subsistema",
    markers=True,
    labels={"data_rodada": "Rodada", "valor": dado_selecionado, "subsistema": "Subsistema"},
    title=f"{dado_selecionado} por Subsistema e Rodada"
)
fig.update_layout(hovermode="x unified")
fig.show()

# Preço do produto
df_produto = TradeMonitor(
    produto=produto_escolhido,
    preco_compra=0,
    data_aporte=datetime(ano, mes, 1),
    mwm_dia=1,
    connection_string=config.CONNECTION_STRING_PORTFOLIO
)
df_produto.carregar_dados_mercado()

# Filtrar PLD (Sem limite) para comparação com produto
df_pld = df_simulacao[
    (df_simulacao['dado'] == 'PLD (Sem limite)') &
    (df_simulacao['sensibilidade'] == 'Original') &
    (df_simulacao['data'].dt.month == mes) &
    (df_simulacao['data'].dt.year == ano)
][['data', 'valor', 'estudo']]

# Adicionar data_rodada
df_pld = df_pld.merge(
    df_estudo[['id_estudo', 'data']].rename(columns={'id_estudo': 'estudo', 'data': 'data_rodada'}),
    on='estudo', how='left'
)

# Agregar média
df_pld_agg = df_pld.groupby('data_rodada')['valor'].mean().reset_index()

# Comparativo com produto
fig_comp = px.line()
fig_comp.add_scatter(x=df_pld_agg['data_rodada'], y=df_pld_agg['valor'], mode='lines+markers', name='PLD (Sem limite)')
fig_comp.add_scatter(x=df_produto.df['data'], y=df_produto.df['preco'], mode='lines+markers', name='Preço Produto')
fig_comp.update_layout(title="Comparação: PLD (Sem limite) vs. Produto", xaxis_title="Data", yaxis_title="Preço (R$/MWh)", hovermode="x unified")
fig_comp.show()