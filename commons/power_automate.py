import requests
import json

class Automate:

    @classmethod
    def refresh_dataset(cls, dataset: str, url_refresh_bi: str):

        headers = {
            'Content-Type': 'application/json'
        }
        body = json.dumps({
            'dataset': dataset
        })

        response = requests.post(url=url_refresh_bi, headers=headers, data=body)

        if response.status_code != 202:
            print(f'Não foi possível atualizar o Dashboard {dataset}! Erro: ' + response.text, flush=True)

        else:
            print(f'Acionamento da atualização do Dashboard {dataset}!', flush=True)

        return response

    @classmethod
    def send_msg_teams_rodada(cls, titulo_estudo, id_estudo, ano, mes, rv, url_msg_teams: str):

        headers = {
            'Content-Type': 'application/json'
        }
        body = json.dumps({
            'titulo_estudo': titulo_estudo,
            'id_estudo': id_estudo,
            'ano': ano,
            'mes': mes,
            'rv': rv
        })

        response = requests.post(url=url_msg_teams, headers=headers, data=body)

        if response.status_code != 202:
            print('Não foi possível enviar a mensagem! Erro: ' + response.text)

        else:
            print('Mensagem enviada ao grupo do Teams!')

        return response

    @classmethod
    def send_msg_teams(cls, titulo, msg, url_msg_teams: str):

        headers = {
            'Content-Type': 'application/json'
        }
        body = json.dumps({
            'titulo': titulo,
            'texto': msg
        })

        response = requests.post(url=url_msg_teams, headers=headers, data=body)

        if response.status_code != 202:
            print('Não foi possível enviar a mensagem! Erro: ' + response.text)

        else:
            print('Mensagem enviada ao grupo do Teams!')

        return response
