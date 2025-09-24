import pandas as pd
from sqlalchemy import create_engine, text
from io import StringIO

# Configurações do banco
DATABASE_URCA = "urca"
SERVER = "urca-ti.database.windows.net"
USER = "dbmasteruser"
PASSWORD = "=-k]d<xyGQQZl08C_PSLPw+ZQVl|*.]4"
PORT = "1433"

CONNECTION_STRING_URCA = f"mssql+pyodbc://{USER}:{PASSWORD}@{SERVER}:{PORT}/{DATABASE_URCA}?driver=ODBC+Driver+17+for+SQL+Server"


# Raw volume and price data as provided
raw_data_volume = """
USINA	jan/24	fev/24	mar/24	abr/24	mai/24	jun/24	jul/24	ago/24	set/24	out/24	nov/24	dez/24	jan/25	fev/25	mar/25	abr/25	mai/25
CUBATÃO	0	54.57	0	0	10.97	63.17	80.77	88.68	19.04	2.53	9.19	-	47.16	57.28	0.07	-
TERMORIO	0	82.41	0	0	16.79	68.27	171.52	93.27	11.46	1.35	5.01	-	75.88	156.22	0.02	-
IBIRITÉ	0	40.56	0	0	0	0	-	41.38	-	-	-	-	-	59.16	-	-
JUIZ DE FORA	0	0	0	0	0	0	-	-	-	-	-	-	-	11.13	1.29	-
NOVA PIRATININGA	0	0	0	0	0	0	-	-	-	-	-	-	23.58	23.10	4.73	-
TERMOMACAÉ	0	0	0	0	0	0	-	-	-	-	-	-	-	14.27	6.90	-
SEROPEDICA	0	0	0	0	0	0	-	-	-	-	-	-	-	-	2.27	-
BAIXADA FLUMINENSE	0	0	0	0	0	0	-	139.89	-	-	-	-	-	-	-	-
PARNAÍBA IV	3.18	6.1	0	0	4.14	24.73	25.82	21.20	-	-	5.55	-	-	-	-	-
MARANHÃO IV	16.23	45.94	0	0	11.47	63.89	219.38	135.82	-	-	24.36	-	47.11	-	-	-
MARANHÃO V	12.31	37.76	0	0	10.99	81.38	195.11	114.47	-	-	23.29	-	47.97	-	-	-
PARNAÍBA V	22	53.28	0	0	12.65	85.43	241.48	174.44	-	-	27.21	-	58.53	-	-	-
Lacerda C	7.39	54.06	0	0	0	13.81	143.22	57.13	-	-	41.91	-	31.10	315.54	47.23	8.30
Lacerda A	3.63	21.65	0	0	2.36	38.31	55.06	31.38	-	-	3.94	-	26.83	146.47	42.14	-
Lacerda B	5.9	39.92	0	0	10	87.08	148.06	72.95	-	-	24.15	-	61.39	133.93	22.23	-
PROSPERIDADE II	0.22	3.4	0	0	0	0	0.38	4.22	-	-	-	-	-	-	-	-
PROSPERIDADE I	0.79	1.33	0	0	0	0	-	0.83	-	-	-	-	-	-	-	-
PROSPERIDADE III	0	0	0	0	0	0	0	1.63	0	0	0	0	0	0	0	0
PAMPA SUL	0	0	0	0	0	0	-	5.56	-	-	-	-	-	-	-	-
"""

raw_data_price = """
USINA	jul/24	ago/24	set/24	out/24	nov/24	dez/24	jan/25	fev/25	mar/25	abr/25
CUBATÃO	381.84	595.56	389.83	-	-	-	178.46	300.00	-	-
TERMORIO	350.00	371.69	340.00	-	-	-	172.40	318.77	-	-
IBIRITÉ	-	695.41	-	-	-	-	-	-	-	-
NOVA PIRATININGA	-	-	-	-	-	-	152.00	-	-	-
TERMOMACAÉ	-	-	-	-	-	-	-	370.00	-	-
SEROPEDICA	380.00	384.97	-	-	430.00	-	-	-	-	-
BAIXADA FLUMINENSE	-	380.00	-	-	-	-	-	-	-	-
PARNAÍBA IV	-	-	-	-	-	-	390.00	-	-	-
MARANHÃO IV	-	-	-	-	-	-	390.00	-	-	-
MARANHÃO V	-	-	-	-	-	-	390.00	-	-	-
PARNAÍBA V	-	-	-	-	-	-	-	320.00	-	-
Lacerda C	-	-	-	-	-	-	-	381.40	-	-
Lacerda A	-	-	-	-	-	-	-	380.00	-	-
Lacerda B	-	-	-	-	-	-	-	-	-	-
PROSPERIDADE II	445.69	390.00	-	-	-	-	-	-	-	-
PROSPERIDADE I	500.00	-	-	-	-	-	-	-	-	-
PAMPA SUL	-	399.00	-	-	-	-	-	-	-	-
"""

import pandas as pd
from sqlalchemy import create_engine, text
from io import StringIO

# Configurações do banco
DATABASE_URCA = "urca"
SERVER = "urca-ti.database.windows.net"
USER = "dbmasteruser"
PASSWORD = "=-k]d<xyGQQZl08C_PSLPw+ZQVl|*.]4"
PORT = "1433"

