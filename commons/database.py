import pandas as pd
from sqlalchemy import create_engine, text

def init(user: str, password: str, server: str, port: str):
    global DB_USER,DB_PASSWORD,DB_SERVER,DB_PORT
    DB_USER = user
    DB_PASSWORD = password
    DB_SERVER = server
    DB_PORT = port

def connection_string(schema):
    return 'mssql+pyodbc://{0}:{1}@{2}:{3}/{4}?driver=ODBC+Driver+17+for+SQL+Server'.format(
        DB_USER,DB_PASSWORD,DB_SERVER,DB_PORT,schema)

def connect_database(schema):
    return create_engine(connection_string(schema))

def insert_dataframe(df, table, schema, conn=None):
    if conn == None:
        connection = connect_database(schema)
        with connection.begin() as connect:
            df.to_sql(table, connect, schema, if_exists='append', index=False)
    else:
        df.to_sql(table, conn, schema, if_exists='append', index=False)

def truncate_table(table, schema, conn=None):
    sql_command = f'DELETE FROM {schema}.{table};'
    if conn == None:
        connection = connect_database(schema)
        with connection.begin() as connect:
            connect.execute(text(sql_command))
    else:
        conn.execute(text(sql_command))

def run_query(query, schema=None, conn=None):
    '''
    Para sua utilização, o schema ou uma conexão existente deve ser fornecida
    '''
    if (schema is None) and (conn is None):
        raise Exception('Função precisa receber o schema ou uma conexão já existente')

    if conn == None:
        connection = connect_database(schema)
        with connection.begin() as connect:
            return connect.execute(query)
    else:
        return conn.execute(query)

def read_table(query, schema, conn=None):
    if conn == None:
        connection = connect_database(schema)
        with connection.begin() as connect:
            return pd.read_sql(text(query), connect)
    else:
        return pd.read_sql(text(query), conn)

def truncate_and_insert_table(df, table, schema, conn=None):
    truncate_table(table, schema, conn)
    insert_dataframe(df, table, schema, conn)
