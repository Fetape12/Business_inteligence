import pandas as pd
import zipfile
import chardet
from datetime import datetime
import calendar
from datetime import datetime, timedelta
import os
import shutil
from datetime import datetime
import locale
from sqlalchemy import create_engine, text
import config

def generate_dates(input_date: str):
    # Converter a string de entrada para um objeto datetime
    date_obj = datetime.strptime(input_date, "%Y%m%d")

    # Somar 4 dias para a primeira data
    date_1 = date_obj + timedelta(days=4)

    # Somar 39 dias para a segunda data
    date_2 = date_obj + timedelta(days=39)

    # Retornar as datas formatadas
    return date_1.strftime("%Y%m%d"), date_2.strftime("%Y%m%d")

def contar_RV(data):
    # Converte a data para o formato datetime
    data = datetime.strptime(data, "%d/%m/%Y")
    dia = data.day
    ano = data.year
    mes = data.month
    ultimo_dia_mes = calendar.monthrange(dia, mes)[1]
    ultimo_dia = datetime(ano, mes, ultimo_dia_mes).weekday()

    #mes operativo termina com sexta? Tem um estagio a mais caso nao
    if ultimo_dia == 4:
        sexta_count = 0
    else:
        sexta_count = 1

    # Conta as sextas-feiras no mês

    for dia in range(1, calendar.monthrange(ano, mes)[1] + 1):
        if calendar.weekday(ano, mes, dia) == 4:  # 4 corresponde a sexta-feira
            sexta_count += 1

    return sexta_count

def proximo_sabado(date_obj):
    # Se já for sábado, mantém a data, senão ajusta para o próximo sábado
    dias_ate_sabado = (5 - date_obj.weekday()) % 7  # 5 representa sábado
    if dias_ate_sabado == 0:
        dias_ate_sabado = 7  # Garante que se for sábado, vá para o próximo

    return date_obj + timedelta(days=dias_ate_sabado)

# Função para detectar a codificação do arquivo
def detectar_codificacao(caminho_arquivo):
    with open(caminho_arquivo, 'rb') as f:
        raw_data = f.read()
    resultado = chardet.detect(raw_data)
    print(f"A codificação do arquivo é: {resultado['encoding']}")
    return resultado['encoding']

def format_value(value):
    """
    Formata os valores para garantir que tenham exatamente 5 caracteres:
    - O ponto (.) é adicionado antes do preenchimento com zeros.
    - Se o número for menor que 10000, adicionamos zeros à esquerda até completar 5 caracteres.
    - Números de 5 ou mais dígitos não recebem o ponto e são mantidos como estão.
    """
    value = int(value)  # Garante que o valor seja inteiro
    if value < 10000:
        return f"{value:04d}."  # Adiciona ponto e zeros à esquerda
    return f"{value:05d}"  # Mantém como está se já tem 5 dígitos

