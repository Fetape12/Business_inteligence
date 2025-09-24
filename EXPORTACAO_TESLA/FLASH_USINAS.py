import os
import pandas as pd
import re
from datetime import datetime
from sqlalchemy import create_engine

# === Configuração do banco de dados ===
DATABASE_URCA = "urca"
SERVER = "urca-ti.database.windows.net"
USER = "dbmasteruser"
PASSWORD = "=-k]d<xyGQQZl08C_PSLPw+ZQVl|*.]4"
PORT = "1433"
CONNECTION_STRING_URCA = (
    f"mssql+pyodbc://{USER}:{PASSWORD}@{SERVER}:{PORT}/{DATABASE_URCA}?driver=ODBC+Driver+17+for+SQL+Server"
)
engine = create_engine(CONNECTION_STRING_URCA)

# === Caminho da pasta descompactada ===
folder_path = r"C:\Users\FelipeTartaroPereira\Documents\LIPE\TESLA"

# === Dicionário de associação direta ===
associacoes = {
    "Paranaiba III": "PROSPERIDADE 3",
    "Termorio I": "TERMORIO",
    "Termorio II": "TERMORIO",
    "Cubatão I": "UTE CUBATAO",
    "Cubatão II": "UTE CUBATAO",
    "Ibirité": "UT.IBIRITE",
    "Juiz de Fora": "JUIZ DE FORA",
    "Nova Piratininga": "NOV.PIRATININGA",
    "Termomacaé": "UT TERMOMACAE",
    "Seropédica": "SEROPEDICA",
    "Jorge Lacerda IV": "U.JLACERDA-C",
    "Jorge Lacerda III": "U.JLACERDA-B",
    "J. Lacerda A-1": "U.JLACERDA-A 1",
    "J. Lacerda A-2": "U.JLACERDA-A 2",
    "Prosperidade III": "PROSPERIDADE 3",
    "Canoas I": "CANOAS",
    "Canoas II": "CANOAS",
    "Candiota III": "CANDIOTA 3"
}

# === Caminhos relativos dentro da pasta descompactada ===
caminhos_dentro_pasta = [
    r"04. CONTRATAÇÃO/2025/04. Abril/26_04 - 02_05/Propostas Enviadas/OFERAS_TESLACOM_20250423.xlsx",
    r"04. CONTRATAÇÃO/2025/05. Maio/03_05 - 09_05/Propostas Enviadas/OFERAS_TESLACOM_20250429 -v2.xlsx",
    r"04. CONTRATAÇÃO/2025/05. Maio/10_05 - 16_05/Propostas Enviadas/OFERAS_TESLACOM_20250507.xlsx",
    r"04. CONTRATAÇÃO/2025/05. Maio/17_05 - 23_05/Propostas Enviadas/OFERAS_TESLACOM_20250514.xlsx",
    r"04. CONTRATAÇÃO/2025/05. Maio/24_05 -30_05/Propostas Enviadas/OFERAS_TESLACOM_20250521.xlsx",
    r"04. CONTRATAÇÃO/2025/06. Junho/31_05 -06_06/Propostas Enviadas/OFERAS_TESLACOM_20250529.xlsx",
    r"04. CONTRATAÇÃO/2025/06. Junho/07_06 - 13_06/Propostas Enviadas/OFERAS_TESLACOM_20250604.xlsx",
    r"04. CONTRATAÇÃO/2025/06. Junho/14_06 - 20_06/Propostas Enviadas/OFERAS_TESLACOM_20250611.xlsx",
    r"04. CONTRATAÇÃO/2025/06. Junho/21_06 - 27_06/Propostas Enviadas/OFERAS_TESLACOM_20250623.xlsx",
    r"04. CONTRATAÇÃO/2025/07. Julho/06_28 - 07_04/Propostas Enviadas/OFERAS_TESLACOM_20250625.xlsx",
    r"04. CONTRATAÇÃO/2025/07. Julho/07_05 - 07_11/Propostas Enviadas/OFERAS_TESLACOM_20250702.xlsx",
    r"04. CONTRATAÇÃO/2025/07. Julho/07_12 - 07_18/Propostas Enviadas/OFERAS_TESLACOM_20250709.xlsx",
    r"04. CONTRATAÇÃO/2025/07. Julho/07_19 - 07_25/Propostas Enviadas/OFERAS_TESLACOM_20250717.xlsx",
    r"04. CONTRATAÇÃO/2025/07. Julho/07_26 - 08_01/Propostas Enviadas/OFERAS_TESLACOM_20250724.xlsx",
    r"04. CONTRATAÇÃO/2025/08. Agosto/08_02 - 08_08/Propostas Enviadas/OFERAS_TESLACOM_20250731.xlsx",
    r"04. CONTRATAÇÃO/2025/08. Agosto/08_09 - 08_15/Propostas Enviadas/OFERAS_TESLACOM_20250807.xlsx",
    r"04. CONTRATAÇÃO/2025/08. Agosto/08_16 - 08_22/Propostas Enviadas/OFERAS_TESLACOM_20250813.xlsx",
    r"04. CONTRATAÇÃO/2025/08. Agosto/08_23 - 08_29/Propostas Enviadas/OFERAS_TESLACOM_20250821.xlsx",
    r"04. CONTRATAÇÃO/2025/08. Agosto/08_30 - 09_05/Propostas Enviadas/OFERAS_TESLACOM_20250828.xlsx",
    r"04. CONTRATAÇÃO/2025/09. Setembro/09_06 - 09_12/Propostas Enviadas/OFERAS_TESLACOM_20250903 R01.xlsx",
    r"04. CONTRATAÇÃO/2025/09. Setembro/09_13 - 09_19/Propostas Enviadas/OFERAS_TESLACOM_20250911.xlsx",
    r"04. CONTRATAÇÃO/2025/09. Setembro/09_20 - 09_26/Propostas Enviadas/OFERAS_TESLACOM_20250918.xlsx",
]

