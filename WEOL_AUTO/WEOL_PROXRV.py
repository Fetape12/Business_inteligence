import os
import re

def extrair_e_atualizar_pq_bloco_9_com_patterns(base_dadger_path, i,nome_dadger):
    original_file = os.path.join(base_dadger_path, nome_dadger)
    novo_arquivo = os.path.join(base_dadger_path, f"dadger.rv{i+int(nome_dadger[-1])}")

        # Padrões para identificar cada região
    patterns = {
        "SUL": re.compile(r"^(PQ\s+SUL_(?:EOL|PCH|PCT|UFV|EOLgd|PCHgd|PCTgd|UFVgd)\s+2\s+)(\d+)(\s+.*)"),
        "SECO": re.compile(r"^(PQ\s+SECO_(?:EOL|PCH|PCT|UFV|EOLgd|PCHgd|PCTgd|UFVgd)\s+1\s+)(\d+)(\s+.*)"),
        "NE": re.compile(r"^(PQ\s+NE_(?:EOL|PCH|PCT|UFV|EOLgd|PCHgd|PCTgd|UFVgd)\s+3\s+)(\d+)(\s+.*)"),
        "N": re.compile(r"^(PQ\s+N_(?:EOL|PCH|PCT|UFV|EOLgd|PCHgd|PCTgd|UFVgd)\s+4\s+)(\d+)(\s+.*)")
    }


    with open(original_file, 'r', encoding='utf-8') as f:
        linhas = f.readlines()

    inicio_bloco = None
    fim_bloco = None

    for idx, linha in enumerate(linhas):
        if inicio_bloco is None and "BLOCO 9" in linha:
            inicio_bloco = idx
        elif inicio_bloco is not None and "BLOCO 10" in linha:
            fim_bloco = idx
            break

    if inicio_bloco is None or fim_bloco is None:
        print("⚠️ Bloco 9 ou 10 não encontrado.")
        return

    bloco_9_linhas = linhas[inicio_bloco:fim_bloco]
    outras_linhas = linhas[:inicio_bloco] + linhas[fim_bloco:]

    linhas_validas = []
    y_max = 0

    for line in bloco_9_linhas:
        for region, pattern in patterns.items():
            match = pattern.match(line)
            if match:
                y = int(match.group(2))  # Aqui sim é o valor de Y correto
                y_max = max(y_max, y)
                linhas_validas.append((line, pattern))
                break

    print(f"🔎 Maior valor de Y encontrado: {y_max}")

    novas_linhas_pq = []
    for line, pattern in linhas_validas:
        match = pattern.match(line)
        if match:
            y_atual = int(match.group(2))
            novo_y = y_atual - i
            if novo_y >= i:
                nova_linha = f"{match.group(1)}{novo_y}{match.group(3)}\n"
                novas_linhas_pq.append(nova_linha)
            else:
                print(f"🗑️ Linha removida com Y-1 = 0: {line.strip()}")

    # Remove linhas antigas PQ do bloco 9
    bloco_9_final = [
        line for line in bloco_9_linhas
        if not any(p.match(line) for p in patterns.values())
    ]
    bloco_9_final += novas_linhas_pq

    # Monta conteúdo final
    linhas_final = linhas[:inicio_bloco] + bloco_9_final + linhas[fim_bloco:]

    with open(novo_arquivo, 'w', encoding='utf-8') as f:
        f.writelines(linhas_final)

    print(f"✅ Arquivo salvo como: {novo_arquivo}")

# Exemplo de uso
# base_dadger_path = r"C:\Users\FelipeTartaroPereira\Desktop\LIPE\WEOL_AUTO\out"
# extrair_e_atualizar_pq_bloco_9_com_patterns(base_dadger_path, 1,"dadger.rv2")
