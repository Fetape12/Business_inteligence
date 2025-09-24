import pandas as pd
import numpy as np
from pathlib import Path
import config
import matplotlib.pyplot as plt
from sqlalchemy import create_engine, text
from sklearn.linear_model import LinearRegression
from datetime import datetime, timedelta
import os
import shutil
from datetime import datetime
import locale

folder_path = str(r'C:\Users\FelipeTartaroPereira\Documents\LIPE\VOLUMES_UHE')

folder_path = Path(folder_path)

data_hoje = datetime.today().strftime('%Y-%m-%d')
data_final = (datetime.today() - timedelta(days=1)).strftime('%Y-%m-%d')
data_inicial = (datetime.today() - timedelta(days=2)).strftime('%Y-%m-%d')

# Consulta SQL para obter os dados
query_rdh = text(f"SELECT * FROM urca.rdh WHERE tipo = 'Volume Percentual' AND data BETWEEN '{data_inicial}' AND '{data_final}'")
query_itaipu = text(f"SELECT * FROM urca.rdh WHERE tipo = 'nivel' AND cod_posto = '266' AND data BETWEEN '{data_inicial}' AND '{data_final}' AND cod_posto = 266")
with create_engine(config.CONNECTION_STRING_URCA).begin() as conn:
    rdh = pd.read_sql(query_rdh, conn)
    rdh_itaipu = pd.read_sql(query_itaipu, conn)
rdh['data'] = pd.to_datetime(rdh['data'])  # Converter para datetime
rdh_itaipu['data'] = pd.to_datetime(rdh_itaipu['data'])

import pandas as pd

def próximo_sábado():
    # Obtém a data atual
    hoje = pd.to_datetime("today")

    # Encontra o número do dia da semana (0 = segunda-feira, 6 = domingo)
    dia_da_semana = hoje.weekday()

    # Calcula a diferença de dias até o próximo sábado (5 = sábado)
    dias_ate_sábado = (4 - dia_da_semana + 7) % 7  # Garante que o cálculo sempre será positivo

    # Se hoje já for sábado, a diferença será zero, o que nos dá o próximo sábado
    próximo_sábado = hoje + pd.Timedelta(days=dias_ate_sábado)

    return próximo_sábado

# Data de previsão
data_prevista = próximo_sábado()

# Carregar dados do Excel
file_path = r"C:\Users\FelipeTartaroPereira\Documents\LIPE\VOLUMES_UHE\RESERVATORIOS.xlsx"
df_excel = pd.read_excel(file_path)

# Renomear colunas para garantir compatibilidade
df_excel = df_excel.rename(columns={df_excel.columns[0]: "cod_posto", df_excel.columns[5]: "tipo_posto"})

# Criar dicionário de previsão
def prever_valores(df, df_tipo_posto):
    # Dicionário de mapeamento RDH -> DEC
    mapeamento_codigos = {
        1: 1, 6: 6, 7: 7, 14: 14, 17: 17, 18: 18, 251: 21, 22: 20, 24: 24, 25: 25,
        206: 26, 207: 27, 205: 29, 209: 30, 31: 31, 33: 33, 237: 37, 240: 40, 243: 43,
        34: 34, 47: 47, 49: 49, 61: 61, 117: 117, 118: 118, 120: 120, 121: 121,
        122: 122, 123: 123, 202: 124, 263: 135, 255: 148, 155: 155, 156: 156,
        158: 162, 23: 203, 270: 251, 257: 257, 145: 276, 227: 227, 278: 278,
        279: 279, 99: 290, 247: 311, 57: 57, 71: 71, 73: 73, 74: 74, 76: 76,
        77: 77, 215: 86, 89: 89, 88: 88, 216: 90, 217: 91, 93: 93, 286: 95,
        110: 110, 111: 111, 115: 115, 169: 169, 172: 172, 254: 189, 190: 190,
        277: 272, 275: 275, 269: 277, 266: 66
    }

    previsoes = {}

    for cod_posto, grupo in df.groupby('cod_posto'):
        if cod_posto not in mapeamento_codigos:
            continue
        grupo = grupo.sort_values(by='data')
        grupo['dias'] = (grupo['data'] - grupo['data'].min()).dt.days

        X = grupo[['dias']]
        y = grupo['valor']

        if len(grupo) >= 2:
            modelo = LinearRegression()
            modelo.fit(X, y)

            modelo_itaipu = LinearRegression()
            modelo_itaipu.fit(X, rdh_itaipu['valor'].values)

            dias_previstos = (data_prevista - grupo['data'].min()).days
            valor_previsto = modelo.predict([[dias_previstos]])[0]
            valor_previsto_itaipu = modelo_itaipu.predict([[dias_previstos]])[0]
        else:
            valor_previsto = np.nan
        cod_corrigido = mapeamento_codigos.get(cod_posto, cod_posto)
        tipo_posto = df_tipo_posto[df_tipo_posto["cod_posto"] == cod_corrigido]["tipo_posto"].values
        if len(tipo_posto) > 0 and tipo_posto[0] == "fio dágua" and cod_posto != 266:
            valor_previsto = 0

        if cod_posto == 266:  # Condição específica para Itaipu
            cota_max = 220.3
            cota_min = 219.0
            if valor_previsto_itaipu <= cota_min:
                valor_previsto = 0
            else:
                valor_previsto = (valor_previsto_itaipu / cota_max) * 100
        if cod_corrigido == 203:  # Condição específica para Furnas
            print('opa 203')
        # Substituir cod_posto de acordo com o mapeamento
        previsoes[cod_corrigido] = valor_previsto

    return previsoes