# === Função para extrair intervalo de datas do nome do caminho ===
def extrair_intervalo_datas(caminho):
    match = re.search(r"(\d{2})_(\d{2})\s*-\s*(\d{2})_(\d{2})", caminho)
    match_ano = re.search(r"(\d{4})", caminho)
    if match and match_ano and 'Julho' not in caminho and 'Agosto' not in caminho and 'Setembro' not in caminho:
        dia_ini, mes_ini, dia_fim, mes_fim = map(int, match.groups())
        ano = int(match_ano.group(1))
        return datetime(ano, mes_ini, dia_ini).date(), datetime(ano, mes_fim, dia_fim).date()
    else:
        mes_ini, dia_ini, mes_fim, dia_fim = map(int, match.groups())
        ano = int(match_ano.group(1))
        return datetime(ano, mes_ini, dia_ini).date(), datetime(ano, mes_fim, dia_fim).date()
# === Leitura de nomes e IDs das usinas ===
df_usinas = pd.read_sql("SELECT idusina, nome FROM urca.exportacao_usinas", engine)
nome_para_id = dict(zip(df_usinas['nome'], df_usinas['idusina']))

resultados = []

# === Iterar sobre os arquivos da pasta ===
for caminho_relativo in caminhos_dentro_pasta:
    caminho_absoluto = os.path.join(folder_path, caminho_relativo)
    print(f"\n🔍 Processando: {caminho_absoluto}")

    data_ini, data_fim = extrair_intervalo_datas(caminho_relativo)
    if not data_ini or not data_fim:
        print("❌ Intervalo de datas não encontrado.")
        continue

    try:
        df_excel = pd.read_excel(caminho_absoluto, header=6, usecols="D,I,R,T,V,X,Z,AB,AD,AF,AH")
    except FileNotFoundError:
        print(f"❌ Arquivo não encontrado: {caminho_absoluto}")
        continue

    df_excel.columns = ['NomeOriginal', 'Preço R$', 'Custo Garantia', 'Custo EUST', 'Imposto EUST',
                        'FEE', 'Contribuição CCEE', 'Custo ESS', 'Custo Energia Reserva',
                        'Encargo Capacidade', 'Outros Custos']
    df_excel['NomePadrao'] = df_excel['NomeOriginal'].map(associacoes)
    df_excel = df_excel.dropna(subset=['NomePadrao'])

    precos = df_excel.groupby('NomePadrao').agg('max')
    precos_dict = precos.to_dict(orient='index')

    idusinas = [nome_para_id[n] for n in precos.index if n in nome_para_id]
    if not idusinas:
        print("⚠️ Nenhuma usina válida encontrada.")
        continue

    ids_str = ','.join(map(str, idusinas))
    query = f"""
        SELECT id_usina, data, exportacao
        FROM urca.exportacao_boletim_diario_operacao
        WHERE data BETWEEN '{data_ini}' AND '{data_fim}'
        AND id_usina IN ({ids_str})
    """
    df_export = pd.read_sql(query, engine)
    df_export['data'] = pd.to_datetime(df_export['data']).dt.date
    df_export['Usina'] = df_export['id_usina'].map({v: k for k, v in nome_para_id.items()})
    df_export['Semana'] = f"{data_ini} a {data_fim}"
    df_export['Preço R$'] = df_export['Usina'].map(lambda x: precos_dict.get(x, {}).get('Preço R$', 0))

    # Aplica o desconto de 1,5% apenas para os cálculos financeiros
    df_export['exportacao_ajustada'] = df_export['exportacao'] * (1 - 0.015)

    # Custo Garantia (usa exportacao_ajustada)
    df_export['Custo Garantia (R$)'] = df_export['Usina'].map(
        lambda x: precos_dict.get(x, {}).get('Custo Garantia', 0)
    ) * df_export['exportacao'] * 24

    # Custo EUST (usa exportacao)
    df_export['Custo EUST (R$)'] = df_export['Usina'].map(
        lambda x: precos_dict.get(x, {}).get('Custo EUST', 0)
    ) * df_export['exportacao_ajustada'] * 24

    # FEE (usa exportacao_ajustada)
    df_export['FEE (R$)'] = df_export['Usina'].map(
        lambda x: precos_dict.get(x, {}).get('FEE', 0)
    ) * df_export['exportacao_ajustada'] * 24

    # Contribuição CCEE (usa exportacao_ajustada)
    df_export['Contribuição CCEE (R$)'] = df_export['Usina'].map(
        lambda x: precos_dict.get(x, {}).get('Contribuição CCEE', 0)
    ) * df_export['exportacao'] * 24

    # Custo ESS (usa exportacao)
    df_export['Custo ESS (R$)'] = df_export['Usina'].map(
        lambda x: precos_dict.get(x, {}).get('Custo ESS', 0)
    ) * df_export['exportacao_ajustada'] * 24

    # Custo Energia Reserva (usa exportacao_ajustada)
    df_export['Custo Energia Reserva (R$)'] = df_export['Usina'].map(
        lambda x: precos_dict.get(x, {}).get('Custo Energia Reserva', 0)
    ) * df_export['exportacao_ajustada'] * 24

    # Encargo Capacidade (usa exportacao)
    df_export['Custo Encargo de Capacidade (R$)'] = df_export['Usina'].map(
        lambda x: precos_dict.get(x, {}).get('Encargo Capacidade', 0)
    ) * df_export['exportacao_ajustada'] * 24

    # Outros Custos (usa exportacao_ajustada)
    df_export['Outros Custos (R$)'] = df_export['Usina'].map(
        lambda x: precos_dict.get(x, {}).get('Outros Custos', 0)
    ) * df_export['exportacao_ajustada'] * 24


    # Imposto EUST também com base no custo ajustado
    df_export['Imposto EUST (R$)'] = df_export['Custo EUST (R$)'] * df_export['Usina'].map(lambda x: precos_dict.get(x, {}).get('Imposto EUST', 0))

    # Geração Vendida (R$) também com base no valor ajustado
    df_export['Geração Vendida (R$)'] = df_export['Preço R$'] * df_export['exportacao'] * 24

    # Soma de todos os custos
    colunas_custo = [col for col in df_export.columns if col.endswith('(R$)')]
    df_export['CUSTO TOTAL (R$)'] = df_export[colunas_custo].sum(axis=1)

    df_export.drop(columns=["exportacao_ajustada"], inplace=True)
    resultados.append(df_export)

