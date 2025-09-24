from decomp_simulador import (
    DadgerParser,
    DecompModelo,
    Otimizador,
    carregar_earm_eafts,
    preparar_dados_decomp,
    extrair_carga_dos_subsistemas,
    extrair_fcfs_de_compila_nw
)
from decomp_simulador import extrair_fcfs_de_compila_nw

import os
# === Configurações ===
PASTA_IN = "in"
SEMANA = "NW202507"

# === 1. Preparar arquivos a partir dos compilados do NEWAVE ===
preparar_dados_decomp(PASTA_IN, semana=SEMANA)

# === 2. Carregar DADGER e extrair dados das usinas ===
caminho_dadger = os.path.join(PASTA_IN, "dadger.rv1")
parser = DadgerParser(caminho_dadger)
dados_usinas = parser.parse()

# === 3. Extrair carga dos subsistemas a partir do bloco 6 ===
cargas = extrair_carga_dos_subsistemas(caminho_dadger)

# === 4. Carregar EARM, EAFTs ===
earm, eafts = carregar_earm_eafts(
    os.path.join(PASTA_IN, "earm.csv"),
    os.path.join(PASTA_IN, "eafts.csv")
)

# === 5. Extrair FCF a partir do CMO médio (NW) ===
fcfs_por_subsistema = extrair_fcfs_de_compila_nw(os.path.join(PASTA_IN, "compila-nw_cmo_medio.csv"), SEMANA)

# === 6. Montar o modelo DECOMP simplificado ===
modelo = DecompModelo(dados_usinas, earm, eafts)
custos_term, limites_hid = modelo.montar_parametros_otimizacao()

# === 7. Resolver otimização por subsistema ===
otimizador = Otimizador(custos_term, limites_hid, cargas, fcfs_por_subsistema)
resultados = otimizador.resolver()

# === 8. Imprimir resultados por subsistema ===
print("\n==== RESULTADO MINI_DECOMP POR SUBSISTEMA ====")
print("Subsistemas encontrados:", list(resultados.keys()))

for subs, res in resultados.items():
    print(f"\nSubsistema {subs}:")
    print("  Status:", res["status"])
    print("  Custo total de operação (R$):", round(res["custo_total"], 2))
    print("  Vertimento (MWm):", round(res["vertimento"], 2))

    print("  Geração Hidráulica (MWm):")
    for cod, val in res["geracao_hidro"].items():
        print(f"    UHE {cod}: {round(val, 2)}")

    print("  Geração Térmica (MWm):")
    for cod, val in res["geracao_termo"].items():
        print(f"    UTE {cod}: {round(val, 2)}")
