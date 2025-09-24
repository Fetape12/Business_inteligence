import numpy as np
import os
import pandas as pd
from .sem_operativa import RV
from .vazao_ena import Vazao
from datetime import datetime, timedelta, date
from itertools import combinations
from sqlalchemy import text

class Prevs:

    def __init__(self, file, ano, mes) -> None:
        df_format = pd.read_csv(file, sep='\s+', header=None)
        df_format.columns = ['index','id_posto', 0, 1, 2,3,4,5]
        df_format = df_format.drop(df_format[df_format['id_posto'] == 166].index)
        self.file = file
        self.df = df_format
        self.ano = ano
        self.mes = mes

    # Calcula e obtém a média ponderada equivalente aos dias do mês do objeto prevs
    def get_media_prevs(self):
        dias_ponderados = RV.qtd_dias_mes_por_rv(self.ano, self.mes)

        df = self.df
        df['media'] = df[dias_ponderados.keys()].apply(lambda x: x * dias_ponderados[x.name]).sum(axis=1) / RV.qtd_dias_mes(self.ano, self.mes)
        return df[['id_posto', 'media']].set_index('id_posto')

    def get_percentual_mlt(self, df_mlt, cod_posto, mes, year):
        medias_vazoes = self.get_media_prevs()
        media_posto = medias_vazoes.loc[cod_posto].values[0]
        mlt = df_mlt.loc[(df_mlt['mes'] == datetime(year, mes, 1)) & (df_mlt['id_posto'] == cod_posto), 'mlt'].values[0]
        return media_posto / mlt

    def get_percentuais_base(self, prevs_mlt, fator_multiplicador, data, conn):

        # Média
        df = self.get_media_prevs()

        # MLT
        mlt = prevs_mlt[prevs_mlt['mes'].dt.month == data.month].reset_index(drop=True).drop(columns='mes').set_index('id_posto')

        # Postos
        postos = pd.read_sql(text('SELECT cod_posto AS id_posto, subsistema AS id_sub FROM urca.posto;'), conn, index_col='id_posto')
        postos['fator_mult'] = postos['id_sub'].apply(lambda subsistema: fator_multiplicador[subsistema])

        perc = (df['media'] * postos['fator_mult'] / mlt['mlt']).dropna()
        return perc

    def get_locacional(self, prevs_mlt, fator_multiplicador, conn):
        # Média
        df = self.get_media_prevs()

        # MLT
        mlt = prevs_mlt[prevs_mlt['mes'].dt.month == self.mes].reset_index(drop=True).drop(columns='mes').set_index('id_posto')

        # Postos
        postos = pd.read_sql('SELECT cod_posto AS id_posto, subsistema AS id_sub FROM urca.posto;', conn, index_col='id_posto')
        postos['fator_mult'] = postos['id_sub'].apply(lambda subsistema: fator_multiplicador[subsistema])

        perc = (df['media'] * postos['fator_mult'] / mlt['mlt']).dropna()
        return perc

    def multiply_prevs(self, fator_multiplicador, conn):
        # Postos
        postos = pd.read_sql('SELECT cod_posto AS id_posto, subsistema AS id_sub FROM urca.posto;', conn, index_col='id_posto')
        postos['fator_mult'] = postos['id_sub'].apply(lambda subsistema: fator_multiplicador[subsistema])

        return self.df.set_index('id_posto').loc[:,0:5].apply(lambda sem: sem * postos['fator_mult']).dropna().round(0).astype(int).reset_index().reset_index()

    @staticmethod
    def gera_prevs_flat(prevs_mlt, percentuais_base, sensibilidade, data, out_path):
        # Obtem valores brutos de vazao mlt para o mes em questao
        mlt_mes = prevs_mlt[prevs_mlt['mes'].dt.month == data.month].reset_index(drop=True).drop(columns='mes').set_index('id_posto')
        # Multiplica mlt bruta pelo percentual do mes base (para manter o percentual em todos os meses seguintes)
        vazao = np.around((mlt_mes['mlt'] * percentuais_base).dropna())

        df_prevs = pd.DataFrame({1: vazao, 2: vazao, 3: vazao, 4: vazao, 5:vazao, 6:vazao}).reset_index()
        df_prevs = df_prevs.reset_index()
        df_prevs['index'] += 1

        # Formatar espaçamento prevs
        df_prevs = df_prevs.astype(int)
        df_prevs = df_prevs.astype(str)

        if sensibilidade == 'Original':
            prevs_name = f'{str(data.year)}{str(data.month).zfill(2)}-prevs.rv0'
        else:
            prevs_name = f'{str(data.year)}{str(data.month).zfill(2)}-prevs-{sensibilidade}.rv0'

        dir_path = os.path.join(out_path, prevs_name)

        Prevs.write_prevs(df_prevs, dir_path)

        new_prevs = Prevs(dir_path, data.year, data.month)
        return new_prevs

    @staticmethod
    def write_df_as_prevs(df_prevs, dir_path):
        df_prevs = df_prevs.reset_index()
        df_prevs['index'] += 1

        # Formatar espaçamento prevs
        df_prevs = df_prevs.astype(int)
        df_prevs = df_prevs.astype(str)

        Prevs.write_prevs(df_prevs, dir_path)

    @staticmethod
    def write_prevs(df, dir_path):
        with open(dir_path, 'w') as file:
            for index, id_posto, c1, c2, c3, c4, c5, c6 in df.values:
                index_str = str(index).rjust(6)
                id_posto_str = str(id_posto).rjust(5)
                c1_str = str(c1).rjust(10)
                c2_str = str(c2).rjust(10)
                c3_str = str(c3).rjust(10)
                c4_str = str(c4).rjust(10)
                c5_str = str(c5).rjust(10)
                c6_str = str(c6).rjust(10)
                file.write(index_str + id_posto_str + c1_str + c2_str + c3_str + c4_str + c5_str + c6_str + '\n')

    # Obtém MLT para o locacional selecionado
    # locacional:
    # 1: Subsistema
    # 2: REE
    # 3: Bacia
    # 4: Posto
    def get_mlt_ss_prevs(self, locacional, connection):
        if locacional == 1:
            coluna_agrupada = 'subsistema'
            df_nome = pd.read_sql('SELECT id_subsistema as id, nome FROM urca.subsistema;', connection)
        elif locacional == 2:
            coluna_agrupada = 'ree'
            df_nome = pd.read_sql('SELECT cod_ree as id, nome FROM urca.ree;', connection)
        elif locacional == 3:
            coluna_agrupada = 'bacia'
            df_nome = pd.read_sql('SELECT id_bacia as id, nome FROM urca.bacia;', connection)

        # Carregar postos
        sql_command = 'SELECT cod_posto,produtibilidade FROM urca.posto;'
        cod_prod = pd.read_sql(sql_command, connection)
        cod_prod = cod_prod.set_index('cod_posto')

        # Carregar MLT
        sql_command = f'''
            SELECT M.mes, M.mlt, P.subsistema, P.ree, P.bacia, M.id_posto
            FROM urca.mlt_vazao M
            INNER JOIN urca.posto P ON M.id_posto = P.cod_posto WHERE MONTH(M.mes) = {self.mes};'''
        df_mlt_mes = pd.read_sql(sql_command, connection)
        df_mlt_mes = df_mlt_mes.set_index('id_posto')

        df_mlt_mes['ena_bruta_mlt'] = df_mlt_mes['mlt'] * cod_prod['produtibilidade']
        df_enas = self.formatar_prevs(locacional, connection)

        mlt_bruta = df_mlt_mes[[coluna_agrupada, 'ena_bruta_mlt']].groupby(coluna_agrupada).sum()
        #mlt_bruta[coluna_agrupada] = mlt_bruta.merge(df_mlt_mes, left_index=True, right_on=coluna_agrupada)[coluna_agrupada]
        gerado_bruto = df_enas[['id_locacional', 'ena']].groupby('id_locacional').mean()

        # Calcular MLT e transformar em dict
        mlt_perc = round(gerado_bruto['ena'] * 100 / mlt_bruta['ena_bruta_mlt']).astype(int).reset_index()
        mlt_perc = mlt_perc.merge(df_nome, left_on='id_locacional', right_on='id').set_index('nome')[0].to_dict()

        return mlt_perc

    # -----------------------------------------------------------------------------
    # Formatação do arquivo prevs
    # -----------------------------------------------------------------------------
    def formatar_prevs(self, locacional, connection):
        if locacional == 1:
            loc = 'subsistema'
            sql_command = 'SELECT cod_posto,produtibilidade,subsistema as id_locacional FROM urca.posto;'
        elif locacional == 2:
            loc = 'ree'
            sql_command = 'SELECT cod_posto,produtibilidade,ree as id_locacional FROM urca.posto;'
        elif locacional == 3:
            loc = 'bacia'
            sql_command = 'SELECT cod_posto,produtibilidade,bacia as id_locacional FROM urca.posto;'
        cod_prod = pd.read_sql(sql_command, connection)
        cod_prod = cod_prod.set_index('cod_posto')

        df = self.df.drop(columns='index').copy()

        # Formatação de linhas e colunas
        cols = ['cod_posto', 1, 2, 3, 4, 5, 6]
        df.columns = cols
        df = df.set_index('cod_posto')

        # Remover linhas que não constam na tabela de postos do BD
        df = df[df.index.isin(cod_prod.index)]

        # Pegar diferenças de conjuntos para obter vazões não fornecidas
        idx1 = pd.Index(df.index)
        idx2 = pd.Index(cod_prod.index)
        postos_a_obter_vazao = idx2.difference(idx1)

        # Obter vazões não fornecida nos prevs
        for posto in postos_a_obter_vazao:
            for i in range (1,7):
                sem_i = date(self.ano, self.mes, 1) + timedelta((i-1)* 7)
                df.loc[posto,i] = Vazao.get_vazao(df.loc[:,i], posto, sem_i, connection)

        # Multiplicar produtibilidade (obter ENA)
        df = df.apply(lambda col: col * cod_prod['produtibilidade'])

        # Verticalizar tabela
        df = pd.melt(df.reset_index(), id_vars=['cod_posto'], value_vars=[1,2,3,4,5,6], var_name='semana', value_name='ena')

        # Obter locacional e calcular o ena para o posto
        df['id_locacional'] = pd.merge(df,cod_prod, left_on='cod_posto', right_index=True, how='left').id_locacional.values

        # Exceção para Itaipu REE (166)
        df.loc[df['cod_posto'] == 166, 'ena'] = 0

        df = df.drop(['cod_posto'], axis=1).groupby(['id_locacional','semana']).sum().reset_index()
        df = round(df,2)

        df['locacional'] = loc

        return df

    # -----------------------------------------------------------------------------
    # Gerar arquivo de diferenças prevs
    # -----------------------------------------------------------------------------
    @staticmethod
    def comparar(prevs_list, path_out, conn):
        # Gerar arquivos de diferenças entre prevs
        prevs_combinations = combinations(prevs_list, 2)
        for comb in prevs_combinations:
            prevs_dif = comb[0].df.copy()
            prevs_dif.loc[:,0:] = prevs_dif.loc[:, 0:] - comb[1].df.loc[:, 0:]
            nome_novo_prevs = os.path.basename(comb[0].file).split('.')[0] + '-' + os.path.basename(comb[1].file).split('.')[0] + '.rvx'
            Prevs.write_prevs(prevs_dif, path_out, nome_novo_prevs)

        # Plotar gráficos comaprativos
        df_todos_ss = []
        df_todos_ree = []
        df_todos_bacia = []
        for prevs in prevs_list:

            # Obter MLT por subsistema
            dict_ss = prevs.get_mlt_ss_prevs(locacional=1, connection=conn)
            df_tmp_subsistema = pd.DataFrame.from_dict([dict_ss]).melt(var_name='id_regiao', value_name='mlt')
            df_tmp_subsistema['file'] = os.path.basename(prevs.file)
            df_tmp_subsistema['locacional'] = 'Subsistema'

            # Obter MLT por REE
            dict_ree = prevs.get_mlt_ss_prevs(locacional=2, connection=conn)
            df_tmp_ree = pd.DataFrame.from_dict([dict_ree]).melt(var_name='id_regiao', value_name='mlt')
            df_tmp_ree['file'] = os.path.basename(prevs.file)
            df_tmp_ree['locacional'] = 'REE'

            # Obter MLT por bacia
            dict_bacia = prevs.get_mlt_ss_prevs(locacional=3, connection=conn)
            df_tmp_bacia = pd.DataFrame.from_dict([dict_bacia]).melt(var_name='id_regiao', value_name='mlt')
            df_tmp_bacia['file'] = os.path.basename(prevs.file)
            df_tmp_bacia['locacional'] = 'Bacia'

            df_todos_ss.append(df_tmp_subsistema)
            df_todos_ree.append(df_tmp_ree)
            df_todos_bacia.append(df_tmp_bacia)

        df_todos_ss = pd.concat(df_todos_ss).sort_values(by='id_regiao').reset_index(drop=True).drop(columns='locacional').pivot(columns='file', index='id_regiao')
        df_todos_ree = pd.concat(df_todos_ree).sort_values(by='id_regiao').reset_index(drop=True).drop(columns='locacional').pivot(columns='file', index='id_regiao')
        df_todos_bacia = pd.concat(df_todos_bacia).sort_values(by='id_regiao').reset_index(drop=True).drop(columns='locacional').pivot(columns='file', index='id_regiao')

        # Gerar excel
        with pd.ExcelWriter(os.path.join(path_out, 'results.xlsx')) as writer:
            df_todos_ss.to_excel(writer, sheet_name='Subsistema')
            df_todos_ree.to_excel(writer, sheet_name='REE')
            df_todos_bacia.to_excel(writer, sheet_name='Bacia')