# === Concatenar todos os resultados e salvar ===
df_final = pd.concat(resultados, ignore_index=True)
df_final['data'] = df_final['data'].apply(lambda x: x.strftime('%Y-%m-%d'))
df_final.to_excel("exportacoes_usinas_detalhado.xlsx", index=False)
print("✅ Exportação salva com sucesso.")

########################################################################
import pandas as pd
import zipfile
import re
from datetime import datetime, timedelta
from sqlalchemy import create_engine

def obter_intervalo_semana(data):
    data = pd.to_datetime(data)
    sabado_anterior = data - timedelta(days=(data.weekday() + 2) % 7)
    sexta_posterior = sabado_anterior + timedelta(days=6)
    return f"{sabado_anterior.strftime('%Y-%m-%d')} a {sexta_posterior.strftime('%Y-%m-%d')}"


# === Configuração do banco de dados ===
DATABASE_URCA = "urca"
SERVER = "urca-ti.database.windows.net"
USER = "dbmasteruser"
PASSWORD = "=-k]d<xyGQQZl08C_PSLPw+ZQVl|*.]4"
PORT = "1433"
CONNECTION_STRING_URCA = (
    f"mssql+pyodbc://{USER}:{PASSWORD}@{SERVER}:{PORT}/{DATABASE_URCA}?driver=ODBC+Driver+17+for+SQL+Server"
)
engine = create_engine(CONNECTION_STRING_URCA)

