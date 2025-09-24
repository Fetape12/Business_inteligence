import pandas as pd
import os
from sqlalchemy import create_engine, text
import config
from datetime import datetime, timedelta

import pandas as pd
import datetime
import requests
from io import BytesIO
from decimal import Decimal, ROUND_HALF_UP
from sqlalchemy.exc import IntegrityError

# === 1. Obter ano e mês atual ===
hoje = datetime.datetime.now()
ano = hoje.year
mes = f"{hoje.month:02d}"

# === 2. Construir a URL ===
url = f"https://ons-aws-prod-opendata.s3.amazonaws.com/dataset/geracao_termica_despacho_2_ho/GERACAO_TERMICA_DESPACHO-2_{ano}_{mes}.xlsx"
print(url)
# === 3. Fazer o download do arquivo Excel diretamente da URL ===
response = requests.get(url)
response.raise_for_status()  # Lança erro se o download falhar

# Função para processar cada arquivo mensal
def processar_arquivo(data):
    nome_arquivo = f"GERACAO_TERMICA_DESPACHO-2_{data.year}_{data.month:02}.xlsx"
    # === 4. Ler o conteúdo diretamente em um DataFrame ===
    df = pd.read_excel(BytesIO(response.content), engine="openpyxl")

    if df.empty:
        print(f"Arquivo não encontrado: {nome_arquivo}")
        return pd.DataFrame()

    try:
        df = df[['din_instante', 'nom_usina', 'val_verifgeracao']].copy()
        df.rename(columns={
            'din_instante': 'din_instante',
            'nom_usina': 'usina',
            'val_verifgeracao': 'geracao'
        }, inplace=True)

        # Filtrar apenas usina Cuiabá
        df = df[df['usina'] == 'Cuiabá']
        if df.empty:
            return pd.DataFrame()

        # Converter data e hora
        df['din_instante'] = pd.to_datetime(df['din_instante'], format='%d-%m-%y %H:%M:%S', errors='coerce')
        df.dropna(subset=['din_instante'], inplace=True)

        df['data'] = df['din_instante'].dt.date
        df['hora'] = df['din_instante'].dt.hour

        return df[['data', 'hora', 'usina', 'geracao']]

    except Exception as e:
        print(f"Erro ao processar {nome_arquivo}: {e}")
        return pd.DataFrame()

from sqlalchemy import create_engine, text
import config
import pandas as pd
from datetime import datetime

# Conectando e inserindo no banco com verificação de duplicatas
with create_engine(config.CONNECTION_STRING_URCA).begin() as conn:
    total_inseridos = 0

    data = hoje
    print(f"\n>>> Processando mês: {data.strftime('%Y-%m')}")

    df_mes = processar_arquivo(data)

    if df_mes.empty:
        print(f"⚠️ Nenhum dado da usina Cuiabá encontrado para {data.strftime('%Y-%m')}.")

    print(f"✔️ {len(df_mes)} registros carregados para inserção...")

    inseridos_mes = 0

    for i, row in df_mes.iterrows():
        # === Normaliza 'geracao' para 2 casas (compatível com DECIMAL(18,2) no SQL Server) ===
        ger_dec2 = float(Decimal(str(row["geracao"])).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))

        # Verificação de existência no banco (comparando com CAST para 2 casas)
        check_sql = text("""
            SELECT 1
            FROM urca.geracao_term_horaria
            WHERE data = :data
              AND hora = :hora
              AND usina = :usina
              AND CAST(geracao AS DECIMAL(18,2)) = CAST(:geracao AS DECIMAL(18,2))
        """)
        result = conn.execute(check_sql, {
            "data": row["data"],
            "hora": int(row["hora"]),
            "usina": row["usina"],
            "geracao": ger_dec2
        }).first()

        if result:
            continue  # dado já existe, pula

        # Inserção
        insert_sql = text("""
            INSERT INTO urca.geracao_term_horaria (data, hora, usina, geracao)
            VALUES (:data, :hora, :usina, :geracao)
        """)
        try:
            conn.execute(insert_sql, {
                "data": row["data"],
                "hora": int(row["hora"]),
                "usina": row["usina"],
                "geracao": ger_dec2
            })
            inseridos_mes += 1

            if inseridos_mes % 500 == 0:
                print(f"   ... {inseridos_mes} registros inseridos até agora")

        except IntegrityError:
            # Outro processo ou arredondamento convergente pode ter criado o duplicado entre o check e o insert
            # Apenas ignora e segue
            pass

    print(f"✅ Inserção concluída para {data.strftime('%Y-%m')}: {inseridos_mes} novos registros adicionados.")
    total_inseridos += inseridos_mes

    # === Remover duplicatas no banco ao final (mantém 1 por combinação) ===
    dedup_sql = text("""
        WITH d AS (
            SELECT *,
                   ROW_NUMBER() OVER (
                       PARTITION BY [data],[hora],[usina],[geracao]
                       ORDER BY (SELECT NULL)
                   ) AS rn
            FROM urca.geracao_term_horaria
        )
        DELETE FROM d WHERE rn > 1;
    """)
    res = conn.execute(dedup_sql)
    print(f"🧽 Duplicatas removidas no banco: {res.rowcount or 0}")

    print(f"\n🎯 Total de registros adicionados ao banco: {total_inseridos}")
