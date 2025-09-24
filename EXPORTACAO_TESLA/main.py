import pandas as pd
import datetime
from dateutil.relativedelta import relativedelta
import calendar
import requests
from io import BytesIO

def get_operative_week(date):
    # Encontrar o sábado anterior (ou igual) ao primeiro dia do mês
    first_day_of_month = datetime.date(date.year, date.month, 1)
    start = first_day_of_month
    while start.weekday() != 5:  # 5 = sábado
        start -= datetime.timedelta(days=1)

    # Gerar semanas de sábado a sexta por pelo menos 6 semanas (suficiente para todos os meses)
    weeks = []
    for _ in range(7):  # normalmente há até 6 semanas em um mês, usamos 7 por segurança
        end = start + datetime.timedelta(days=6)
        weeks.append((start, end))
        start = start + datetime.timedelta(days=7)

    # Procurar a semana onde a data está contida
    for start, end in weeks:
        if start <= date <= end:
            return start, end

    # fallback de segurança (nunca deveria chegar aqui)
    raise ValueError("Data fora de qualquer semana operativa.")



def build_and_load_xlsx():
    today = datetime.date.today() - datetime.timedelta(days=17)
    year = today.year
    month = today.month

    # Nome do mês em português
    mes_nome_pt = {
        1: 'Janeiro', 2: 'Fevereiro', 3: 'Março', 4: 'Abril', 5: 'Maio', 6: 'Junho',
        7: 'Julho', 8: 'Agosto', 9: 'Setembro', 10: 'Outubro', 11: 'Novembro', 12: 'Dezembro'
    }[month]

    # Semana operativa
    start_week, end_week = get_operative_week(today)
    start_str = start_week.strftime('%d_%m')
    end_str = end_week.strftime('%d_%m')
    week_folder = f"{start_str}%20-%20{end_str}"

    # Caminho base do Dropbox
    base_url = "https://www.dropbox.com/scl/fo/occ4ri0ckvg6skur7uh8u/AH2eZNdFQkNWYMtDmuWU-30/04.%20CONTRATA%C3%87%C3%83O"
    folder_path = f"{year}/{month:02d}.%20{mes_nome_pt}/{week_folder}/Propostas%20Enviadas"


    # start_week / end_week já correspondem à semana corrente
    # -------------------------------------------------------
    # Semana anterior
    prev_start_week = start_week - datetime.timedelta(days=7)
    prev_end_week   = end_week   - datetime.timedelta(days=7)

    # Datas da semana corrente (reverse para ficar decrescente)
    dates_current = [
        start_week + datetime.timedelta(days=i)
        for i in range((end_week - start_week).days + 1)
    ][::-1]   # reverse in-place

    # Datas da semana anterior (reverse também)
    dates_previous = [
        prev_start_week + datetime.timedelta(days=i)
        for i in range((prev_end_week - prev_start_week).days + 1)
    ][::-1]

    # Junta as duas listas: primeiro a semana atual, depois a anterior
    dates_to_try = dates_current + dates_previous

    for date in dates_to_try:
        file_date_str = date.strftime('%Y%m%d')
        full_url = f"{base_url}/{folder_path}/OFERAS_TESLACOM_{file_date_str}.xlsx?rlkey=u5x841zdkd2muc84bz2zegtl2&dl=1"
        try:
            response = requests.head(full_url)
            if response.status_code == 200:
                # Carregar o conteúdo
                content = requests.get(full_url).content
                df = pd.read_excel(BytesIO(content), engine="openpyxl")
                print(f"✅ Arquivo encontrado e carregado: {full_url}")
                return df
        except Exception as e:
            continue

    print("❌ Nenhum arquivo encontrado para a semana operativa atual.")
    return pd.DataFrame()

# Executar localmente
df_resultado = build_and_load_xlsx()
print(df_resultado.head())