def atualizar_dadger_rv_BDWEOL(dadger_path, codificacao,prox_REV=0):

    data_hoje = datetime.today().strftime('%Y-%m-%d')
    data_final = (datetime.today() - timedelta(days=1)).strftime('%Y-%m-%d')
    query_weol = text(f"SELECT * FROM urca.weol WHERE data_publicacao = '{data_final}'")
    with create_engine(config.CONNECTION_STRING_URCA).begin() as conn:
        weol = pd.read_sql(query_weol, conn)
    semanas = weol['data_previsao'].tolist()
    semana_operativa_labels = []
    for fim in semanas:
        mes = fim.strftime('%m')
        ano = fim.strftime('%Y')
        semana_numero = (fim.day - 1) // 7 + 1
        semana_operativa_labels.append(f"{ano}-{mes}-S{semana_numero}")

        X = [str(int(label.split('-')[2][-1])-1) for label in semana_operativa_labels]
        rv_labels = [f"rv{i}" for i in X]

        df_resultado = pd.DataFrame({
            'Semana_Operativa': semana_operativa_labels,
            'RV_Label': rv_labels
            })
    weol['RVX'] = df_resultado['RV_Label']
        # Mapeando os id_subsistema para os nomes desejados
    subsistema_map = {2: "S", 3: "NE", 4: "N"}
    weol["subsistema"] = weol["id_subsistema"].map(subsistema_map)

    RV_TOTAL_MES = contar_RV(weol['data_previsao'][0].strftime("%d/%m/%Y"))
    # Identificando o último valor único da coluna 'data_previsao'
    #ultimo_data_previsao = weol['data_previsao'].unique()[-1]

    # Removendo as linhas onde 'data_previsao' é igual ao último valor único encontrado
    datas_previsao = weol['data_previsao'].unique()
    # Lista para armazenar os dicionários RVX
    RV_LISTA = []

    # Iterando pelos diferentes RVX presentes no DataFrame
    for D in range(len(datas_previsao)):
        rvx = weol[weol['data_previsao'] ==  weol['data_previsao'].unique()[D]]['RVX'].unique()[0]
        rv_values_rvx = {}  # Dicionário para armazenar as informações de cada RVX
        rvx_data = weol[(weol['RVX'] == rvx) & (weol['data_previsao'] == weol['data_previsao'].unique()[D])]

        # Iterando pelos subsistemas dentro do RVX
        for subsistema in rvx_data['subsistema'].unique():
            subsistema_data = rvx_data[rvx_data['subsistema'] == subsistema]

            # Criando um dicionário onde cada patamar tem um único valor associado
            rv_values_rvx[subsistema] = {
                row['patamar'].strip(): f"{row['geracao_prev']:.1f}" for _, row in subsistema_data.iterrows() #strip para tirar os espaços
            }
    
        # Adiciona o dicionário específico de RVX à lista
        RV_LISTA.append(rv_values_rvx)

    for n in range(RV_TOTAL_MES-int(dadger_path[-1])+1):
        try:
            rv_values = RV_LISTA[n+prox_REV]

            with open(dadger_path, "r", encoding=codificacao) as file:
                lines = file.readlines()

            for i, line in enumerate(lines):
                if line.startswith("PQ"):
                    partes = line.split()
                    if len(partes) < 5:
                        continue

                    registro = partes[1]
                    subsistema = registro.split("_")[0]

                    if subsistema in ["SUL", "NE", "N"] and registro.endswith("_EOL"):
                        est = partes[3]
                        if est == str(n+1):
                            chave_subsistema = "S" if subsistema == "SUL" else subsistema

                            valores = [
                                rv_values[chave_subsistema]["Pesado"].split('.')[0],
                                rv_values[chave_subsistema]["Medio"].split('.')[0],
                                rv_values[chave_subsistema]["Leve"].split('.')[0]
                            ]

                            primeiro_valor = valores[0]  # Primeiro valor sem modificação
                            if len(primeiro_valor) < 5:
                                primeiro_valor = primeiro_valor+'.'
                            valores_formatados = [primeiro_valor] + [format_value(v) for v in valores[1:]]

                            # Surv_valuesbstituir na linha original
                            partes[4] = valores_formatados[0]+'.'  # Primeiro valor (sem alteração)
                            if subsistema == "SUL":
                                espaços = "    "
                            if subsistema == "NE":
                                espaços = "     "
                            if subsistema == "N":
                                espaços = "      "
                            #nova_linha = " ".join(partes[:5]) + " " + " ".join(valores_formatados[1:]) + "\n"
                            nova_linha = "".join(partes[0]) + "  "+''.join(partes[1]) + espaços+''.join(partes[2])+ "    "+''.join(partes[3])+"   "+''.join(valores_formatados[:])
                            if len(valores_formatados[-1]+valores_formatados[-2]+valores_formatados[-3]) < 15:
                                # Se a linha não tiver espaço suficiente para os valores formatados, adicionamos um espaço
                                nova_linha = nova_linha + '0' + "\n"
                            else:
                                nova_linha = nova_linha + "\n"
                            lines[i] = nova_linha

            with open(dadger_path, "w", encoding=codificacao) as file:
                file.writelines(lines)

            print("Arquivo dadger atualizado com sucesso!")

        except Exception as e:
            print(f"Erro ao atualizar o arquivo dadger: {e}")