CONNECTION_STRING_URCA = f"mssql+pyodbc://{USER}:{PASSWORD}@{SERVER}:{PORT}/{DATABASE_URCA}?driver=ODBC+Driver+17+for+SQL+Server"
engine = create_engine(CONNECTION_STRING_URCA)

# Substituições
substituicoes = {
    "CUBATÃO": "UTE CUBATAO", "IBIRITÉ": "UT.IBIRITE", "NOVA PIRATININGA": "NOV.PIRATININGA",
    "TERMOMACAÉ": "UT TERMOMACAE", "BAIXADA FLUMINENSE": "B.FLUMINENSE",
    "PARNAÍBA IV": "UT.PARNAIBA 4", "MARANHÃO IV": "UT.MARANHAO 4", "MARANHÃO V": "UT.MARANHÃO 5",
    "PARNAÍBA V": "UT.PARNAIBA V", "Lacerda A": "U.JLACERDA-A 1", "Lacerda B": "U.JLACERDA-B",
    "Lacerda C": "U.JLACERDA C", "PROSPERIDADE I": "PROSPERIDADE 1", "PROSPERIDADE II": "PROSPERIDADE 2",
    "PAMPA SUL": "UTE PAMPA SUL"
}

# Meses
meses = {"jan": "01", "fev": "02", "mar": "03", "abr": "04", "mai": "05", "jun": "06",
         "jul": "07", "ago": "08", "set": "09", "out": "10", "nov": "11", "dez": "12"}


fornecedores = {
    "UTE CUBATAO": "PETROBRAS",
    "TERMORIO": "PETROBRAS",
    "UT.IBIRITE": "PETROBRAS",
    "JUIZ DE FORA": "PETROBRAS",
    "NOV.PIRATININGA": "PETROBRAS",
    "UT TERMOMACAE": "PETROBRAS",
    "SEROPEDICA": "PETROBRAS",
    "B.FLUMINENSE": "PETROBRAS",
    "UT.PARNAIBA 4": "ENEVA",
    "UT.MARANHAO 4": "ENEVA",
    "UT.MARANHÃO 5": "ENEVA",
    "UT.PARNAIBA V": "ENEVA",
    "U.JLACERDA C": "DIAMANTE",
    "U.JLACERDA-A 1": "DIAMANTE",
    "U.JLACERDA-B": "DIAMANTE",
    "PROSPERIDADE 2": "IMETAME",
    "PROSPERIDADE 1": "IMETAME",
    "PROSPERIDADE III": "IMETAME",
    "UTE PAMPA SUL": "PAMPA"
}

# Tabela de horas por mês
horas_mes = {
    "jan": 31 * 24, "fev": 28 * 24, "mar": 31 * 24, "abr": 30 * 24,
    "mai": 31 * 24, "jun": 30 * 24, "jul": 31 * 24, "ago": 31 * 24,
    "set": 30 * 24, "out": 31 * 24, "nov": 30 * 24, "dez": 31 * 24
}

df_volume = pd.read_csv(StringIO(raw_data_volume), sep="\t")
df_preco = pd.read_csv(StringIO(raw_data_price), sep="\t")

# Substitui nomes
df_volume["USINA"] = df_volume["USINA"].replace(substituicoes)
df_preco["USINA"] = df_preco["USINA"].replace(substituicoes)

# Preenche nulos com "-"
df_preco = df_preco.fillna("-")
df_volume = df_volume.fillna("-")

# Datas nas colunas
colunas_datas = [col for col in df_volume.columns if col != "USINA"]

# Lista para armazenar as linhas que serão inseridas
linhas_para_inserir = []

for idx, row_vol in df_volume.iterrows():
    usina = row_vol["USINA"]
    fornecedor = fornecedores.get(usina, "DESCONHECIDO")
    row_preco = df_preco[df_preco["USINA"] == usina]
    row_preco = row_preco.iloc[0] if not row_preco.empty else None

    for col in colunas_datas:
        preco_raw = row_preco[col] if row_preco is not None and col in row_preco else "-"
        volume_raw = row_vol[col]

        if volume_raw in ["-", "", None] or pd.isna(volume_raw):
            continue

        try:
            volume_val = float(volume_raw)
        except:
            continue

        try:
            preco_val = float(preco_raw) if preco_raw != "-" else None
        except:
            preco_val = None

        try:
            mes_abrev, ano = col.split("/")
            mes_abrev = mes_abrev.lower()
            mes_num = meses[mes_abrev]
            horas = horas_mes[mes_abrev]
            data_str = f"20{ano}-{mes_num}-01"
        except Exception as e:
            print(f"Erro ao processar data '{col}': {e}")
            continue

        volume_total = volume_val * horas
        preco_total = volume_total * preco_val if preco_val is not None else None

        linhas_para_inserir.append({
            "usina": usina,
            "data_referencia": data_str,
            "preco": preco_val,
            "volume": volume_val,
            "fornecedor": fornecedor,
            "volume_total": volume_total,
            "preco_total": preco_total
        })

# Transforma a lista em DataFrame
df_final = pd.DataFrame(linhas_para_inserir)

# Envia tudo de uma vez para o banco
df_final.to_sql("exportacao_precos", engine, schema="urca", if_exists="append", index=False)


