import re
import shutil
import os
import chardet
base_dadger_path = r"C:\Users\FelipeTartaroPereira\Desktop\LIPE\WEOL_AUTO"
original_file = os.path.join(base_dadger_path, "dadger.rv0")
output_dir = os.path.join(base_dadger_path, "out")

os.makedirs(output_dir, exist_ok=True)

# Padrões para identificar cada submercado com qualquer tipo de fonte
patterns = {
    "SUL": re.compile(r"^(PQ\s+SUL_(EOL|PCH|PCT|UFV|EOLgd|PCHgd|PCTgd|UFVgd)\s+2\s+)(\d+)(\s+\d+)"),
    "SECO": re.compile(r"^(PQ\s+SECO_(EOL|PCH|PCT|UFV|EOLgd|PCHgd|PCTgd|UFVgd)\s+1\s+)(\d+)(\s+\d+)"),
    "NE": re.compile(r"^(PQ\s+NE_(EOL|PCH|PCT|UFV|EOLgd|PCHgd|PCTgd|UFVgd)\s+3\s+)(\d+)(\s+\d+)"),
    "N": re.compile(r"^(PQ\s+N_(EOL|PCH|PCT|UFV|EOLgd|PCHgd|PCTgd|UFVgd)\s+4\s+)(\d+)(\s+\d+)")
}

def remover_linhas_repetidas(linhas, patterns):
    bloco9_idx = next((i for i, l in enumerate(linhas) if "BLOCO 9" in l), None)
    bloco10_idx = next((i for i, l in enumerate(linhas) if "BLOCO 10" in l), None)

    if bloco9_idx is None or bloco10_idx is None:
        print("❌ BLOCO 9 ou BLOCO 10 não encontrados.")
        return linhas

    trecho = linhas[bloco9_idx + 1 : bloco10_idx]
    linhas_filtradas = []
    vistas = set()

    for linha in trecho:
        if any(p.match(linha) for p in patterns.values()):
            if linha not in vistas:
                vistas.add(linha)
                linhas_filtradas.append(linha)
            else:
                print(f"🗑️ Linha duplicada removida: {linha.strip()}")
        else:
            linhas_filtradas.append(linha)

    return (
        linhas[:bloco9_idx + 1]
        + linhas_filtradas
        + linhas[bloco10_idx:]
    )
def manter_ultima_ocorrencia_mesmo_nome_y(linhas, patterns):
    bloco9_idx = next((i for i, l in enumerate(linhas) if "BLOCO 9" in l), None)
    bloco10_idx = next((i for i, l in enumerate(linhas) if "BLOCO 10" in l), None)

    if bloco9_idx is None or bloco10_idx is None:
        print("❌ BLOCO 9 ou BLOCO 10 não encontrados.")
        return linhas

    trecho = linhas[bloco9_idx + 1 : bloco10_idx]
    ultimas_linhas = {}
    for idx, linha in enumerate(trecho):
        for pattern in patterns.values():
            match = pattern.match(linha)
            if match:
                chave = match.group(1).strip() + f" Y={match.group(3)}"
                ultimas_linhas[chave] = idx  # guarda o índice da última ocorrência

    linhas_filtradas = []
    for idx, linha in enumerate(trecho):
        manter = True
        for pattern in patterns.values():
            match = pattern.match(linha)
            if match:
                chave = match.group(1).strip() + f" Y={match.group(3)}"
                if idx < ultimas_linhas[chave]:
                    print(f"🗑️ Linha duplicada com mesmo nome e Y removida: {linha.strip()}")
                    manter = False
                break
        if manter:
            linhas_filtradas.append(linha)

    return linhas[:bloco9_idx + 1] + linhas_filtradas + linhas[bloco10_idx:]

import chardet

def detectar_encoding(caminho_arquivo):
    with open(caminho_arquivo, 'rb') as f:
        resultado = chardet.detect(f.read(10000))
    encoding = resultado['encoding']

    if encoding.lower() == 'ascii':  # fallback se parecer ASCII
        encoding = 'latin1'

    return encoding

def process_file(input_path, output_path):
    encoding = detectar_encoding(input_path)
    print(f"📄 Encoding detectado (ou ajustado): {encoding}")

    with open(input_path, "r", encoding=encoding) as file:
        linhas = file.readlines()

    novas_linhas_por_posicao = {}

    for region, pattern in patterns.items():
        blocos = {}

        for i, line in enumerate(linhas):
            match = pattern.match(line)
            if match:
                chave = match.group(1).strip()  # ex: PQ SUL_PCHgd 2
                y_value = int(match.group(3))
                if chave not in blocos:
                    blocos[chave] = []
                blocos[chave].append((i, y_value, line))

        for chave, entradas in blocos.items():
            entradas.sort(key=lambda x: x[1])  # ordenar por Y
            y_max = entradas[-1][1]
            linha_y1 = next((e for e in entradas if e[1] == 1), None)

            if not linha_y1:
                print(f"⚠️ Linha Y=1 não encontrada para {chave}. Pulando...")
                continue

            nova_linha_base = linha_y1[2]
            novas_linhas = []

            for y in range(1, y_max):
                nova_linha = pattern.sub(lambda m: f"{m.group(1)}{y}{m.group(4)}", nova_linha_base)
                novas_linhas.append(nova_linha)

            linha_ymax_original = next((e[2] for e in entradas if e[1] == y_max), None)
            if linha_ymax_original:
                novas_linhas.append(linha_ymax_original)

            pos_insercao = linha_y1[0]
            novas_linhas_por_posicao[pos_insercao] = novas_linhas
            print(f"✅ {chave}: inserido Y=1 até Y={y_max}")

    # Inserir novas linhas
    nova_lista_linhas = []
    for i, linha in enumerate(linhas):
        if i in novas_linhas_por_posicao:
            nova_lista_linhas.extend(novas_linhas_por_posicao[i])
        else:
            nova_lista_linhas.append(linha)

    # Remover duplicadas exatas
    nova_lista_linhas = remover_linhas_repetidas(nova_lista_linhas, patterns)

    # Remover duplicadas com mesmo nome + Y, mantendo a última
    nova_lista_linhas = manter_ultima_ocorrencia_mesmo_nome_y(nova_lista_linhas, patterns)

    with open(output_path, "w", encoding="utf-8") as file:
        file.writelines(nova_lista_linhas)
    print(f"📝 Arquivo salvo: {output_path}")

# # Copiar arquivo original para pasta out
# shutil.copy(original_file, os.path.join(output_dir, "dadger.rv2"))

# # Gerar novos arquivos
# for i in range(1, 3):
#     input_file = os.path.join(output_dir, f"dadger.rv{2}")
#     output_file = os.path.join(output_dir, f"dadger.rv{i+1}")
#     process_file(input_file, output_file)
