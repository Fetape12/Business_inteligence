import pandas as pd
import re

# === INPUTS DO USUÁRIO ===
MES_REFERENCIA = "202510"
csv_path = r"C:\Users\FelipeTartaroPereira\Documents\LIPE\CVU_AUTO\custo_variavel_unitario_estrutural_2025.csv"
clast_path = r"C:\Users\FelipeTartaroPereira\Documents\LIPE\CVU_AUTO\CLAST.DAT"
saida_path = r"C:\Users\FelipeTartaroPereira\Documents\LIPE\CVU_AUTO\CLAST_ATT.DAT"  # Novo arquivo atualizado

# === LEITURA DO CSV ===
df = pd.read_csv(csv_path, delimiter=",", dtype=str)
df['ANO_HORIZONTE'] = df['ANO_HORIZONTE'].astype(int)
df['CVU_ESTRUTURAL'] = df['CVU_ESTRUTURAL'].astype(float)

df_filtrado = df[(df['MES_REFERENCIA'] == MES_REFERENCIA) &
                 (df['ANO_HORIZONTE'].between(2025, 2029))]

grupo_cvus = df_filtrado.groupby("CODIGO_MODELO_PRECO").apply(
    lambda g: g.sort_values("ANO_HORIZONTE")["CVU_ESTRUTURAL"].tolist()
).to_dict()

re_num = re.compile(r"^\s*(\d{1,4})\s+")
re_custos_blocos = re.compile(r"(\s+[\d.]+)")

linhas_modificadas = []
with open(clast_path, "r", encoding="utf-8") as f:
    for linha in f:
        if "9999" in linha:
            linhas_modificadas.append(linha)
            break

        m_num = re_num.match(linha)
        if m_num:
            num = m_num.group(1)
            if num in grupo_cvus and len(grupo_cvus[num]) == 5:
                novos = grupo_cvus[num]
                blocos = re_custos_blocos.findall(linha)
                if len(blocos) >= 5:
                    # Extrair valores originais float, convertendo strings para float para comparar
                    originais = [float(b.strip()) for b in blocos[-5:]]

                    # Comparar valores originais e novos para decidir se modifica
                    valores_diferentes = any(abs(o - n) > 1e-6 for o, n in zip(originais, novos))

                    if valores_diferentes:
                        novos_blocos_formatados = []
                        for bloco_original, valor_novo in zip(blocos[-5:], novos):
                            tamanho_bloco = len(bloco_original)
                            valor_str = f"{valor_novo:.2f}"
                            espacos_restantes = tamanho_bloco - len(valor_str)
                            if espacos_restantes < 1:
                                novo_bloco = " " + valor_str
                            else:
                                novo_bloco = " " * espacos_restantes + valor_str
                            novos_blocos_formatados.append(novo_bloco)

                        match_custos = re.search(r"(\s+[\d.]+){5}$", linha)
                        if match_custos:
                            start_custos = match_custos.start()
                            linha_nova = linha[:start_custos] + "".join(novos_blocos_formatados) + "\n"
                        else:
                            linha_nova = linha.strip() + "".join(novos_blocos_formatados) + "\n"

                        print(f"✔ Substituindo NUM {num}: {linha.strip()}")
                        print(f"→ Nova linha: {linha_nova.strip()}")
                        print()
                        linhas_modificadas.append(linha_nova)
                        continue

        linhas_modificadas.append(linha)

with open(saida_path, "w", encoding="utf-8") as f_out:
    f_out.writelines(linhas_modificadas)

print(f"\n✅ Arquivo salvo como: {saida_path}")
