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
# Função para extrair e processar o arquivo CSV do ZIP
def extrair_e_processar_zip(zip_path):
    date_obj = datetime.strptime(zip_path[-12:-4], "%Y%m%d")


    # Encontrar o próximo sábado
    date_1 = proximo_sabado(date_obj).strftime("%Y%m%d")

    # Definir date_2 como date_1 + 34 dias
    date_2 = (datetime.strptime(date_1, "%Y%m%d") + timedelta(days=34)).strftime("%Y%m%d")

    try:
        file_inside_zip = f"Deck_PrevMes_{zip_path[-12:-4]}/Arquivos Saida/Previsoes Subsistemas Finais/Total/Prev_{zip_path[-12:-4]}_Semanas_{date_1}_{date_2}.csv"
        with zipfile.ZipFile(zip_path, 'r') as z:
            with z.open(file_inside_zip) as f:
                df = pd.read_csv(f, delimiter=';', encoding='utf-8')

        print("Colunas do CSV:", df.columns.tolist())

        date_columns = [col for col in df.columns if '/' in col]
        if not date_columns:
            raise ValueError("Nenhuma coluna de datas encontrada no CSV.")

        semanas = []
        for i in range(0, len(date_columns), 2):
            if i + 1 < len(date_columns):
                inicio = datetime.strptime(date_columns[i], "%d/%m/%Y")
                fim = datetime.strptime(date_columns[i + 1], "%d/%m/%Y")
                semanas.append((inicio, fim))

        semana_operativa_labels = []
        for inicio, fim in semanas:
            mes = fim.strftime('%m')
            ano = fim.strftime('%Y')
            semana_numero = (fim.day - 1) // 7 + 1
            semana_operativa_labels.append(f"{ano}-{mes}-S{semana_numero}")

        X = [str(int(label.split('-')[2][-1])-1) for label in semana_operativa_labels]
        rv_labels = [f"rv{i}" for i in X]

        df_resultado = pd.DataFrame({
            'Semana_Inicio': [inicio.strftime('%d/%m/%Y') for inicio, _ in semanas],
            'Semana_Fim': [fim.strftime('%d/%m/%Y') for _, fim in semanas],
            'Semana_Operativa': semana_operativa_labels,
            'RV_Label': rv_labels
        })

        print(df_resultado)



###################################################TESSTEEEE#############
        # data_arquivo = '20250305'
        # # Criando nova lista de colunas corrigidas
        # colunas_corrigidas = df.columns.tolist()
        # prox_data = None  # Armazena a última data válida à direita

        # # Percorrendo as colunas e garantindo que "a", "a.1", etc. pegue a **última** data válida à direita
        # for i in range(1, len(colunas_corrigidas)):  # Percorrendo as colunas ímpares (que são as de data à esquerda)
        #     if "a" in colunas_corrigidas[i]:  # Se a coluna for um "a", "a.1", "a.2", etc.
        #         # A coluna à direita da string "a" (índice i + 1) será a data correta
        #         prox_data = colunas_corrigidas[i + 1]
        #         colunas_corrigidas[i] = prox_data
        #         colunas_corrigidas[i-1] = prox_data  # Substitui "a", "a.1", etc. pela última data válida à direita

        # # Atualizando os nomes das colunas no DataFrame
        # df.columns = ["Semanas"] + colunas_corrigidas[1:]  # Mantém a primeira coluna como está

        # # Patamares fixos (alternância Pesado, Médio, Leve)
        # patamares = ["Pesado", "Medio", "Leve"]

        # # Criando nova estrutura para o DataFrame final
        # dados = []

        # for i in range(1, len(df)):  # Ignorar a primeira linha ("Patamares")
        #     submercado = df.iloc[i, 0]  # Nome do submercado (S, NE, N)
        #     valores = df.iloc[i, 1:].values  # Valores de geração

        #     for j in range(0, len(colunas_corrigidas[1:]), 3):  # Pulando de 3 em 3 (Pesado, Médio, Leve)
        #         data_previsao = colunas_corrigidas[j + 1]  # Pegando a data corrigida correspondente
        #         for k, patamar in enumerate(patamares):
        #             idx = j + k  # Índice correto no DataFrame
        #             if idx < len(valores):  # Evita erro de índice
        #                 dados.append([data_previsao, patamar, submercado, valores[idx], data_arquivo])

        # # Criando DataFrame final no formato correto
        # df_final = pd.DataFrame(dados, columns=["data_previsao", "patamar", "submercado", "ger_eol", "data_arquivo"])

#######################################################

        rvx_row = ['RVX'] + [item for item in rv_labels for _ in range(3)]

        df.loc[-1] = rvx_row
        df.index = df.index + 1
        df = df.sort_index()

        print(df)
        return df_resultado, df

    except Exception as e:
        print(f"Erro ao processar CSV do ZIP: {e}")
        return None, None

# Função para detectar a codificação do arquivo
def detectar_codificacao(caminho_arquivo):
    with open(caminho_arquivo, 'rb') as f:
        raw_data = f.read()
    resultado = chardet.detect(raw_data)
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


