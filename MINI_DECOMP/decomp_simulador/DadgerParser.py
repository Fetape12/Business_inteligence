# MINI_DECOMP/dadger_parser.py
import re
import pandas as pd

class DadgerParser:
    def __init__(self, caminho):
        self.caminho = caminho
        self.usinas_hid = []
        self.usinas_term = []
        self.geracao_gs = []

    def parse(self):
        with open(self.caminho, 'r', encoding='latin1') as f:
            for linha in f:
                codigo = linha[:2].strip()

                if codigo == 'UH':  # Usina Hidrelétrica
                    partes = linha.split()
                    try:
                        cod = int(partes[1])
                        nome = partes[2]
                        if partes[3].isdigit():
                            ree = int(partes[3])
                        else:
                            continue  # ignora se não for numérico
                        self.usinas_hid.append({
                            'codigo': cod,
                            'nome': nome,
                            'ree': ree,
                            'subsistema': ree  # assumimos REE ≈ subsistema para simplificação
                        })
                    except (ValueError, IndexError):
                        continue  # pula linhas mal formatadas

                elif codigo == 'CT':  # Usina Térmica
                    partes = linha.split()
                    if len(partes) >= 3:
                        self.usinas_term.append({
                            'codigo': int(partes[1]),
                            'nome': partes[2],
                        })

                elif codigo == 'GS':  # Geração fora do despacho centralizado
                    partes = linha.split()
                    if len(partes) >= 4:
                        self.geracao_gs.append({
                            'subsistema': int(partes[1]),
                            'geracao': float(partes[2]),
                            'data': partes[3]  # exemplo: semana ou estágio
                        })

        return {
            'hidreletricas': self.usinas_hid,
            'termicas': self.usinas_term,
            'geracao_gs': self.geracao_gs
        }

    def parse_prevs(self, caminho_prevs):
        """
        Interpreta o arquivo prevs.rv1 com os dados de vazões por posto.
        """
        vazoes = {}
        with open(caminho_prevs, 'r', encoding='latin1') as f:
            for linha in f:
                if linha.startswith("&"):
                    continue
                partes = linha.split()
                if len(partes) >= 4:
                    posto = int(partes[0])
                    estagio = int(partes[1])
                    vazao = float(partes[2])
                    vazoes[(posto, estagio)] = vazao
        return vazoes


def extrair_carga_dos_subsistemas(caminho_dadger):
    """
    Extrai a demanda de carga dos subsistemas a partir dos registros 'DP' do DADGER.
    A carga é somada por subsistema (campo 2 = subsistema).
    """
    cargas = {}
    with open(caminho_dadger, 'r', encoding='latin1') as f:
        for linha in f:
            if linha.strip().startswith("&") or not linha.strip():
                continue
            if linha[:2] == "DP":
                partes = linha.split()
                try:
                    subs = int(partes[1])
                    # campos: Pat1 carga = partes[4], Pat2 = partes[6], Pat3 = partes[8]
                    carga_total = 0.0
                    if len(partes) >= 9:
                        for i in [4, 6, 8]:  # posições com carga média
                            try:
                                carga_total += float(partes[i])
                            except ValueError:
                                continue
                        cargas[subs] = cargas.get(subs, 0.0) + carga_total
                except (IndexError, ValueError):
                    continue
    return cargas



def extrair_fcfs_de_compila_nw(caminho_csv, semana):
    """
    Lê o arquivo compila-nw_cmo_medio.csv e retorna um dicionário com a FCF estimada por subsistema.
    """
    df = pd.read_csv(caminho_csv, sep=';', encoding='latin1')
    linha = df[df['Deck'] == semana].iloc[0]
    fcfs = {
        1: linha['SUDESTE'],
        2: linha['SUL'],
        3: linha['NORDESTE'],
        4: linha['NORTE']
    }
    return fcfs
