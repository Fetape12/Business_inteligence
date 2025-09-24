import os
import pandas as pd
from .sem_operativa import RV
from datetime import datetime,date, timedelta
from sqlalchemy import text

class Vazao:

    @staticmethod
    def get_posto_regredido_203(vazao, m):
        if m == 1:
            return -0.4 + 1.476 * vazao
        if m == 2:
            return 0.4 + 1.449 * vazao
        if m == 3:
            return -0.2 + 1.477 * vazao
        if m == 4:
            return 0.3 + 1.453 * vazao
        if m == 5:
            return 1.7 + 1.32 * vazao
        if m == 6:
            return 0.3 + 1.419 * vazao
        if m == 7:
            return 0.2 + 1.436 * vazao
        if m == 8:
            return 0 + 1.462 * vazao
        if m == 9:
            return -0.1 + 1.477 * vazao
        if m == 10:
            return -0.1 + 1.467 * vazao
        if m == 11:
            return 0.1 + 1.457 * vazao
        if m == 12:
            return 0.1 + 1.457 * vazao

    @staticmethod
    def get_vazao(df_base, id_posto, data='', connection=''):
        # Itutinga ( (1) )
        if id_posto == 2:
            return df_base[1]

        # Itiquira II ( (259) )
        elif id_posto == 252:
            return df_base[259]

        # Sobradinho Incremental ( (169) )
        elif id_posto == 168:
            return df_base[169]

        # Itaparica Incremental ( (172) )
        elif id_posto == 171:
            return df_base[172]

        # Santana Nat. ( Posto Regredido )
        elif id_posto == 203:
            return Vazao.get_posto_regredido_203(df_base[201], data.month)

        # Bomb. S. Cecília ( Se (125) <= 190: [(125) * 119] / 190
            #                    Se (125) <= 209: 119
            #                    Se (125) <= 250: (125) - 90
            #                    Se (125) > 250: 160 )
        elif id_posto == 298:
            p_125 = df_base[125]
            if p_125 <= 190:
                return (p_125 * 119) / 190
            if p_125 <= 209:
                return 119
            if p_125 <= 250:
                return p_125 - 90
            if p_125 > 250:
                return 160

        # Santana ( (203) – (201) + (298) + max [ 0 ; (201) - 25 ] )
        elif id_posto == 315:
            p_203 = Vazao.get_vazao(df_base, 203, data)
            p_298 = Vazao.get_vazao(df_base, 298, data)
            return p_203 - df_base[201] + p_298 + max(0, df_base[201] - 25)

        # Vigário ( Mín [(315); 190 m3/s] )
        elif id_posto == 316:
            p_315 = Vazao.get_vazao(df_base,  315, data)
            return min(p_315, 190)

        # Vertimento Santana ( (315) – (316) )
        elif id_posto == 304:
            p_315 = Vazao.get_vazao(df_base,  315, data)
            p_316 = Vazao.get_vazao(df_base,  316, data)
            return p_315 - p_316

        # Ilha dos Pombos ( (130) – (298) - (203) + (304) )
        elif id_posto == 299:
            p_298 = Vazao.get_vazao(df_base,  298, data)
            p_203 = Vazao.get_vazao(df_base,  203, data)
            p_304 = Vazao.get_vazao(df_base,  304, data)
            return df_base[130] - p_298 - p_203 + p_304

        # Anta ( (129) – (298) – (203) + (304) )
        elif id_posto == 127:
            p_298 = Vazao.get_vazao(df_base,  298, data)
            p_203 = Vazao.get_vazao(df_base,  203, data)
            p_304 = Vazao.get_vazao(df_base,  304, data)
            return df_base[129] - p_298 - p_203 + p_304

        # Simplício ( Se (127) <= 430: max(0; (127) - 90)
            #             Se (127) > 430: 340
        elif id_posto == 126:
            p_127 = Vazao.get_vazao(df_base,  127, data)
            if p_127 <= 430:
                return max(0, p_127 - 90)
            else:
                return 340

        # Nilo Peçanha ( Min [(316) ; 144 ] )
        elif id_posto == 131:
            p_316 = Vazao.get_vazao(df_base,  316, data)
            return min(p_316, 144)

        # Lajes ( (202) + Min [ (201) ; 25 ] )
        elif id_posto == 132:
            return df_base[202] + min(df_base[201],25)

        # Fontes ( (Se (132) < 17: (132) ; Se não: 17) + Min [ (316)-(131) ; 34 ] )
        elif id_posto == 303:
            p_132 = Vazao.get_vazao(df_base,  132, data)
            p_131 = Vazao.get_vazao(df_base,  131, data)
            p_316 = Vazao.get_vazao(df_base,  316, data)
            if p_132 < 17:
                temp = p_132
            else:
                temp = 17
            return temp + min(p_316 - p_131, 34)

        # Pereira Passos ( (303) + (131) )
        elif id_posto == 306:
            p_303 = Vazao.get_vazao(df_base,  303, data)
            p_131 = Vazao.get_vazao(df_base,  131, data)
            return p_303 + p_131

        # Traição ( (117) + (118) )
        elif id_posto == 104:
            return df_base[117] + df_base[118]

        # Pedreira ( (118) )
        elif id_posto == 109:
            return df_base[118]

        # Billings + Pedras ( ((118) - 0.185) / 0.8103 )
        elif id_posto == 119:
            return (df_base[118] - 0.185) / 0.8103

        # Pedras ( (119) - (118) )
        elif id_posto == 116:
            p_119 = Vazao.get_vazao(df_base,  119, data)
            return p_119 - df_base[118]

        # Ponte Nova ( (161) * 0.0924 )
        elif id_posto == 160:
            return df_base[161] * 0.0924

        # Henry Borden ( (116) + 0.1[(161) - (117) - (118)] + (117) + (118) )
        elif id_posto == 318:
            p_116 = Vazao.get_vazao(df_base,  116, data)
            return p_116 + 0.1*(df_base[161] - df_base[117] - df_base[118]) + df_base[117] + df_base[118]

        # Billings + Pedras v2 ( (119) )
        elif id_posto == 320:
            return Vazao.get_vazao(df_base,  119, data)

        # Barra Bonita ( (237) - 0,1*[(161) – (117) – (118)] – (117) – (118) )
        elif id_posto == 37:
            return df_base[237] - 0.1*(df_base[161] - df_base[117] - df_base[118]) - df_base[117] - df_base[118]

        # Bariri ( (238) - 0,1*[(161) – (117) – (118)] – (117) – (118) )
        elif id_posto == 38:
            return df_base[238] - 0.1*(df_base[161] - df_base[117] - df_base[118]) - df_base[117] - df_base[118]

        # Ibitinga ( (239) - 0,1*[(161) – (117) – (118)] – (117) – (118) )
        elif id_posto == 39:
            return df_base[239] - 0.1*(df_base[161] - df_base[117] - df_base[118]) - df_base[117] - df_base[118]

        # Promissão ( (240) - 0,1*[(161) – (117) – (118)] – (117) – (118) )
        elif id_posto == 40:
            return df_base[240] - 0.1*(df_base[161] - df_base[117] - df_base[118]) - df_base[117] - df_base[118]

        # Nova Avanhandava ( (242) - 0,1*[(161) – (117) – (118)] – (117) – (118) )
        elif id_posto == 42:
            return df_base[242] - 0.1*(df_base[161] - df_base[117] - df_base[118]) - df_base[117] - df_base[118]

        # Três Irmãos ( (243) - 0,1*[(161) – (117) – (118)] – (117) – (118) )
        elif id_posto == 43:
            return df_base[243] - 0.1*(df_base[161] - df_base[117] - df_base[118]) - df_base[117] - df_base[118]

        # Ilha Solteira Artificial ( (244) - 0,1*[(161) – (117) – (118)] – (117) – (118) )
        elif id_posto == 44:
            return df_base[244] - 0.1*(df_base[161] - df_base[117] - df_base[118]) - df_base[117] - df_base[118]

        # Jupiá ( (245) - 0,1*[(161) – (117) – (118)] – (117) – (118) )
        elif id_posto == 45:
            return df_base[245] - 0.1*(df_base[161] - df_base[117] - df_base[118]) - df_base[117] - df_base[118]

        # Porto Primavera ( (246) - 0,1*[(161) – (117) – (118)] – (117) – (118) )
        elif id_posto == 46:
            return df_base[246] - 0.1*(df_base[161] - df_base[117] - df_base[118]) - df_base[117] - df_base[118]

        # Itaipu ( (266) - 0,1*[(161) – (117) – (118)] – (117) – (118) )
        elif id_posto == 66:
            return df_base[266] - 0.1*(df_base[161] - df_base[117] - df_base[118]) - df_base[117] - df_base[118]

        # Paulo Afonso ( (173) )
        elif id_posto == 175:
            return df_base[173]

        # Moxotó ( (173) )
        elif id_posto == 176:
            return df_base[173]

        # Segredo ( (76) + min [ 173.5 ; (73) – 10 ] )
        elif id_posto == 75:
            return df_base[76] + min(173.5, df_base[73] - 10)

        # Ilha Solteira Equivalente ( (243) + (34) )
        elif id_posto == 244:
            return df_base[243] + df_base[34]

        # Belo Monte ( (288) - (302) )
        elif id_posto == 292:
            return df_base[288] - Vazao.get_vazao(df_base, 302, data, connection)

        # Pimental ( Se (288) < (mês hidrog B): 0
        #            Se (288) > (mês hidrog B) + 13.900: 13.900
        #            Se não: (288) - (mês hidrog B) )
        elif id_posto == 302:
            list_datas_semana = RV.get_list_dates_rv_by_date(data)
            hidr = Vazao.get_hidrograma(min(list_datas_semana),max(list_datas_semana), connection).mean()[0]
            if df_base[288] > hidr + 13900:
                return df_base[288] - 13900
            elif df_base[288] < hidr:
                return df_base[288]
            return hidr

    @staticmethod
    def get_hidrograma(data_min, data_max, connection):
        table_name = 'hidrograma_bm'

        min_data = data_min.strftime('%Y-%m-%d')
        max_data = data_max.strftime('%Y-%m-%d')
        sql_command = '''
            SELECT data, round(b,0) AS hidr FROM urca.{0}
                WHERE data BETWEEN '{1}' AND '{2}';
        '''.format(table_name, min_data,max_data)
        result = connection.execute(text(sql_command)).fetchall()
        valores = pd.DataFrame(result, columns=['data', 'hidr']).set_index('data')
        return valores
