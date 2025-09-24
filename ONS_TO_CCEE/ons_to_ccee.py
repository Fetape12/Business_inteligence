import os
import sys
import glob
import pandas as pd

def get_base_dir():
    """Retorna o diretório base, mesmo dentro do executável PyInstaller"""
    if getattr(sys, 'frozen', False):  # Se for .exe
        return os.path.dirname(sys.executable)
    return os.path.dirname(os.path.abspath(__file__))

def editar_dadger(input_path, output_path, lista_codigos):
    with open(input_path, 'r', encoding='latin1') as f:
        linhas = f.readlines()

    nova_lista = []
    dentro_bloco = False
    contador_modificadas = 0

    for i, linha in enumerate(linhas):
        if "&         (REGISTROS RE)" in linha:
            dentro_bloco = True
            print(f"[INFO] Início da seção RE encontrado na linha {i}")
            nova_lista.append(linha)
            continue
        elif "&         (REGISTROS VI)" in linha:
            dentro_bloco = False
            print(f"[INFO] Fim da seção RE encontrado na linha {i}")
            nova_lista.append(linha)
            continue

        if dentro_bloco:
            linha_strip = linha.strip()
            if linha_strip.startswith('&') or linha_strip == '':
                nova_lista.append(linha)
                continue

            partes = linha.strip().split()
            if len(partes) > 1:
                try:
                    codigo = int(partes[1])
                    if codigo in lista_codigos:
                        nova_lista.append('&' + linha)
                        contador_modificadas += 1
                        print(f"[EDITADO] Linha {i+1} (código {codigo}): {linha.strip()}")
                    else:
                        nova_lista.append(linha)
                except ValueError:
                    nova_lista.append(linha)
            else:
                nova_lista.append(linha)
        else:
            nova_lista.append(linha)

    os.makedirs(os.path.dirname(output_path), exist_ok=True)

    with open(output_path, 'w', encoding='latin1') as f_out:
        f_out.writelines(nova_lista)

    print("\n✅ Processamento concluído.")
    print(f"Total de linhas modificadas: {contador_modificadas}")
    print(f"Arquivo salvo em: {output_path}")

if __name__ == "__main__":
    base_dir = get_base_dir()

    pasta_in = os.path.join(base_dir, "in")
    pasta_out = os.path.join(base_dir, "out")
    caminho_excel = os.path.join(base_dir, "infos.xlsx")

    # Forçar execução na pasta onde está o .exe
    os.chdir(base_dir)

    # Buscar arquivo DADGER.rv*
    arquivos_dadger = glob.glob(os.path.join(pasta_in, "dadger.rv*"))
    if not arquivos_dadger:
        print("❌ Nenhum arquivo 'dadger.rvX' encontrado na pasta 'in/'.")
        sys.exit(1)

    caminho_entrada = arquivos_dadger[0]
    print(f"✔ Arquivo DADGER encontrado: {os.path.basename(caminho_entrada)}")

    caminho_saida = os.path.join(pasta_out, "dadger_ons_to_ccee.rv1")

    # Ler os códigos do Excel
    try:
        df_codigos = pd.read_excel(caminho_excel, usecols="A", engine="openpyxl")
        lista_codigos = df_codigos.iloc[:, 0].dropna().astype(int).tolist()
        print(f"✔ Lista de códigos carregada de infos.xlsx: {lista_codigos}")
    except Exception as e:
        print(f"❌ Erro ao ler a planilha infos.xlsx: {e}")
        sys.exit(1)

    # Rodar função principal
    editar_dadger(caminho_entrada, caminho_saida, lista_codigos)