# === Caminho do arquivo ZIP e planilha ===
zip_path = folder_path
excel_output = "exportacoes_usinas_detalhado.xlsx"
caminho_pdo = caminhos_dentro_pasta[-1]  # Último caminho da lista

# === Dicionário de associação direta ===
associacoes = {
    "Paranaiba III": "PROSPERIDADE 3",
    "Termorio I": "TERMORIO",
    "Termorio II": "TERMORIO",
    "Cubatão I": "UTE CUBATAO",
    "Cubatão II": "UTE CUBATAO",
    "Ibirité": "UT.IBIRITE",
    "Juiz de Fora": "JUIZ DE FORA",
    "Nova Piratininga": "NOV.PIRATININGA",
    "Termomacaé": "UT TERMOMACAE",
    "Seropédica": "SEROPEDICA",
    "Jorge Lacerda IV": "U.JLACERDA-C",
    "Jorge Lacerda III": "U.JLACERDA-B",
    "J. Lacerda A-1": "U.JLACERDA-A 1",
    "J. Lacerda A-2": "U.JLACERDA-A 2",
    "Prosperidade III": "PROSPERIDADE 3",
    "Canoas I": "CANOAS",
    "Canoas II": "CANOAS",
    "Candiota III": "CANDIOTA 3"
}

# === Leitura de nomes e IDs das usinas ===
df_usinas = pd.read_sql("SELECT idusina, nome FROM urca.exportacao_usinas", engine)
nome_para_id = dict(zip(df_usinas['nome'], df_usinas['idusina']))
id_para_nome = {v: k for k, v in nome_para_id.items()}

# Caminho do arquivo Excel (antes era "caminho_pdo" dentro do zip)
excel_path = os.path.join(folder_path, caminho_pdo)

# === Leitura do Excel do PDO ===
df_excel = pd.read_excel(excel_path, header=6, usecols="D,I,R,T,V,X,Z,AB,AD,AF,AH")
df_excel.columns = [
    'NomeOriginal', 'Preço R$', 'Custo Garantia', 'Custo EUST', 'Imposto EUST',
    'FEE', 'Contribuição CCEE', 'Custo ESS', 'Custo Energia Reserva',
    'Encargo Capacidade', 'Outros Custos'
]
df_excel['NomePadrao'] = df_excel['NomeOriginal'].map(associacoes)
df_excel = df_excel.dropna(subset=['NomePadrao'])
# === Agrupamento dos custos por usina padronizada ===
precos_pdo = df_excel.groupby('NomePadrao').agg('max')
precos_dict_pdo = precos_pdo.to_dict(orient='index')

# === Datas ===
data_hj = datetime.now().date()
data_ontem = data_hj - timedelta(days=1)

# === Filtragem das usinas da planilha e consulta no banco ===
idusinas_pdo = [nome_para_id[n] for n in precos_pdo.index if n in nome_para_id]
ids_str = ','.join(map(str, idusinas_pdo))

query_pdo = f"""
    SELECT id_usina, data, exportacao, patamar
    FROM urca.exportacao_programacao_diaria
    WHERE data BETWEEN '{data_ontem}' AND '{data_hj}'
    AND id_usina IN ({ids_str})
    AND exportacao != 0
"""
df_pdo = pd.read_sql(query_pdo, engine)
df_export['data'] = pd.to_datetime(df_export['data']).dt.date
# === Cálculo da exportação média diária ===
# Cálculo da exportação média diária
df_pdo_media = df_pdo.groupby(['id_usina', 'data'])['exportacao'].sum().reset_index()
df_pdo_media['exportacao'] = df_pdo_media['exportacao'] / 48  # Geração original
df_pdo_media['exportacao_ajustada'] = df_pdo_media['exportacao'] * (1 - 0.015)  # Para custos e receita

