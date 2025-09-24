# MINI_DECOMP/utils.py

import pandas as pd
import os

def carregar_fcfs(caminho_csv):
    df = pd.read_csv(caminho_csv)
    return df

def carregar_earm_eafts(caminho_earm, caminho_eafts):
    earm = pd.read_csv(caminho_earm)
    eafts = pd.read_csv(caminho_eafts)
    return earm, eafts

def preparar_dados_decomp(pasta_in, semana='NW202507'):
    """
    Prepara arquivos de entrada padronizados a partir dos arquivos NEWAVE:
    - compila-nw_ea_mw.csv  → earm.csv
    - compila-nw_ena.csv    → eafts.csv
    """

    # === EARM ===
    df_ea = pd.read_csv(os.path.join(pasta_in, 'compila-nw_ea_mw.csv'), sep=';', encoding='latin1')
    linha = df_ea[df_ea['Deck'] == semana].iloc[0]
    earm = pd.DataFrame({
        'subsistema': ['SE', 'S', 'NE', 'N'],
        'valor': [linha['SUDESTE'], linha['SUL'], linha['NORDESTE'], linha['NORTE']]
    })
    earm.to_csv(os.path.join(pasta_in, 'earm.csv'), index=False)

    # === EAFTS ===
    df_ena = pd.read_csv(os.path.join(pasta_in, 'compila-nw_ena.csv'), sep=';', encoding='latin1')
    linha_ena = df_ena[df_ena['Deck'] == semana].iloc[0]
    eafts = pd.DataFrame({
        'subsistema': ['SE', 'S', 'NE', 'N'],
        'eaft1': [linha_ena['SUDESTE'], linha_ena['SUL'], linha_ena['NORDESTE'], linha_ena['NORTE']],
        'eaft2': [linha_ena['SUDESTE'], linha_ena['SUL'], linha_ena['NORDESTE'], linha_ena['NORTE']]  # duplicado para manter estrutura esperada
    })
    eafts.to_csv(os.path.join(pasta_in, 'eafts.csv'), index=False)

    print("Arquivos 'earm.csv' e 'eafts.csv' preparados com sucesso.")
