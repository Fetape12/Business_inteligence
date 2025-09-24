import calendar
import commons.database as db
import holidays
import math
import os
import pandas as pd
import pathlib
import re
from datetime import datetime, date
from dateutil.relativedelta import relativedelta
from sqlalchemy import text
from telegram.ext import Updater
import telegram


# Obtém número de horas do mês
def get_horas_mes(data):
    return calendar.monthrange(data.year, data.month)[1] * 24

# Obtém MWh multiplicado pelo total de horas do mes especificado
def get_mwm(vol_mwh, date):
    n_horas_mes = calendar.monthrange(date.year,date.month)[1] * 24
    return vol_mwh / n_horas_mes

# Obtém MWm
def get_mwh(vol_mwm, date):
    n_horas_mes = calendar.monthrange(date.year,date.month)[1] * 24
    return vol_mwm * n_horas_mes

def get_margem_bruta(volume_compra, pm_compra, volume_venda, pm_venda):
        margem_compra = volume_compra * pm_compra
        margem_venda = volume_venda * pm_venda
        margem_aberto = (volume_compra - volume_venda) * (pm_compra + pm_venda)
        return abs(margem_venda) - margem_compra + margem_aberto

def curto_prazo(data_ref, ano_cp, mes_cp):
    inicio_cp = date(ano_cp, mes_cp, 25)
    fim_cp = inicio_cp + relativedelta(months=1)
    fim_cp = [i for i in pd.bdate_range(date(fim_cp.year, fim_cp.month, 1), date(fim_cp.year, fim_cp.month, 28))
        if i not in holidays.Brazil(fim_cp.year)
        ][8].date()  # nono dia útil
    if (data_ref >= inicio_cp) & (data_ref <= fim_cp):
        return True
    return False

# Média ponderada
def media_ponderada(values):
    if not values:
        return 0
    peso = 0
    produto = 0
    for x, p in values:
        produto += x * p
        peso += p
    if peso == 0:
        return 0
    return produto / peso

# Buscar agentes cadastrados
def get_agentes(conn=None):
    sql_command = """
    SELECT idagente as id_agente, nome_empresarial as Nome, cnpj as CNPJ FROM portfolio.agente
    UNION
    SELECT id_agente, nome as Nome, cnpj as CNPJ FROM portfolio.agente_filial;
    """

    return db.read_table(sql_command, 'portfolio', conn)

# Obtém diferença entre meses de duas datas
def get_maturidade(d_ini, d_fim):
    n_meses = (d_fim.year - d_ini.year) * 12 + d_fim.month - d_ini.month
    return n_meses

def create_dataframe(mes_inicial, mes_final):
    x = []
    for data in pd.date_range(mes_inicial, mes_final, freq='MS'):
        for tipo in ['CON', 'I1', 'I5', 'I0']:
            if tipo.startswith('I'):
                tipos_preco = ['Spread']
            else:
                tipos_preco = ['Preço Fixo', 'Spread']
            for tipo_preco in tipos_preco:
                tmp_dict = {'mes':data,'tipo_energia':tipo, 'tipo_preco': tipo_preco}
                x.append(tmp_dict)

    x = pd.DataFrame.from_records(x)

    # Tirar Preço fixo de incentivadas
    #x['valor'] = np.nan

    return x

def parse_cnpj(cnpj: int):
    # Recebe um CNPJ como número inteiro e retorna cnpj formatada como string
    if math.isnan(cnpj):
        return ''
    cnpj_str = str(int(cnpj)).zfill(14)
    sufixo = '/' + cnpj_str[-6:-2] + '-' + cnpj_str[-2:]
    prefixo = cnpj_str[:2] + '.' + cnpj_str[2:5] + '.' + cnpj_str[5:8]
    cnpj_str = prefixo + sufixo
    return cnpj_str

def value_cnpj(cnpj:str):
    # Retorna apenas os caracteres numéricos do CNPJ
    return re.sub(r'\D', '', cnpj)

