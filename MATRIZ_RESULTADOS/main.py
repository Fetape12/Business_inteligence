import pandas as pd
import numpy as np
import matplotlib.pyplot as plt


# ================================================================
# Função para agrupar valores muito próximos (±0.05)
# ================================================================
def agrupar_niveis(valores, tolerancia=0.05):
    valores_sorted = np.sort(valores)
    grupos = []
    grupo_atual = [valores_sorted[0]]

    for v in valores_sorted[1:]:
        if abs(v - grupo_atual[-1]) <= tolerancia:
            grupo_atual.append(v)
        else:
            grupos.append(grupo_atual)
            grupo_atual = [v]

    grupos.append(grupo_atual)

    # Representante = média de cada grupo
    niveis = np.array([np.mean(g) for g in grupos])
    return niveis


# ================================================================
# Carregar ENA e CMO Médio
# ================================================================
def carregar_dados():
    ena = pd.read_csv(r"C:\Users\FelipeTartaroPereira\Documents\LIPE\MATRIZ_RESULTADOS\compila_ena_mensal_percentual.csv", sep=";", engine="python")
    cmo = pd.read_csv(r"C:\Users\FelipeTartaroPereira\Documents\LIPE\MATRIZ_RESULTADOS\compila_cmo_medio.csv", sep=";", engine="python")

    ena = ena.loc[:, ~ena.columns.str.contains("Unnamed")]
    cmo = cmo.loc[:, ~cmo.columns.str.contains("Unnamed")]

    return ena, cmo


# ================================================================
# Construção da matriz por Deck
# ================================================================
def gerar_matriz_para_deck(ena_deck, cmo_deck, deck):

    print("\n====================================")
    print(f"PROCESSANDO DECK: {deck}")
    print("====================================")

    # Somente sensibilidades numéricas (descartar Original)
    ena_sens = ena_deck[ena_deck["Sensibilidade"].astype(str).str.isdigit()].copy()

    if ena_sens.empty:
        print("⚠ Nenhuma sensibilidade numérica encontrada → ignorado.")
        return None, None, None

    print(f"Sensibilidades numéricas: {ena_sens['Sensibilidade'].unique()}")

    # Merge ENA + CMO (PLD) pela sensibilidade
    merged = ena_sens.merge(
        cmo_deck[["Sensibilidade", "SUDESTE"]],
        on="Sensibilidade",
        how="left"
    )

    # Valores reais de ENA
    se_raw = merged["SUDESTE_x"].unique()  # SE vindo do ENA
    sul_raw = merged["SUL"].unique()

    print(f"Valores únicos SE (originais): {np.sort(se_raw)}")
    print(f"Valores únicos SUL (originais): {np.sort(sul_raw)}")

    # Agrupar níveis com tolerância ±0.05
    se_vals = np.sort(agrupar_niveis(se_raw, tolerancia=0.05))
    sul_vals = np.sort(agrupar_niveis(sul_raw, tolerancia=0.05))

    print(f"Valores SE agrupados: {se_vals}")
    print(f"Valores SUL agrupados: {sul_vals}")
    print(f"Níveis detectados: SE={len(se_vals)} | SUL={len(sul_vals)}")

    # Validar se tem exatamente 5 níveis
    if len(se_vals) != 5 or len(sul_vals) != 5:
        print("⚠ Este deck não forma matriz 5×5 → ignorado.")
        return None, None, None

    # Criar matriz 5×5
    matriz = np.full((5, 5), np.nan)

    print("\n--- Preenchendo matriz ---")

    for _, row in merged.iterrows():

        ena_se = row["SUDESTE_x"]
        ena_sul = row["SUL"]
        cmo_sudeste = row["SUDESTE_y"]  # valor correto do PLD/CMO Medio
        sens = row["Sensibilidade"]

        # Encontrar nível agrupado mais próximo
        i = np.argmin(abs(se_vals - ena_se))
        j = np.argmin(abs(sul_vals - ena_sul))

        print(
            f"Sens {sens}: ENA SE={ena_se}, ENA SUL={ena_sul} → "
            f"linha {i}, coluna {j} | CMO Sudeste={cmo_sudeste}"
        )

        matriz[i, j] = cmo_sudeste

    print("\nMatriz final:")
    print(matriz)

    return matriz, se_vals, sul_vals


# ================================================================
# Plotagem da matriz
# ================================================================
def plotar_matriz(matriz, se_vals, sul_vals, deck):

    fig, ax = plt.subplots(figsize=(7, 6))

    masked = np.ma.masked_invalid(matriz)
    im = ax.imshow(masked, cmap="coolwarm", origin="upper")

    # Eixos com valores reais de ENA
    ax.set_xticks(range(5))
    ax.set_yticks(range(5))

    ax.set_xticklabels([f"{x:.2f}" for x in sul_vals], fontsize=9)
    ax.set_yticklabels([f"{x:.2f}" for x in se_vals], fontsize=9)

    ax.set_xlabel("ENA SUL (%MLT)",fontweight='bold')
    ax.set_ylabel("ENA SE (%MLT)",fontweight='bold')
    ax.set_title(f"{deck} (PLD R$/MWh)")

    # Valor em cada célula
    for i in range(5):
        for j in range(5):
            v = matriz[i, j]
            if not np.isnan(v):
                ax.text(j, i, f"{v:.1f}", ha="center", va="center", color="k",fontweight='bold')

    plt.colorbar(im, ax=ax, label=f"CMO Médio – Sudeste (R$/MWh)")
    plt.tight_layout()

    nome_fig = f"matriz_{deck}_CMO_Sudeste.png"
    plt.savefig(nome_fig, dpi=150)
    plt.close()

    print(f"[OK] Figura gerada: {nome_fig}")


# ================================================================
# Função principal
# ================================================================
def main():
    ena, cmo = carregar_dados()

    # Decks com pelo menos 2 sensibilidades
    decks = (
        ena.groupby("Deck")["Sensibilidade"]
        .nunique()
    )
    decks = decks[decks > 1].index.tolist()

    print("Decks detectados:", decks)

    for deck in decks:
        ena_deck = ena[ena["Deck"] == deck]
        cmo_deck = cmo[cmo["Deck"] == deck]

        matriz, se_vals, sul_vals = gerar_matriz_para_deck(
            ena_deck, cmo_deck, deck
        )

        if matriz is None:
            continue

        plotar_matriz(matriz, se_vals, sul_vals, deck)


if __name__ == "__main__":
    main()