# Gerar previsões
previsoes = prever_valores(rdh, df_excel)

# Substituir valores na planilha
df_excel["VOLUME"] = df_excel["cod_posto"].map(previsoes)
df_excel['VOLUME'].replace(np.nan, int(0), inplace=True)
df_excel['VOLUME'] = np.round(df_excel['VOLUME'],2)
dados_excel = dict(zip(df_excel["cod_posto"], df_excel["VOLUME"]))

#arquivo_excel = "RESERVATORIOS.xlsx"  # Substitua pelo caminho correto do Excel
arquivo_volumes = r"C:\Users\FelipeTartaroPereira\Documents\LIPE\VOLUMES_UHE\volume_uhe.csv"
arquivo_saida = r"C:\Users\FelipeTartaroPereira\Documents\LIPE\VOLUMES_UHE\volume_uhe_atualizado.csv"

# Processar o arquivo volumes_uhe
with open(arquivo_volumes, "r") as f:
    linhas = f.readlines()

with open(arquivo_saida, "w") as f:
    for linha in linhas:
        partes = linha.strip().split(";")
        if linha == linhas[0] or linha == linhas[-1]:
            f.write(linha)
        else:
            if len(partes) == 3:  # Formato correto: ID;VOLUME;TIPO
                cod_posto, volume, tipo = partes
                if int(cod_posto) in dados_excel:
                    volume = str(dados_excel[int(cod_posto)]).replace('.', ',')
                f.write(f"{cod_posto};{volume};{tipo}\n")
            else:
                f.write(linha)  # Mantém linhas que não seguem o padrão

def copiar_dadger(destino_base, arquivo_dadger):
    locale.setlocale(locale.LC_TIME, 'pt_BR.utf8')
    # Obtém o mês e o dia atual
    mes_atual = datetime.today().strftime('%B').encode('latin1').decode('utf-8')  # Nome do mês em português
    dia_atual = datetime.today().strftime('%d')  # Número do dia
    numero_mes = str(datetime.today().month)
    # Constrói o caminho de destino
    destino_final = os.path.join(destino_base, numero_mes+'_'+mes_atual, dia_atual)

    # Garante que o diretório de destino existe
    os.makedirs(destino_final, exist_ok=True)

    # Copia o arquivo para o destino
    shutil.copy(arquivo_dadger, destino_final)

    print(f"Arquivo {arquivo_dadger} copiado para {destino_final}")

destino_base = r"C:\Users\FelipeTartaroPereira\Urca Energia Participações Ltda\Urca Energia - Geral\_Preços 2025\dadger_rvx_weol"
arquivo_uhe = r'C:\Users\FelipeTartaroPereira\Documents\LIPE\VOLUMES_UHE\volume_uhe_atualizado.csv' # Atualize com o caminho real
copiar_dadger(destino_base, arquivo_uhe)

print("Valores atualizados na planilha.")