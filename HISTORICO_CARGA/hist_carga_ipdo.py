import pandas as pd
from sqlalchemy import create_engine, text, types as satypes
from datetime import datetime
from dateutil.relativedelta import relativedelta

# ---------- CONEXÃO ----------
USER_DATABASE = "dbmasteruser"
PASS_DATABASE = "=-k]d<xyGQQZl08C_PSLPw+ZQVl|*.]4"
HOST_DATABASE = "urca-ti.database.windows.net"
PORT = "1433"
DATABASE_NAME = "urca"

CONNECTION_STRING_URCA = (
    f"mssql+pyodbc://{USER_DATABASE}:{PASS_DATABASE}"
    f"@{HOST_DATABASE}:{PORT}/{DATABASE_NAME}?driver=ODBC+Driver+17+for+SQL+Server"
)

TARGET_SCHEMA = "urca"
TARGET_TABLE = "historico_carga"

# id_subsistema: 1,2,3,4  <->  nom_subsistema: SE,S,NE,N
ID_TO_NOM = {1: "SE", 2: "S", 3: "NE", 4: "N"}

def month_end(ts: pd.Timestamp) -> pd.Timestamp:
    """Retorna o último dia do mês (às 00:00:00) de um timestamp."""
    return (ts.to_period("M").to_timestamp("M")).normalize()

def next_month(ts: pd.Timestamp) -> pd.Timestamp:
    """Primeiro dia do mês seguinte (às 00:00:00)."""
    d = (ts + pd.offsets.MonthBegin(1)).normalize()
    return d

def main():
    engine = create_engine(CONNECTION_STRING_URCA, fast_executemany=True)

    # 1) Descobrir última data (din_instante) já gravada na tabela historico_carga
    with engine.begin() as conn:
        last_row = conn.execute(
            text(f"SELECT MAX(din_instante) AS max_dt FROM [{TARGET_SCHEMA}].[{TARGET_TABLE}]")
        ).fetchone()
        max_hist = last_row[0] if last_row else None

    # 2) Determinar intervalo de atualização a partir do mês seguinte à última data
    today = pd.Timestamp.today().normalize()
    # Vamos sempre incluir até o mês corrente (parcial)
    end_date = today  # limite superior para buscar dados diários do IPDO

    if max_hist is None:
        # Se a tabela estiver vazia, começamos do primeiro registro do IPDO
        with engine.begin() as conn:
            min_ipdo_row = conn.execute(
                text("SELECT MIN([data]) FROM [urca].[ipdo]")
            ).fetchone()
        if not min_ipdo_row or not min_ipdo_row[0]:
            print("Não há dados no [urca].[ipdo]. Nada a fazer.")
            return
        start_date = pd.Timestamp(min_ipdo_row[0]).normalize()
    else:
        # Próximo mês após o último din_instante gravado
        start_date = next_month(pd.Timestamp(max_hist))

    # Se já estamos além do mês corrente, nada a fazer
    if start_date > end_date:
        print("Base já está atualizada até o mês corrente. Nada a fazer.")
        return

    # 3) Buscar dados diários do IPDO no intervalo
    # Para garantir que cobrimos o mês corrente corretamente, buscamos até 'hoje'
    with engine.begin() as conn:
        df_ipdo = pd.read_sql_query(
            text("""
                SELECT 
                    CAST([regiao] AS INT) AS id_subsistema,
                    CAST([data]   AS DATETIME) AS data,
                    CAST([carga_realizada] AS FLOAT) AS carga_realizada
                FROM [urca].[ipdo]
                WHERE [data] >= :start_date AND [data] <= :end_date
                  AND [regiao] IN (1,2,3,4)
            """),
            conn,
            params={"start_date": start_date, "end_date": end_date},
        )

    if df_ipdo.empty:
        print("Nenhum dado diário encontrado no [urca].[ipdo] para o intervalo. Nada a fazer.")
        return

    # 4) Agregar média mensal por id_subsistema
    df_ipdo["data"] = pd.to_datetime(df_ipdo["data"])
    df_ipdo["month_end"] = df_ipdo["data"].apply(month_end)

    df_month = (
        df_ipdo.groupby(["id_subsistema", "month_end"], as_index=False)
               .agg(val_cargaenergiamwmed=("carga_realizada", "mean"))
    )

    # 5) Montar DataFrame no formato da historico_carga
    df_month["nom_subsistema"] = df_month["id_subsistema"].map(ID_TO_NOM)
    df_month = df_month.rename(columns={"month_end": "din_instante"})
    # Opcional: arredondar para 3 casas decimais
    df_month["val_cargaenergiamwmed"] = df_month["val_cargaenergiamwmed"].round(3)

    # Garantir ordenação e tipos
    df_month = df_month[["id_subsistema", "nom_subsistema", "din_instante", "val_cargaenergiamwmed"]]
    df_month = df_month.sort_values(["din_instante", "id_subsistema"]).reset_index(drop=True)

    # 6) Apagar do historico_carga o intervalo (min_month .. max_month) para id_subsistema 1..4
    min_month = df_month["din_instante"].min()
    max_month = df_month["din_instante"].max()

    with engine.begin() as conn:
        conn.execute(
            text(f"""
                DELETE FROM [{TARGET_SCHEMA}].[{TARGET_TABLE}]
                WHERE [din_instante] BETWEEN :min_month AND :max_month
                  AND [id_subsistema] IN (1,2,3,4);
            """),
            {"min_month": min_month, "max_month": max_month},
        )

    # 7) Inserir as novas médias mensais
    dtypes_sql = {
        "id_subsistema": satypes.Integer(),
        "nom_subsistema": satypes.NVARCHAR(length=100),
        "din_instante": satypes.DateTime(),
        "val_cargaenergiamwmed": satypes.DECIMAL(18, 3),
    }

    with engine.begin() as conn:
        df_month.to_sql(
            TARGET_TABLE,
            con=conn,
            schema=TARGET_SCHEMA,
            if_exists="append",
            index=False,
            dtype=dtypes_sql,
            chunksize=10_000,
        )

    # 8) Log de resultado
    meses = df_month["din_instante"].dt.strftime("%Y-%m").unique().tolist()
    print(f"✅ Atualizado [{TARGET_SCHEMA}].[{TARGET_TABLE}] para meses: {', '.join(meses)}")
    print(f"Linhas inseridas: {len(df_month)}")

if __name__ == "__main__":
    main()
