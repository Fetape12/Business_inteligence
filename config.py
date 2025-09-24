import os
import json

settings = json.load(open('local.settings.json'))

TIPOS_ENERGIA = ['CON', 'I5', 'I1', 'I0']

IN_PATH_BBCE = os.path.join('in', 'bbce_todos_negocios.xlsx')
OUT_PATH = os.path.join('out', 'Mercado.xlsx')

DATABASE_PORTFOLIO = settings['DATABASE_PORTFOLIO']
DATABASE_URCA = settings['DATABASE_URCA']
SERVER = settings['SERVER']
USER = settings['USER']
PASSWORD = settings['PASSWORD']
PORT = settings['PORT']

URL_BASE_ZEUS = settings['URL_BASE_ZEUS']
LOGIN_ZEUS = settings['LOGIN_ZEUS']
PASS_ZEUS = settings['PASS_ZEUS']

TOKEN_BBCE = settings['TOKEN_BBCE']
USER_BBCE = settings['USER_BBCE']
PASS_BBCE = settings['PASS_BBCE']

CHAT_ID_URCA = settings['CHAT_ID_URCA']
CHAT_ID_URCA_TESTE = settings['CHAT_ID_URCA_TESTE']

URL_REFRESH_BI = settings['URL_REFRESH_BI']

CONNECTION_STRING_PORTFOLIO = 'mssql+pyodbc://{0}:{1}@{2}:{3}/{4}?driver=ODBC+Driver+17+for+SQL+Server'.format(USER,PASSWORD,SERVER,PORT,DATABASE_PORTFOLIO)
CONNECTION_STRING_URCA = 'mssql+pyodbc://{0}:{1}@{2}:{3}/{4}?driver=ODBC+Driver+17+for+SQL+Server'.format(USER,PASSWORD,SERVER,PORT,DATABASE_URCA)