def atualizar_dadger_rv(dadger_path, df, codificacao):
    RV_TOTAL_MES = contar_RV(df.columns[1])
    for n in range(RV_TOTAL_MES-int(dadger_path[-1])):
        try:
            rv_values = {}
            for col in df.columns[1:-3]:
                #if df[col][0] == dadger_path[-3:-1]+str(int(dadger_path[-1])+n):
                if df[col][0] == df.loc[0][1+(3*n)]:
                    patamar = df[col][1]
                    for i in range(2, len(df)):
                        subsistema = df["Semanas"][i]
                        if subsistema not in rv_values:
                            rv_values[subsistema] = {}
                        rv_values[subsistema][patamar] = df[col][i]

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
                            valores_formatados = [primeiro_valor+'.'] + [format_value(v) for v in valores[1:]]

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

def atualizar_dadger_rv_BDWEOL(dadger_path, codificacao):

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
    EST = 0
    for n in range(RV_TOTAL_MES-int(dadger_path[-1])):
        try:
            rv_values = RV_LISTA[n]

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
                        # Verifica se o estagio existe
                        if est == str(n+1):
                            EST = n+1
                            chave_subsistema = "S" if subsistema == "SUL" else subsistema

                            valores = [
                                rv_values[chave_subsistema]["Pesado"].split('.')[0],
                                rv_values[chave_subsistema]["Medio"].split('.')[0],
                                rv_values[chave_subsistema]["Leve"].split('.')[0]
                            ]

                            primeiro_valor = valores[0]  # Primeiro valor sem modificação
                            valores_formatados = [primeiro_valor+'.'] + [format_value(v) for v in valores[1:]]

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
#################################################################################################################
                        elif est != str(n+1) and int(est) > (EST):
                            EST = int(est)
                            for x in range(n+1,int(est)):
                                rv_values = RV_LISTA[x-1]
                                chave_subsistema = "S" if subsistema == "SUL" else subsistema

                                valores = [
                                    rv_values[chave_subsistema]["Pesado"].split('.')[0],
                                    rv_values[chave_subsistema]["Medio"].split('.')[0],
                                    rv_values[chave_subsistema]["Leve"].split('.')[0]
                                ]

                                primeiro_valor = valores[0]  # Primeiro valor sem modificação
                                valores_formatados = [primeiro_valor+'.'] + [format_value(v) for v in valores[1:]]

                                # Surv_valuesbstituir na linha original
                                partes[4] = valores_formatados[0]+'.'  # Primeiro valor (sem alteração)
                                if subsistema == "SUL":
                                    espaços = "    "
                                if subsistema == "NE":
                                    espaços = "     "
                                if subsistema == "N":
                                    espaços = "      "
                                #nova_linha = " ".join(partes[:5]) + " " + " ".join(valores_formatados[1:]) + "\n"
                                nova_linha = "".join(partes[0]) + "  "+''.join(partes[1]) + espaços+''.join(partes[2])+ "    "+''.join(str(x))+"   "+''.join(valores_formatados[:])
                                if len(valores_formatados[-1]+valores_formatados[-2]+valores_formatados[-3]) < 15:
                                    # Se a linha não tiver espaço suficiente para os valores formatados, adicionamos um espaço
                                    nova_linha = nova_linha + '0' + "\n"
                                else:
                                    nova_linha = nova_linha + "\n"

                                if x==(n+1):
                                    L = nova_linha
                                else:
                                    L = L + nova_linha
                            lines[i] = L

            with open(dadger_path, "w", encoding=codificacao) as file:
                file.writelines(lines)

            print("Arquivo dadger atualizado com sucesso!")

        except Exception as e:
            print(f"Erro ao atualizar o arquivo dadger: {e}")

# Caminho do arquivo ZIP
zip_path = r"C:\Users\FelipeTartaroPereira\Downloads\Deck_PrevMes_20250421.zip"
df_resultado, df_com_rvx = extrair_e_processar_zip(zip_path)

# Caminho do arquivo dadger.rv
dadger_path = r"C:\Users\FelipeTartaroPereira\Desktop\LIPE\WEOL_AUTO\dadger.rv0"

# Detectar codificação do arquivo dadger.rv
codificacao = detectar_codificacao(dadger_path)


def copiar_dadger(destino_base, arquivo_dadger):
    locale.setlocale(locale.LC_TIME, 'pt_BR.utf8')
    # Obtém o mês e o dia atual
    mes_atual = datetime.today().strftime('%B').encode('latin1').decode('utf-8')  # Nome do mês em português
    dia_atual = datetime.today().strftime('%d')  # Número do dia

    # Constrói o caminho de destino
    destino_final = os.path.join(destino_base, mes_atual, dia_atual)

    # Garante que o diretório de destino existe
    os.makedirs(destino_final, exist_ok=True)

    # Copia o arquivo para o destino
    shutil.copy(arquivo_dadger, destino_final)

    print(f"Arquivo {arquivo_dadger} copiado para {destino_final}")


print(f"A codificação do arquivo é: {codificacao}")

# Executar a função para atualizar o arquivo dadger.rv
#atualizar_dadger_rv(dadger_path, df_com_rvx, codificacao)
atualizar_dadger_rv_BDWEOL(dadger_path, codificacao)

destino_base = r"C:\Users\FelipeTartaroPereira\Urca Energia Participações Ltda\Urca Energia - Geral\_Preços 2025\dadger_rvx_weol"
arquivo_dadger = dadger_path  # Atualize com o caminho real
copiar_dadger(destino_base, arquivo_dadger)