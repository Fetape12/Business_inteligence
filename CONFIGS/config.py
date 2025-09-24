import logging
try:
    from CONFIGS.local_settings import *
except Exception as e:
    logging.error(f"Erro ao encontrar a variável: {str(e)}")

print()
# WEBSTORAGE = os.environ['AzureWebJobsStorage']
# SHARE_NAME = "urca-functions9076"
# SCHEMA_URCA = os.environ['SCHEMA_URCA_DATABASE']
# SCHEMA_PORTFOLIO = os.environ['SCHEMA_PORTFOLIO_DATABASE']
# SCHEMA_COMERCIAL = os.environ['SCHEMA_COMERCIAL_DATABASE']
# SERVER = os.environ['HOST_DATABASE']
# SERVER_COMERCIAL = os.environ['HOST_COMERCIAL_DATABASE']
# SHARE_POINT = os.environ['SHARE_POINT']
# EMAIL_UCOMTI = os.environ['EMAIL_UCOMTI']
# PASSWORD_EMAIL_UCOMTI = os.environ['PASSWORD_EMAIL_UCOMTI']
# USER = os.environ['USER_DATABASE']
# PORT = os.environ['PORT']
# PASSWORD = os.environ['PASS_DATABASE']
# PROSPEC_LOGIN = os.environ['PROSPEC_LOGIN']
# PROSPEC_PASSWORD = os.environ['PROSPEC_PASSWORD']
# PLUVIA_LOGIN = os.environ['PLUVIA_LOGIN']
# PLUVIA_PASSWORD = os.environ['PLUVIA_PASSWORD']
# TOKEN_API_PLD = os.environ['TOKEN_API_PLD']
# TOKEN_API_TOK = os.environ['TOKEN_API_TOK']
# URL_BASE_ZEUS = os.environ['URL_BASE_ZEUS']
# LOGIN_ZEUS = os.environ['LOGIN_ZEUS']
# PASS_ZEUS = os.environ['PASS_ZEUS']
# B3_CLIENT_ID = os.environ['B3_CLIENT_ID']
# B3_CLIENT_SECRET = os.environ['B3_CLIENT_SECRET']
# BBCE_USER = os.environ['BBCE_USER']
# BBCE_PASS = os.environ['BBCE_PASS']
# BBCE_TOKEN = os.environ['BBCE_TOKEN']
# URL_REFRESH_BI = os.environ['URL_REFRESH_BI']
# URL_REFRESH_BI_COMERCIAL = os.environ['URL_REFRESH_BI_COMERCIAL']
# URL_MSG_TEAMS = os.environ['URL_MSG_TEAMS']
# NEWSLETTER_EMAIL = os.environ['NEWSLETTER_EMAIL']
# NEWSLETTER_DESTINATARIO_VALOR = os.environ['NEWSLETTER_DESTINATARIO_VALOR']
# NEWSLETTER_DESTINATARIO_MIDDLE = os.environ['NEWSLETTER_DESTINATARIO_MIDDLE']
# NEWSLETTER_PASSWORD = os.environ['NEWSLETTER_PASSWORD']
# PLD_MIN = float(os.environ['PLD_MIN'])
# PLD_MAX = float(os.environ['PLD_MAX'])
# PLD_MAX_HOR = float(os.environ['PLD_MAX_HOR'])
# AMPERE_USERNAME = os.environ['AMPERE_USERNAME']
# AMPERE_PASSWORD = os.environ['AMPERE_PASSWORD']
# AMPERE_USER_TOKEN = os.environ['AMPERE_USER_TOKEN']
# CERTIFICATE_KEY = os.environ['CERTIFICATE_KEY']
# CCEE_USERNAME = os.environ['CCEE_USERNAME']
# CCEE_PASSWORD = os.environ['CCEE_PASSWORD']

# CONNECTION_STRING_URCA = 'mssql+pyodbc://{0}:{1}@{2}:{3}/{4}?driver=ODBC+Driver+17+for+SQL+Server'.format(USER,PASSWORD,SERVER,PORT,SCHEMA_URCA)
# CONNECTION_STRING_PORTFOLIO = 'mssql+pyodbc://{0}:{1}@{2}:{3}/{4}?driver=ODBC+Driver+17+for+SQL+Server'.format(USER,PASSWORD,SERVER,PORT,SCHEMA_PORTFOLIO)
# CONNECTION_STRING_COMERCIAL = 'mssql+pyodbc://{0}:{1}@{2}:{3}/{4}?driver=ODBC+Driver+17+for+SQL+Server'.format(USER,PASSWORD,SERVER_COMERCIAL,PORT,SCHEMA_COMERCIAL)

# BOT_TELEGRAM_TOKEN = os.environ['BOT_TELEGRAM_TOKEN']
# CHAT_ID_URCA = os.environ['CHAT_ID_URCA']
# CHAT_ID_URCA_TESTE = os.environ['CHAT_ID_URCA_TESTE']
