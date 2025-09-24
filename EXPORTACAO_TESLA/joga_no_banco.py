import pandas as pd
from sqlalchemy import create_engine, inspect
import os
import sys

# === Configurações do banco de dados ===
DATABASE_URCA = "urca"
SERVER = "urca-ti.database.windows.net"
USER = "dbmasteruser"
PASSWORD = "=-k]d<xyGQQZl08C_PSLPw+ZQVl|*.]4"
PORT = "1433"

CONNECTION_STRING_URCA = (
    f"mssql+pyodbc://{USER}:{PASSWORD}@{SERVER}:{PORT}/{DATABASE_URCA}?driver=ODBC+Driver+17+for+SQL+Server"
)
engine = create_engine(CONNECTION_STRING_URCA)

# === Caminho do Excel ===
caminho_excel = r"C:\Users\FelipeTartaroPereira\Documents\LIPE\exportacoes_usinas_detalhado.xlsx"

# === Nome da tabela e schema ===
nome_tabela = "exportacao_tesla"
schema_tabela = "urca"

# === Colunas-chave para comparação ===
colunas_chave = [
    'id_usina', 'data', 'exportacao', 'Usina', 'Semana', 'Preço R$',
    'Custo Garantia (R$)', 'Custo EUST (R$)', 'FEE (R$)', 'Contribuição CCEE (R$)',
    'Custo ESS (R$)', 'Custo Energia Reserva (R$)', 'Custo Encargo de Capacidade (R$)',
    'Outros Custos (R$)', 'Imposto EUST (R$)', 'Geração Vendida (R$)', 'CUSTO TOTAL (R$)'
]

# === Colunas numéricas que precisam de padronização de tipo ===
colunas_numericas = [
    'Preço R$', 'Custo Garantia (R$)', 'Custo EUST (R$)', 'FEE (R$)',
    'Contribuição CCEE (R$)', 'Custo ESS (R$)', 'Custo Energia Reserva (R$)',
    'Custo Encargo de Capacidade (R$)', 'Outros Custos (R$)',
    'Imposto EUST (R$)', 'Geração Vendida (R$)', 'CUSTO TOTAL (R$)'
]

try:
    # === Leitura do Excel ===
    df_final = pd.read_excel(caminho_excel)

    if df_final.empty:
        print("⚠️ A planilha está vazia. Nada foi enviado ao banco.")
        sys.exit(0)

    # Verifica se a tabela existe
    insp = inspect(engine)
    tabelas_existentes = insp.get_table_names(schema=schema_tabela)

    if nome_tabela not in tabelas_existentes:
        print(f"ℹ️ Tabela '{schema_tabela}.{nome_tabela}' não existe. Criando automaticamente...")
        df_final.head(0).to_sql(nome_tabela, engine, schema=schema_tabela, if_exists="replace", index=False)
        print(f"✅ Tabela '{schema_tabela}.{nome_tabela}' criada com sucesso.")

    # === Monta a query protegendo os nomes das colunas com colchetes
    colunas_sql = ', '.join(f"[{col}]" for col in colunas_chave)
    query_existente = f"""
        SELECT {colunas_sql}
        FROM [{schema_tabela}].[{nome_tabela}]
    """
    df_existente = pd.read_sql(query_existente, engine)

    # === Padroniza tipo da coluna 'data' e formata como string YYYY-MM-DD
    df_final['data'] = pd.to_datetime(df_final['data'], errors='coerce').dt.strftime('%Y-%m-%d')
    df_existente['data'] = pd.to_datetime(df_existente['data'], errors='coerce').dt.strftime('%Y-%m-%d')

    # === Padroniza os tipos das colunas numéricas para evitar erros no merge
    for col in colunas_numericas:
        df_final[col] = pd.to_numeric(df_final[col], errors='coerce')
        df_existente[col] = pd.to_numeric(df_existente[col], errors='coerce')

    # === Remove duplicatas comparando com dados existentes
    df_merge = df_final.merge(df_existente, on=colunas_chave, how='left', indicator=True)
    df_novos = df_merge[df_merge['_merge'] == 'left_only'].drop(columns=['_merge'])

    if df_novos.empty:
        print("✅ Nenhum dado novo para inserir. Todos os registros já existem.")
    else:
        df_novos.to_sql(nome_tabela, engine, schema=schema_tabela, if_exists="append", index=False)
        print(f"✅ {len(df_novos)} novos registros inseridos com sucesso na tabela '{schema_tabela}.{nome_tabela}'.")

except Exception as e:
    print(f"❌ Erro: {e}")
    sys.exit(1)
