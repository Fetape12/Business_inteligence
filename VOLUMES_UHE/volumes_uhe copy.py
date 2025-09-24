import pandas as pd
import numpy as np
from pathlib import Path
import config
import matplotlib.pyplot as plt
from sqlalchemy import create_engine, text
from datetime import datetime, timedelta
from sqlalchemy import create_engine

folder_path = str(r'C:\Users\FelipeTartaroPereira\Desktop\LIPE\VOLUMES_UHE')

folder_path = Path(folder_path)
import pandas as pd
import numpy as np
from sklearn.linear_model import LinearRegression
from datetime import datetime, timedelta

data_hoje = datetime.today().strftime('%Y-%m-%d')
data_final = (datetime.today() - timedelta(days=1)).strftime('%Y-%m-%d')
data_inicial = (datetime.today() - timedelta(days=5)).strftime('%Y-%m-%d')

# Consulta SQL para obter os dados
query_rdh = text(f"SELECT * FROM urca.rdh WHERE tipo = 'Volume Percentual' AND data BETWEEN '{data_inicial}' AND '{data_final}'")

with create_engine(config.CONNECTION_STRING_URCA).begin() as conn:
    rdh = pd.read_sql(query_rdh, conn)
rdh['data'] = pd.to_datetime(rdh['data'])  # Converter para datetime

# Data de previsão
data_prevista = pd.Timestamp("2025-03-22")

# Carregar dados do Excel
file_path = r"C:\Users\FelipeTartaroPereira\Desktop\LIPE\VOLUMES_UHE\RESERVATORIOS.xlsx"
df_excel = pd.read_excel(file_path)

# Renomear colunas para garantir compatibilidade
df_excel = df_excel.rename(columns={df_excel.columns[0]: "cod_posto", df_excel.columns[5]: "tipo_posto"})

# Criar dicionário de previsão
def prever_valores(df, df_tipo_posto):
    previsoes = {}

    for cod_posto, grupo in df.groupby('cod_posto'):
        grupo = grupo.sort_values(by='data')
        grupo['dias'] = (grupo['data'] - grupo['data'].min()).dt.days

        X = grupo[['dias']]
        y = grupo['valor']

        if len(grupo) >= 2:  # Apenas se houver pelo menos 2 dias de dados para ajuste
            modelo = LinearRegression()
            modelo.fit(X, y)

            dias_previstos = (data_prevista - grupo['data'].min()).days
            valor_previsto = modelo.predict([[dias_previstos]])[0]
        else:
            valor_previsto = np.nan  # Caso haja apenas um dado, não é possível prever

        # Verificar se o posto é reservatório ou fio d'água
        tipo_posto = df_tipo_posto[df_tipo_posto["cod_posto"] == cod_posto]["tipo_posto"].values
        if len(tipo_posto) > 0 and tipo_posto[0].lower() == "fio d'água":
            valor_previsto = 0  # Se for fio d'água, definir valor como 0

        previsoes[cod_posto] = valor_previsto  # Armazenar previsão no dicionário

    return previsoes

# Gerar previsões
previsoes = prever_valores(rdh, df_excel)

# Substituir valores na planilha
df_excel["VOLUME"] = df_excel["cod_posto"].map(previsoes)

# Salvar o Excel atualizado
df_excel.to_excel(file_path, index=False)

import pandas as pd

# Caminhos dos arquivos
#arquivo_excel = "RESERVATORIOS.xlsx"  # Substitua pelo caminho correto do Excel
arquivo_volumes = r"C:\Users\FelipeTartaroPereira\Desktop\LIPE\VOLUMES_UHE\volume_uhe.csv"
arquivo_saida = r"C:\Users\FelipeTartaroPereira\Desktop\LIPE\VOLUMES_UHE\volume_uhe_atualizado.csv"

dados_excel = dict(zip(df_excel["cod_posto"], df_excel["VOLUME"]))

# Processar o arquivo volumes_uhe
with open(arquivo_volumes, "r", encoding="utf-8") as f:
    linhas = f.readlines()

with open(arquivo_saida, "w", encoding="utf-8") as f:
    for linha in linhas:
        partes = linha.strip().split(";")
        if len(partes) == 3:  # Formato correto: ID;VOLUME;TIPO
            cod_posto, volume, tipo = partes
            if cod_posto in dados_excel:
                volume = np.round(dados_excel[cod_posto],2)  # Substitui pelo novo valor do Excel
            f.write(f"{cod_posto};{volume};{tipo}\n")
        else:
            f.write(linha)  # Mantém linhas que não seguem o padrão

