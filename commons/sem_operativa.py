from datetime import date, timedelta
from dateutil.relativedelta import relativedelta, FR, SA
import calendar

class RV:

    @staticmethod
    # ENTRADA: data no formato Date
    # SAÍDA: Ano, mês e RV pertencente à data
    def get_rv_by_date(data: date):
        # Calcula o intervalo do dia até a próxima sexta
        data_proxima_sexta = data + relativedelta(weekday=FR(1))
        year = data.year
        month = data.month
        # Verifica se até a próxima sexta o mês não muda
        if (data_proxima_sexta.month == data.month):
            dia_primeiro = date(data.year, data.month, 1)
            data_primeiro_dia_mes_operativo = dia_primeiro - relativedelta(weekday=SA(-1))
            rv = (data - data_primeiro_dia_mes_operativo).days // 7
        # Se muda, trata-se da rv0 do mês seguinte
        else:
            year = (data + relativedelta(months=1)).year
            month = (data + relativedelta(months=1)).month
            rv = 0

        return year,month,rv

    @staticmethod
    # ENTRADA: ano, mês e rv (valores INT)
    # SAÍDA: data do primeiro dia (sábado) daquela rv em Date
    def get_date_by_rv(year, month, rv):
        dia_primeiro = date(year,month,1)
        primeiro_dia_mes_operativo = dia_primeiro - relativedelta(weekday=SA(-1))
        return primeiro_dia_mes_operativo + relativedelta(days=7*rv)

    @staticmethod
    # ENTRADA: ano, mês e rv (valores INT)
    # SAÍDA: data do primeiro dia (sábado) daquela rv em Date
    def get_list_dates_rv_by_date(date):
        ano, mes, rv = RV.get_rv_by_date(date)
        primeiro_dia = RV.get_date_by_rv(ano, mes, rv)
        return [primeiro_dia + timedelta(i) for i in range(7)]

    @staticmethod
    # ENTRADA: ano, mês, rv e quantidade de semanas para adiantar(valores INT)
    # SAÍDA: data do primeiro dia (sábado) daquela rv em Date
    def somar_rv(year, month, rv, n_passos):
        data_rv = RV.get_date_by_rv(year, month, rv)
        data_rv_somada = data_rv + timedelta(7 * n_passos)
        return RV.get_rv_by_date(data_rv_somada)

    @staticmethod
    # ENTRADA: ano e mes (valores INT)
    # SAÍDA: número de semanas operativas para o mês
    def get_n_semanas(year, month):
        n_semanas = 2
        while True:
            n_semanas += 1
            _, mes, _ = RV.somar_rv(year,month,0,n_semanas)
            if mes != month:
                return n_semanas - 1


    @staticmethod
    # ENTRADA: ano e mes (valores INT)
    # SAÍDA: número de dias da RV que estão dentro do mês
    def n_dias_mes(year, month, rv, month_in):
        data_inicial_rv = RV.get_date_by_rv(year, month, rv)
        data_final_rv = data_inicial_rv + timedelta(7)
        data_iterator = data_inicial_rv

        in_days = 0
        while data_iterator < data_final_rv:
            if data_iterator.month == month_in:
                in_days += 1
            data_iterator += timedelta(1)
        return in_days

    @staticmethod
    # ENTRADA: ano e mes (valores INT)
    # SAÍDA: dicionário com a quantidade de dias dentro do mês, para cada semana
    def qtd_dias_mes_por_rv(year, month):
        n_semanas = RV.get_n_semanas(year, month)
        dias_ponderados_por_semana = {}

        dias_primeira_rv = RV.n_dias_mes(year, month, 0, month)
        data_mes_seguinte = date(year,month,1) + relativedelta(months=1)
        dias_ultima_rv = 7 - RV.n_dias_mes(data_mes_seguinte.year, data_mes_seguinte.month, 0, data_mes_seguinte.month)

        # Primeira semana
        dias_ponderados_por_semana[0] = dias_primeira_rv
        # Semanas seguintes
        for sem in range(1, n_semanas+1):
            dias_ponderados_por_semana[sem] = 7
        # Ultima semana
        dias_ponderados_por_semana[n_semanas+1] = dias_ultima_rv

        return dias_ponderados_por_semana

    @staticmethod
    # ENTRADA: ano e mes (valores INT)
    # SAÍDA: quantidade de dias do mes
    def qtd_dias_mes(year, month):
        return calendar.monthrange(year, month)[1]

    @staticmethod
    # ENTRADA: data, dia da semana (0 - Segunda ... 6 - Domingo)
    # SAÍDA: data do última dia da semana passado na entrada
    def get_last_date_by_weekday(data, weekday):
        if weekday == 0:
            new_date = data + relativedelta(weekday=MO(-1))
        elif weekday == 1:
            new_date = data + relativedelta(weekday=TU(-1))
        elif weekday == 2:
            new_date = data + relativedelta(weekday=WE(-1))
        elif weekday == 3:
            new_date = data + relativedelta(weekday=TH(-1))
        elif weekday == 4:
            new_date = data + relativedelta(weekday=FR(-1))
        elif weekday == 5:
            new_date = data + relativedelta(weekday=SA(-1))
        elif weekday == 6:
            new_date = data + relativedelta(weekday=SU(-1))
        else:
            raise Exception('Dia de semana inválido')

        if new_date == data:
            return new_date - timedelta(7)
        else:
            return new_date

    @staticmethod
    def converter_mes(mes_nome):
        if mes_nome == 'janeiro':
            return '01'
        elif mes_nome == 'fevereiro':
            return '02'
        elif mes_nome == 'março':
            return '03'
        elif mes_nome == 'abril':
            return '04'
        elif mes_nome == 'maio':
            return '05'
        elif mes_nome == 'junho':
            return '06'
        elif mes_nome == 'julho':
            return '07'
        elif mes_nome == 'agosto':
            return '08'
        elif mes_nome == 'setembro':
            return '09'
        elif mes_nome == 'outubro':
            return '10'
        elif mes_nome == 'novembro':
            return '11'
        elif mes_nome == 'dezembro':
            return '12'

    @staticmethod
    def converter_mes_int_em_str(mes):
        if mes == 1:
            return 'Janeiro'
        elif mes == 2:
            return 'Fevereiro'
        elif mes == 3:
            return 'Março'
        elif mes == 4:
            return 'Abril'
        elif mes == 5:
            return 'Maio'
        elif mes == 6:
            return 'Junho'
        elif mes == 7:
            return 'Julho'
        elif mes == 8:
            return 'Agosto'
        elif mes == 9:
            return 'Setembro'
        elif mes == 10:
            return 'Outubro'
        elif mes == 11:
            return 'Novembro'
        elif mes == 12:
            return 'Dezembro'