def preco_bbce_to_mysql(df_bbce, connection):
    table_name = 'preco_bbce'
    engine_str = str(connection.engine.url)
    database = connection.engine.url.database

    data = df_bbce

    # Converter coluna de horários em datetime
    data['Data/Hora'] = pd.to_datetime(data['Data/Hora'], format='%d/%m/%Y %H:%M:%S')

    # Informar operações não inseridas
    for id_prod, data_hora in data.loc[data['Produto'].isnull(), ['ID', 'Data/Hora']].values:
        print(f'Erro de inserção do produto ID - {id_prod}, negociado em {data_hora.strftime("%d/%m/%Y às %H:%M")}')

    data = data[data['Produto'].notnull()].drop(columns='ID')
    # Remover linhas que estão fora do padrão (antes, produtos serão transformados em uppercase para remover
    # diferenças de maiúsculo e minúsculo)
    data.Produto = data.Produto.str.upper()
    data = data.drop(data[data.Produto.apply(lambda x: (' - SPREAD' not in x) & (' - PREÇO FIXO' not in x))].index, axis=0)

    # Separar linha de produtos em produto e tipo
    data['Tipo'] = data.Produto.apply(lambda x: 0 if x.split(' - ')[1] == 'SPREAD' else 1)
    data['Produto'] = data.Produto.apply(lambda x: x.split(' - ')[0]).str.rstrip()

    # Renomear
    data = data.rename(columns={'Produto': 'produto', 'Data/Hora': 'data_hora', 'MWm': 'volume', 'Preço (R$)': 'preco', 'Tipo': 'tipo'})

    sql_command = "DELETE FROM urca.{0} WHERE CONVERT(VARCHAR(10), data_hora) = '{1}';".format(table_name, datetime.date(data['data_hora'][0]).strftime('%Y-%m-%d'))
    connection.execute(text(sql_command))
    data.to_sql(table_name, con=engine_str, schema=database, if_exists='append', index=False)

def insere_novo_agente(razao_social, cnpj):
    search_id_sql = f"SELECT idagente FROM portfolio.agente where cnpj='{cnpj}';"
    last_id_sql = 'SELECT MAX(idagente) + 1 FROM portfolio.agente;'

    connection = db.connect_database('portfolio')
    with connection.begin() as connect:
        cursor_search_id = connect.execute(text(search_id_sql))
        id_agente = cursor_search_id.fetchall()
        if id_agente:
            print('Agente já existente. Apenas inserindo rating.')
            id_agente = id_agente[0][0]
        else:
            cursor_last_id = connect.execute(text(last_id_sql))
            id_agente = cursor_last_id.fetchone()[0]

            # INSERÇÃO DE AGENTE
            insert_sql = f"INSERT INTO portfolio.agente (idagente, nome_empresarial, sigla, cnpj) VALUES ({id_agente}, '{razao_social}', '{razao_social}', '{cnpj}');"
            db.run_query(text(insert_sql), conn=connect)

        search_id_sql = f"SELECT id_rating_aprovado FROM portfolio.rating_agente where id_agente={id_agente};"
        cursor_search_id = connect.execute(text(search_id_sql))
        id_rating_aprovado = cursor_search_id.fetchall()
        if id_rating_aprovado:
            print('Agente já possui rating, operação é inválida.')
            raise Exception('Agente já está completo no banco de dados"')

        # INSERÇÃO DE RATING
        insert_rating_sql = f'INSERT INTO portfolio.rating_agente (id_agente, rating_metrica, id_rating_aprovado, nota_final) VALUES ({id_agente}, NULL, 9, NULL);'
        db.run_query(text(insert_rating_sql), conn=connect)

        # Adicionar na tabela de histórico
        sql_add_historico = f'''
            INSERT INTO portfolio.rating_historico (id_agente, rating_metrica, id_rating_aprovado, nota_final, data_modificacao, operador)
            VALUES (
                {id_agente},
                NULL,
                (SELECT idrating FROM portfolio.rating WHERE rating = 'H'),
                NULL,
                '{datetime.now()}',
                'Sistema'
            )
        '''
        connect.execute(sql_add_historico)

    return id_agente