# Caminho do arquivo ZIP
#zip_path = r"C:\Users\FelipeTartaroPereira\Downloads\Deck_PrevMes_20250421.zip"
#df_resultado, df_com_rvx = extrair_e_processar_zip(zip_path)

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
dadger_path = r"C:\Users\FelipeTartaroPereira\Documents\LIPE\WEOL_AUTO\dadger.rv0"
destino_base = r"C:\Users\FelipeTartaroPereira\Urca Energia Participações Ltda\Urca Energia - Geral\_Preços 2025\dadger_rvx_weol"
atualizar_dadger_rv_BDWEOL(dadger_path, detectar_codificacao(dadger_path),prox_REV=0)
copiar_dadger(destino_base, dadger_path)
#################INSERÇÃO MANUAL SEM BANCO DE DADOS########################
# def atualizar_dadger_rv(dadger_path, df, codificacao):
#     RV_TOTAL_MES = contar_RV(df.columns[1])
#     for n in range(RV_TOTAL_MES-int(dadger_path[-1])):
#         try:
#             rv_values = {}
#             for col in df.columns[1:-3]:
#                 #if df[col][0] == dadger_path[-3:-1]+str(int(dadger_path[-1])+n):
#                 if df[col][0] == df.loc[0][1+(3*n)]:
#                     patamar = df[col][1]
#                     for i in range(2, len(df)):
#                         subsistema = df["Semanas"][i]
#                         if subsistema not in rv_values:
#                             rv_values[subsistema] = {}
#                         rv_values[subsistema][patamar] = df[col][i]

#             with open(dadger_path, "r", encoding=codificacao) as file:
#                 lines = file.readlines()

#             for i, line in enumerate(lines):
#                 if line.startswith("PQ"):
#                     partes = line.split()
#                     if len(partes) < 5:
#                         continue

#                     registro = partes[1]
#                     subsistema = registro.split("_")[0]

#                     if subsistema in ["SUL", "NE", "N"] and registro.endswith("_EOL"):
#                         est = partes[3]
#                         if est == str(n+1):
#                             chave_subsistema = "S" if subsistema == "SUL" else subsistema

#                             valores = [
#                                 rv_values[chave_subsistema]["Pesado"].split('.')[0],
#                                 rv_values[chave_subsistema]["Medio"].split('.')[0],
#                                 rv_values[chave_subsistema]["Leve"].split('.')[0]
#                             ]

#                             primeiro_valor = valores[0]  # Primeiro valor sem modificação
#                             valores_formatados = [primeiro_valor+'.'] + [format_value(v) for v in valores[1:]]

#                             # Surv_valuesbstituir na linha original
#                             partes[4] = valores_formatados[0]+'.'  # Primeiro valor (sem alteração)
#                             if subsistema == "SUL":
#                                 espaços = "    "
#                             if subsistema == "NE":
#                                 espaços = "     "
#                             if subsistema == "N":
#                                 espaços = "      "
#                             #nova_linha = " ".join(partes[:5]) + " " + " ".join(valores_formatados[1:]) + "\n"
#                             nova_linha = "".join(partes[0]) + "  "+''.join(partes[1]) + espaços+''.join(partes[2])+ "    "+''.join(partes[3])+"   "+''.join(valores_formatados[:])
#                             if len(valores_formatados[-1]+valores_formatados[-2]+valores_formatados[-3]) < 15:
#                                 # Se a linha não tiver espaço suficiente para os valores formatados, adicionamos um espaço
#                                 nova_linha = nova_linha + '0' + "\n"
#                             else:
#                                 nova_linha = nova_linha + "\n"
#                             lines[i] = nova_linha

#             with open(dadger_path, "w", encoding=codificacao) as file:
#                 file.writelines(lines)

#             print("Arquivo dadger atualizado com sucesso!")

#         except Exception as e:
#             print(f"Erro ao atualizar o arquivo dadger: {e}")
##atualizar_dadger_rv(dadger_path, df_com_rvx, codificacao)