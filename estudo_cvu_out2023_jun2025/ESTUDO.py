import pandas as pd
import re

# === Caminhos dos arquivos ===
path_2023_clast = r"C:\Users\FelipeTartaroPereira\Documents\LIPE\estudo_cvu_out2023_jun2025\NW202310\CLAST.DAT"
path_2025_clast = r"C:\Users\FelipeTartaroPereira\Documents\LIPE\estudo_cvu_out2023_jun2025\NW202506\CLAST.DAT"
path_2023_term = r"C:\Users\FelipeTartaroPereira\Documents\LIPE\estudo_cvu_out2023_jun2025\NW202310\TERM.DAT"
path_2025_term = r"C:\Users\FelipeTartaroPereira\Documents\LIPE\estudo_cvu_out2023_jun2025\NW202506\TERM.DAT"
saida_excel = r"C:\Users\FelipeTartaroPereira\Documents\LIPE\comparacao_CLAST_2023_vs_2025.xlsx"

# === Função para ler o CLAST.DAT ===
def ler_clast(path, usar_colunas=None):
    dados = {}
    with open(path, encoding="utf-8") as f:
        for linha in f:
            if "9999" in linha:
                break
            match = re.match(r"\s*(\d+)\s+([\w\s\-\.]+?)\s+[A-Za-z]+\s+((?:[\d\.]+\s+){5})", linha)
            if match:
                num = int(match.group(1))
                nome = match.group(2).strip().upper()
                custos_raw = match.group(3).split()
                custos = [float(v) for v in custos_raw]
                if usar_colunas:
                    custos = [custos[i] for i in usar_colunas]
                dados[(num, nome)] = custos
    return dados

# === Função para ler o TERM.DAT e extrair POT ===
def ler_term(path):
    potencias = {}
    with open(path, encoding="utf-8") as f:
        for linha in f:
            match = re.match(r"\s*(\d+)\s+([\w\s\-\.]+?)\s+([\d\.]+)", linha)
            if match:
                num = int(match.group(1))
                nome = match.group(2).strip().upper()
                pot = float(match.group(3))
                potencias[(num, nome)] = pot
    return potencias

# === Leitura dos arquivos ===
dados_2023 = ler_clast(path_2023_clast, usar_colunas=[2, 3, 4])
dados_2025 = ler_clast(path_2025_clast, usar_colunas=[0, 1, 2])
pot_2023 = ler_term(path_2023_term)
pot_2025 = ler_term(path_2025_term)

# === Comparação ===
linhas = []
for chave in dados_2023:
    if chave in dados_2025:
        custos_2023 = dados_2023[chave]
        custos_2025 = dados_2025[chave]
        diferencas = [c2 - c1 for c1, c2 in zip(custos_2023, custos_2025)]
        linhas.append({
            "NUM": chave[0],
            "USINA": chave[1],
            "POT_2023": pot_2023.get(chave, None),
            "POT_2025": pot_2025.get(chave, None),
            "CUSTO_2023_2025": custos_2023[0],
            "CUSTO_2023_2026": custos_2023[1],
            "CUSTO_2023_2027": custos_2023[2],
            "CUSTO_2025_2025": custos_2025[0],
            "CUSTO_2025_2026": custos_2025[1],
            "CUSTO_2025_2027": custos_2025[2],
            "DIF_2025": diferencas[0],
            "DIF_2026": diferencas[1],
            "DIF_2027": diferencas[2],
        })

# === Exportar para Excel ===
df_resultado = pd.DataFrame(linhas)
df_resultado.sort_values("NUM", inplace=True)
df_resultado.to_excel(saida_excel, index=False)
print(f"✅ Comparação salva em: {saida_excel}")