print("Arquivo atualizado com sucesso!")

print("Valores atualizados na planilha.")

# ger_eolica_hoje['data'] = pd.to_datetime(ger_eolica_hoje['data'])
# ger_eolica_hoje['data_range'] = pd.to_datetime(ger_eolica_hoje['data_range'])
# ger_eolica_hoje_drop = ger_eolica_hoje.drop(columns=['demanda'])
# ger_eolica_hoje_drop = ger_eolica_hoje_drop.reset_index().drop(columns={'index'})

# merged_data = pd.merge(ger_eolica_hoje_drop, result_df, how="inner",on=['data','data_range','estagio','submercado'])
# merged_data['carga_liquida'] = merged_data['demanda'] - merged_data['geracao_renovavel'] - merged_data['geracao_termica_minima']
# merged_data = merged_data.drop(columns=['id_aux'])

# try:
#     prev_carga_dessem= conn.execute(text("SELECT COUNT(*) FROM urca.{0} WHERE data_previsao='{1}';".format('prev_carga_dessem', date_str))).first()[0]
#     if prev_carga_dessem > 0:
#         logging.info('Informações prevs_carga_dessem atual já estão presentes no banco.')
#         sql_command = "DELETE FROM urca.{0} WHERE data_previsao='{1}';".format('prev_carga_dessem', date_str)
#         logging.info('Dados duplicados deletados com sucesso.')
#         conn.execute(text(sql_command))
#         os.remove(file)
# except:
#     print('Erro na inserção.')
# # Se existe, os remove do BD para colocar dados atuais
# merged_data.to_sql('prev_carga_dessem', con=conn, schema='urca', if_exists='append', index=False)
# print('Informações prev_carga_dessem adicionadas com sucesso!')
# logging.info('Informações prev_carga_dessem adicionadas com sucesso!')

# # Listar os arquivos .zip na pasta fornecida
# zip_files = [f for f in folder_path.iterdir() if f.is_file() and re.match(r"PrevCargaDESSEM_\d{4}-\d{2}-\d{2}\.zip", f.name)]


# for file in zip_files:
#     date_str = file.name.split('_')[-1].strip('.zip')
#     date_str = (datetime.strptime(date_str, '%Y-%m-%d')).strftime('%Y-%m-%d')
#     result_df = []

#     with zipfile.ZipFile(file, 'r') as zf:
#         for filename in zf.namelist():
#             with zf.open(filename) as file_in_zip:
#                 df = pd.read_csv(file_in_zip, sep=';')
#                 df['data_previsao'] = date_str
#                 df['data_previsao'] = pd.to_datetime(df['data_previsao'])
#                 df[['data_range', 'Horas']] = df['din_referencia'].str.split(' ', expand=True)
#                 df['data_range'] = pd.to_datetime(df['data_range'])
#                 df['Horas'] = pd.to_datetime(df['Horas'], format='%H:%M:%S')
#                 df['estagio'] = ((df['Horas'] - df['Horas'].min()).dt.total_seconds() / 1800).astype(int)
#                 df = df.drop(columns=['Horas','din_referencia'])
#                 df = df.rename(columns={'cod_areacarga': 'submercado','val_previsaocarga':'valores'})
#                 df['valores'] = df['valores'].str.replace(',', '.', regex=True).astype(float)
#                 df = df.drop(df.index[-1])
#                 df = df[df['data_range'] != df['data_previsao']].reset_index().drop(columns='index')
#                 lista_aux = []
#                 for i in range(0, len(df),2):
#                     if i + 1 < len(df):
#                         valores = round(df.iloc[i:i+2]['valores'].mean(),2)
#                         data_range = df.iloc[i]['data_range']
#                     lista_aux.append([valores,data_range])
#                     df_aux = pd.DataFrame(lista_aux, columns=['valores','data_range'])
#                 df2 = (df[(df['estagio'] <= 24) & (df['estagio'] > 0)]).drop(columns=['data_range','valores'])

#                 df2.reset_index(drop=True, inplace=True)
#                 df_aux.reset_index(drop=True, inplace=True)
#                 df = pd.concat([df2, df_aux], axis=1)
#                 result_df.append(df)

#     result_df = pd.concat(result_df, ignore_index=True)
#     result_df['estagio'] = result_df['estagio'].astype(int)
#     result_df['valores'] = result_df['valores'].astype(float)
#     result_df = result_df.sort_values(by=['data_range','estagio'])
#     result_df = result_df.rename(columns={"valores":"demanda"})
#     result_df['submercado'] = result_df['submercado'].replace('SECO','SE')