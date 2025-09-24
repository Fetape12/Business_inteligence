# xlsx_to_sql_nome_posto.py
import config
import pandas as pd
from sqlalchemy import create_engine, text
from sqlalchemy.types import Integer, NVARCHAR


XLSX = r"C:\Users\FelipeTartaroPereira\Documents\LIPE\VOLUMES_UHE\cod_postos_nomes.xlsx"

# --- Ler como string para tratar vazios e depois converter ---
df = pd.read_excel(
    XLSX,
    sheet_name=0,
    dtype=str,              # lê tudo como string para tratar
    keep_default_na=False   # "" não vira NaN automaticamente
)

# Garante colunas esperadas
required = ['cod_posto', 'cod_decomp', 'nome_decomp', 'nome', 'nome_Dessem']
missing = [c for c in required if c not in df.columns]
if missing:
    raise ValueError(f"Faltam colunas na planilha: {missing}")

# Trim em todas as strings
for c in required:
    df[c] = df[c].astype(str).str.strip()

# Preenche nome_Dessem vazio/nulo com nome_decomp
mask_vazio = (df['nome_Dessem'] == '') | df['nome_Dessem'].isna()
df.loc[mask_vazio, 'nome_Dessem'] = df.loc[mask_vazio, 'nome_decomp']

# Converte numéricos (após tratar vazios)
for c in ['cod_posto', 'cod_decomp']:
    df[c] = pd.to_numeric(df[c], errors='raise').astype(int)

# Remove duplicatas pela PK
df = df.drop_duplicates(subset=['cod_posto'])

engine = create_engine(config.CONNECTION_STRING_URCA, fast_executemany=True)

ddl = """
IF OBJECT_ID(N'urca.nome_posto', N'U') IS NOT NULL DROP TABLE urca.nome_posto;
CREATE TABLE urca.nome_posto (
  cod_posto   INT           NOT NULL PRIMARY KEY,
  cod_decomp  INT           NOT NULL,
  nome_decomp NVARCHAR(120) NOT NULL,
  nome        NVARCHAR(120) NOT NULL,
  nome_Dessem NVARCHAR(120) NOT NULL
);
"""

with engine.begin() as conn:
    conn.execute(text(ddl))
    df.to_sql(
        "nome_posto",
        con=conn,
        schema="urca",
        if_exists="append",
        index=False,
        dtype={
            'cod_posto': Integer(),
            'cod_decomp': Integer(),
            'nome_decomp': NVARCHAR(120),
            'nome': NVARCHAR(120),
            'nome_Dessem': NVARCHAR(120),
        }
    )