def gerar_margem_bruta_sem_cp(df, conn):
    df_margem = pd.DataFrame()
    df_margem['mes'] = pd.date_range(start=df['Data Inicio'].min(), end=df['Data Fim'].max(), freq='MS')

    sql_command = 'SELECT min(data) as mes, AVG(preco) as pld FROM urca.pld WHERE id_subsistema = 1 AND year(data) >= 2022 GROUP BY YEAR(data), MONTH(data) ORDER BY min(data);'
    df_pld = pd.read_sql(text(sql_command), conn, parse_dates='mes')

    df_margem = df_margem.merge(df_pld.round(2), on='mes')

    vol_compra = []
    vol_venda = []
    pm_compra = []
    pm_venda = []
    exposicao_mwm = []
    compra = []
    venda = []
    margem_bruta = []
    rs_mwh = []
    df_op = []
    for mes in df_margem['mes'].unique():
        mes_datetime = pd.to_datetime(mes)
        horas_mes = get_horas_mes(mes_datetime)
        df_tmp = df[
            (df['Data Inicio'] == mes) &
            (df['Carteira'] == 'Trading') &
            (df['Tipo de Energia'] == 'CONVENCIONAL') &
            (df['Data Operação'] <= datetime(mes_datetime.year, mes_datetime.month, 20)) &
            (df['Unidade'] != 'URCA FICTÍCIA')
        ]
        pld_tmp = df_margem.loc[df_margem['mes'] == mes, 'pld'].values[0]
        vol_compra_tmp = df_tmp.loc[df_tmp['C/V'] == 'Compra', 'Volume MWm'].sum().round(2)
        vol_venda_tmp = - df_tmp.loc[df_tmp['C/V'] == 'Venda', 'Volume MWm'].sum().round(2)
        pm_compra_tmp = round(media_ponderada(df_tmp.loc[df_tmp['C/V'] == 'Compra', ['Preço Final', 'Volume MWm']].to_numpy().tolist()), 2)
        pm_venda_tmp = round(media_ponderada(df_tmp.loc[df_tmp['C/V'] == 'Venda', ['Preço Final', 'Volume MWm']].to_numpy().tolist()), 2)
        if (vol_compra_tmp - vol_venda_tmp) > 0:
            mgm_compra = vol_compra_tmp * pm_compra_tmp * horas_mes
            mgm_venda = (vol_venda_tmp * pm_venda_tmp * horas_mes) + ((vol_compra_tmp - vol_venda_tmp) * pld_tmp * horas_mes)
        else:
            mgm_compra = (vol_compra_tmp * pm_compra_tmp * horas_mes) + ((vol_venda_tmp - vol_compra_tmp) * pld_tmp * horas_mes)
            mgm_venda = (vol_venda_tmp * pm_venda_tmp * horas_mes)
        margem_bruta_tmp = mgm_venda - mgm_compra
        rs_mwh_tmp = margem_bruta_tmp / (max([vol_compra_tmp, vol_venda_tmp]) * horas_mes)

        vol_compra.append(vol_compra_tmp)
        vol_venda.append(vol_venda_tmp)
        pm_compra.append(pm_compra_tmp)
        pm_venda.append(pm_venda_tmp)
        exposicao_mwm.append(vol_compra_tmp - vol_venda_tmp)
        compra.append(mgm_compra)
        venda.append(mgm_venda)
        margem_bruta.append(margem_bruta_tmp)
        rs_mwh.append(rs_mwh_tmp)
        df_op.append(df_tmp)

    df_margem['vol_compra'] = vol_compra
    df_margem['pm_compra'] = pm_compra
    df_margem['vol_venda'] = vol_venda
    df_margem['pm_venda'] = pm_venda
    df_margem['exposicao_mwm'] = exposicao_mwm
    df_margem['venda'] = venda
    df_margem['compra'] = compra
    df_margem['margem_bruta'] = margem_bruta
    df_margem['RS_MWh'] = rs_mwh

    df_op = pd.concat(df_op)
    df_op[['#Boleta', 'Data Operação', 'Responsavel', 'Data Inicio', 'Data Fim', 'C/V', 'Grupo', 'Razão Social', 'Tipo de Energia', 'Preço Tipo', 'Preço Final', 'Volume Final', 'Volume MWm']].to_excel('operacoes.xlsx')
    df_margem.to_excel('margem.xlsx')

def local_pasta_rede() -> pathlib.Path:
    '''Função retorna a pasta da rede. Exemplo: "C:\\Users\\-usuario-\\Urca Energia Participações Ltda\\Urca Energia - Geral"'''
    # PATH_BASE = pathlib.Path(re.search(r'.+Users\\(.+?)\\', str(pathlib.Path.cwd())).group()).joinpath(r'Urca Energia Participações Ltda\Urca Energia - Geral/')
    # if os.path.exists(PATH_BASE):
    #     return PATH_BASE

    PATH_BASE = re.search(r'.+Users\\(.+?)\\.*Geral[^\\]*', str(pathlib.Path.cwd()))
    if PATH_BASE:
        PATH_BASE = pathlib.Path(PATH_BASE.group())
        if os.path.exists(PATH_BASE):
            return PATH_BASE

    PATH_BASE = re.search(r'.+Users\\', str(pathlib.Path.cwd())).group()
    while True:
        with os.scandir(PATH_BASE) as entries:
            dirs = [entry.name for entry in entries if entry.is_dir()]
        for i, dir in enumerate(dirs):
            print(f'{i+1}. {dir}')
        escolha = input('Escolha um número para navegar para o diretório correspondente ou pressione enter para selecionar o diretório atual: ')
        if escolha == '':
            break
        else:
            PATH_BASE = os.path.join(PATH_BASE, dirs[int(escolha)-1])
    return pathlib.Path(PATH_BASE)


def retorna_bool(valor)->bool:
    if valor is None:
        return False
    if valor.lower() in ('y', 'yes', 't', 'true', 'on', '1'):
        return True
    if valor.lower() in ('n', 'no', 'f', 'false', 'off', '0','none'):
        return False

def split_and_send_message(chat_id: str, updater: Updater, text: str, chunk_size: int = 4096) -> None:
    """Divide uma mensagem longa em partes menores e as envia sequencialmente para um chat no Telegram."""
    if len(text) <= chunk_size:
        updater.bot.sendMessage(chat_id, text, parse_mode=telegram.ParseMode.MARKDOWN)
    else:
        for i in range(0, len(text), chunk_size):
            updater.bot.sendMessage(chat_id, text[i:i+chunk_size], parse_mode=telegram.ParseMode.MARKDOWN)
