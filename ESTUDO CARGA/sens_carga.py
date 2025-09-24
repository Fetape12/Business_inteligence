import re

def ajustar_mercado_formatado(input_path, output_path):
    with open(input_path, 'r', encoding='utf-8') as f:
        lines = f.readlines()

    # Localizar início e fim da seção "MERCADO DE ENERGIA TOTAL"
    start_idx = next(i for i, l in enumerate(lines) if "MERCADO DE ENERGIA TOTAL" in l)
    end_idx = next(i for i, l in enumerate(lines[start_idx:], start=start_idx) if re.match(r"\s*999\s*", l))

    # Dicionário com ajustes por bloco
    ajustes = {1: -1000, 2: -500, 3: -200}
    bloco = None
    i = start_idx + 1

    while i < end_idx:
        line = lines[i]

        # Detectar início de um novo bloco
        if re.match(r"^\s*\d+\s*$", line.strip()):
            bloco = int(line.strip())
            i += 1
            continue

        # Se estivermos dentro de um bloco com ajuste
        if bloco in ajustes:
            # Verificar se a linha começa com um ano (ex: "2026")
            match = re.match(r"^(\s*\d{4})(.*)", line)
            if match:
                prefixo = match.group(1)
                conteudo = match.group(2)

                # Substituir todos os números que terminam com "." mantendo o mesmo espaçamento
                def substituir(matchobj):
                    espaco_antes = matchobj.group(1)
                    numero_str = matchobj.group(2)
                    espaco_depois = matchobj.group(3)
                    novo_valor = int(numero_str) + ajustes[bloco]
                    novo_formatado = f"{novo_valor}."
                    return f"{espaco_antes}{novo_formatado.rjust(len(numero_str)+1)}{espaco_depois}"

                nova_linha = re.sub(r"(\s+)(\d+)\.(\s*)", substituir, conteudo)
                lines[i] = f"{prefixo}{nova_linha}\n"

        i += 1

    # Salvar arquivo modificado
    with open(output_path, 'w', encoding='utf-8') as f:
        f.writelines(lines)

    print(f"✅ Arquivo salvo como: {output_path}")



# === USO ===
input_file = r"C:\Users\FelipeTartaroPereira\Documents\LIPE\ESTUDO CARGA\sistema.dat"
output_file = r"C:\Users\FelipeTartaroPereira\Documents\LIPE\ESTUDO CARGA\sistema_sense.dat"
ajustar_mercado_formatado(input_file, output_file)
# === USO ===