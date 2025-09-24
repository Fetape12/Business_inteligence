import commons.funcoes_gerais as fg
import json
import numpy as np
import pandas as pd
import requests
from datetime import datetime
from multiprocessing import AuthenticationError


class B3:
    """Classe que realiza autenticação e métodos para B3
    """
    def __init__(self, client_id, client_secret, cer_path, key_path) -> None:
        """Construtor
        Args:
            client_id (string): ID recebido recebido no certificado
            client_secret (string): Secret recebido no certificado
            cer_path (string): Local do arquivo de certificado .cer
            key_path (string): Local do arquivo de certificado .key
        """
        self.credentials = {
            'client_id': client_id,
            'client_secret': client_secret,
        }
        self.certificate = {
            'crt': cer_path,
            'key': key_path
        }
        self.url_base_cert = 'https://api-energia.b3.com.br'
        self.token = self.__authenticate()

    def __authenticate(self):
        """Autentica
        Args:
            cer_path (string): Local do arquivo de certificado .cer
            key_path (string): Local do arquivo de certificado .key
        Return:
            Token para utilizar em outras chamadas
        """
        url = self.url_base_cert + '/energia/api/oauth/token'

        headers = {
            'Content-Type': 'application/x-www-form-urlencoded',
            'CATEGORY_ID': '80'
        }

        data = {
            'grant_type': 'client_credentials',
            'client_id': self.credentials['client_id'],
            'client_secret': self.credentials['client_secret']
        }

        response = requests.post(url, headers=headers, data=data, cert=(self.certificate['crt'], self.certificate['key']), verify=False)

        if response.status_code != 200:
            raise AuthenticationError(response.text)

        json_response = response.json()
        token = json_response['token_type'] + ' ' + json_response['access_token']
        return token

    def format_boletas(self, df_mensais):
        """ Formata boletas mensais do Zeus
        Args:
            df_mensais (DataFrame): Dataframe das boletas mensais
        Return:
            Json de contratos formatados para envio da request
        """
        df_mensais['Volume MWm'] = df_mensais[['Volume Final', 'Data Inicio']].apply(lambda x: fg.get_mwm(x['Volume Final'], x['Data Inicio']), axis=1)
        df_mensais = df_mensais[['#Boleta', 'Data Operação', 'Data Ult. Alteração', 'Grupo', 'CNPJ', 'C/V',
        'Data Inicio Boleta', 'Data Fim Boleta', 'Submercado', 'Tipo de Energia', 'Preço Tipo', 'Indice Reaj.', 'Data Base Reaj.', 'Data Inicio', 'Volume MWm', 'Preço']].copy()

        df_mensais['siglaParte'] = 'Urca'
        df_mensais['codigoMercadoOrigem'] = 1
        df_mensais['indicadorVarejista'] = False
        df_mensais['codigoPeriodicidadeReajuste'] = 1
        df_mensais['codigoSistemaOrigem'] = 2
        df_mensais['dataHoraEnvio'] = datetime.now()
        df_mensais['usuarioLogin'] ='rnakano@urcaenergia.com'

        json_list = []
        for boleta in df_mensais['#Boleta'].unique():
            df_tmp = df_mensais[df_mensais['#Boleta'] == boleta]
            json_tmp = {}
            json_tmp['data'] = {
                'contrato': {
                    'numeroContrato': int(df_tmp['#Boleta'].values[0]),
                    'dataHoraCriacao': df_tmp['Data Operação'].dt.strftime('%d/%m/%Y 00:00:00').values[0],
                    'dataHoraModificacao': df_tmp['Data Ult. Alteração'].dt.strftime('%d/%m/%Y 00:00:00').values[0],
                    'siglaParte': df_tmp['siglaParte'].values[0],
                    'cnpjContraParte': df_tmp['CNPJ'].apply(lambda x: ''.join([c for c in x if c.isdigit()])).values[0],
                    'codigoPosicaoContratual': int(df_tmp['C/V'].replace({'Compra': 1, 'Venda': 2}).values[0]),
                    'dataInicioSuprimento': df_tmp['Data Inicio Boleta'].dt.strftime('%d/%m/%Y').values[0],
                    'dataFimSuprimento': df_tmp['Data Fim Boleta'].dt.strftime('%d/%m/%Y').values[0],
                    'codigoSubMercado': int(df_tmp['Submercado'].replace({'SE': 1, 'S': 2, 'N': 3, 'NE': 4}).values[0]),
                    'codigoMercadoOrigem': int(df_tmp['codigoMercadoOrigem'].values[0]),
                    'percentualFlexibilidade': None,
                    'indicadorVarejista': bool(df_tmp['indicadorVarejista'].values[0]),
                    'codigoTipoEnergia': int(df_tmp['Tipo de Energia'].replace({
                        'CONVENCIONAL': 1,
                        'INCENTIVADA 50%': 2,
                        'INCENTIVADA 80%': 3,
                        'INCENTIVADA 100%': 4,
                        'CONVENCIONAL ESPECIAL': 5
                        }).values[0]),
                    'codigoTipoPreco': int(df_tmp['Preço Tipo'].apply(lambda x: 1 if x == 'Fixo' else 2).values[0]),
                    'indicadorReajustePreco': bool(df_tmp['Indice Reaj.'].notnull().values[0]),
                    'dataBasePreco': df_tmp[['Indice Reaj.', 'Data Base Reaj.']].apply(
                        lambda x: x['Data Base Reaj.'].strftime('%m/%Y') if pd.notnull(x['Indice Reaj.']) else None, axis=1
                        ).values[0],
                    'codigoIndiceReajuste': df_tmp['Indice Reaj.'].replace({'IPCA': '1', 'IGPM': '2', np.NaN: None}).values[0],
                    'mesReajuste': None,
                    'codigoPeriodicidadeReajuste': df_tmp['Indice Reaj.'].apply(lambda x: '1' if pd.notnull(x) else None).values[0]
                }
            }
            json_tmp['data']['contrato']['montantes'] = []
            for mes in pd.date_range(start=df_tmp['Data Inicio Boleta'].values[0], end=df_tmp['Data Fim Boleta'].values[0],freq='MS'):
                dict_tmp = {
                    'mesContabilizacao': mes.strftime('%m/%y'),
                    'montanteMWMedio': float(abs(round(df_tmp['Volume MWm'].values[0], 6))),
                    'precoFixo': float(round(df_tmp['Preço'].values[0], 2))
                }
                json_tmp['data']['contrato']['montantes'].append(dict_tmp)
            json_tmp['data']['integracao'] = {
                'codigoSistemaOrigem': 1,
                'codigoSistemaIntegracao': 1,
                'dataHoraEnvio': datetime.now().strftime('%d/%m/%Y %H:%M:%S'),
                'usuarioLogin': 's-60010-2'
            }
            json_list.append(json_tmp)
        return json_list

    def envia_contrato(self, contrato_json):
        """Envia contratos na plataforma
        """
        url = self.url_base_cert + '/api/energia/v2/contrato'

        headers = {
            'Content-Type': 'application/json',
            'Authorization': self.token
        }

        data = json.dumps(contrato_json)

        response = requests.post(url, headers=headers, data=data, cert=(self.certificate['crt'], self.certificate['key']), verify=False)

        if response.status_code != 200:
            erro_str = json.loads(response.content)['errors'][0]['message']
            raise Exception(erro_str)

        return response
