import re
import shutil
import os

base_dadger_path = r"C:\Users\FelipeTartaroPereira\Desktop\LIPE\WEOL_AUTO"
original_file = os.path.join(base_dadger_path, "dadger.rv2")
output_dir = os.path.join(base_dadger_path, "out")

# Criar a pasta 'out' se não existir
os.makedirs(output_dir, exist_ok=True)

# Padrão para encontrar todas as linhas desejadas
patterns = {
    "SUL": re.compile(r"^(PQ\s+SUL_EOL\s+2\s+)(\d+)(\s+\d+)"),
    "NE": re.compile(r"^(PQ\s+NE_EOL\s+3\s+)(\d+)(\s+\d+)"),
    "N": re.compile(r"^(PQ\s+N_EOL\s+4\s+)(\d+)(\s+\d+)")
}

def process_file(input_path, output_path, y_max_reduction):
    for region, pattern in patterns.items():
        encontradas = []
        max_y = 0
        linha_y1 = None
        linha_y1_index = None
        linha_ymax = None
        linha_ymax_index = None

        # Ler o arquivo e encontrar as linhas correspondentes
        with open(input_path, "r", encoding="utf-8") as file:
            linhas = file.readlines()

        for line_number, line in enumerate(linhas):
            match = pattern.search(line)
            if match:
                y_value = int(match.group(2))
                if y_value == 1 and linha_y1 is None:
                    linha_y1 = line  # Armazena a linha Y=1
                    linha_y1_index = line_number
                if y_value > max_y:
                    max_y = y_value
                    linha_ymax = line
                    linha_ymax_index = line_number
                encontradas.append((line_number, y_value, line))

        # Se não encontrou Y=1 ou Y máximo, aborta a operação
        if linha_y1 is None or linha_ymax is None:
            print(f"Erro: Linha Y=1 ou Y máximo não encontrada para {region}.")
            continue
        
        new_max_y = max_y - y_max_reduction
        if new_max_y < 1:
            print(f"Erro: Novo Y máximo menor que 1 para {region}.")
            continue

        # Criar novas linhas baseadas na linha Y=1, até new_max_y-1
        novas_linhas = [linha_y1]  # Mantém a linha Y=1
        for y in range(2, new_max_y):  # Até new_max_y-1
            nova_linha = re.sub(pattern, fr"\g<1>{y}\g<3>", linha_y1)  # Substitui Y=1 pelo novo Y
            novas_linhas.append(nova_linha)
        novas_linhas.append(re.sub(pattern, fr"\g<1>{new_max_y}\g<3>", linha_y1))  # Linha Y_max-1 inalterada
        
        # Manter todas as outras linhas do arquivo
        linhas_final = linhas[:linha_y1_index] + novas_linhas + [lin for i, lin in enumerate(linhas) if i > linha_ymax_index and not pattern.search(lin)]
        
        # Escrever novo arquivo na pasta 'out'
        with open(output_path, "w", encoding="utf-8") as file:
            file.writelines(linhas_final)
        
        print(f"Arquivo {output_path} criado para {region} com Y variando de 1 até {new_max_y-1}, mantendo Y={new_max_y} inalterado.")

# Criar versões do arquivo com estágios reduzidos dentro de "out"
shutil.copy(original_file, os.path.join(output_dir, "dadger.rv2"))
for i in range(2, 3):
    input_file = os.path.join(output_dir, f"dadger.rv{i}")
    output_file = os.path.join(output_dir, f"dadger.rv{i+1}")
    process_file(input_file, output_file, 1)