df_pdo_media['Usina'] = df_pdo_media['id_usina'].map(id_para_nome)
df_pdo_media['Preço R$'] = df_pdo_media['Usina'].map(lambda x: precos_dict_pdo.get(x, {}).get('Preço R$', 0))
df_pdo_media['Geração Vendida (R$)'] = df_pdo_media['Preço R$'] * df_pdo_media['exportacao'] * 24


# Custo Garantia (usa exportacao_ajustada)
df_pdo_media['Custo Garantia (R$)'] = df_pdo_media['Usina'].map(
    lambda x: precos_dict_pdo.get(x, {}).get('Custo Garantia', 0)
) * df_pdo_media['exportacao'] * 24

# Custo EUST (usa exportacao)
df_pdo_media['Custo EUST (R$)'] = df_pdo_media['Usina'].map(
    lambda x: precos_dict_pdo.get(x, {}).get('Custo EUST', 0)
) * df_pdo_media['exportacao_ajustada'] * 24

# FEE (usa exportacao_ajustada)
df_pdo_media['FEE (R$)'] = df_pdo_media['Usina'].map(
    lambda x: precos_dict_pdo.get(x, {}).get('FEE', 0)
) * df_pdo_media['exportacao_ajustada'] * 24

# Contribuição CCEE (usa exportacao_ajustada)
df_pdo_media['Contribuição CCEE (R$)'] = df_pdo_media['Usina'].map(
    lambda x: precos_dict_pdo.get(x, {}).get('Contribuição CCEE', 0)
) * df_pdo_media['exportacao'] * 24

# Custo ESS (usa exportacao)
df_pdo_media['Custo ESS (R$)'] = df_pdo_media['Usina'].map(
    lambda x: precos_dict_pdo.get(x, {}).get('Custo ESS', 0)
) * df_pdo_media['exportacao_ajustada'] * 24

# Custo Energia Reserva (usa exportacao_ajustada)
df_pdo_media['Custo Energia Reserva (R$)'] = df_pdo_media['Usina'].map(
    lambda x: precos_dict_pdo.get(x, {}).get('Custo Energia Reserva', 0)
) * df_pdo_media['exportacao_ajustada'] * 24

# Encargo Capacidade (usa exportacao)
df_pdo_media['Custo Encargo de Capacidade (R$)'] = df_pdo_media['Usina'].map(
    lambda x: precos_dict_pdo.get(x, {}).get('Encargo Capacidade', 0)
) * df_pdo_media['exportacao_ajustada'] * 24

# Outros Custos (usa exportacao_ajustada)
df_pdo_media['Outros Custos (R$)'] = df_pdo_media['Usina'].map(
    lambda x: precos_dict_pdo.get(x, {}).get('Outros Custos', 0)
) * df_pdo_media['exportacao_ajustada'] * 24

# Imposto EUST (usa Custo EUST)

df_pdo_media['Imposto EUST (R$)'] = df_pdo_media['Custo EUST (R$)'] * df_pdo_media['Usina'].map(lambda x: precos_dict_pdo.get(x, {}).get('Imposto EUST', 0))

colunas_custo = [col for col in df_pdo_media.columns if col.endswith('(R$)')]
df_pdo_media['CUSTO TOTAL (R$)'] = df_pdo_media[colunas_custo].sum(axis=1)
df_pdo_media.drop(columns=["exportacao_ajustada"], inplace=True)
# === APPEND ao Excel existente ===
try:
    df_existente = pd.read_excel(excel_output)
    df_final = pd.concat([df_existente, df_pdo_media], ignore_index=True)
except FileNotFoundError:
    df_final = df_pdo_media
df_final['data'] = pd.to_datetime(df_final['data'], errors='coerce').dt.strftime('%Y-%m-%d')
df_final['Semana'] = df_final['data'].apply(obter_intervalo_semana)

df_final.to_excel(excel_output, index=False)
print(f"✅ Dados do PDO adicionados com sucesso em: {excel_output}")
