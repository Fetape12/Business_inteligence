import pandas as pd
import re
from datetime import datetime

# === Entradas e caminhos dos arquivos ===
mes_referencia_input = "202509"  # <-- altere aqui conforme necessário
arquivo_dat = "CVU_AUTO\\CLAST_MERCHANT_ATT.DAT"
arquivo_csv = "CVU_AUTO\\custo_variavel_unitario_conjuntural_revisado_2025.csv"
arquivo_saida = "CVU_AUTO\\CLAST_CONJ_ATT.DAT"

# === Converter MES_REFERENCIA para datetime
mes_ref_dt = pd.to_datetime(mes_referencia_input, format="%Y%m")

# === Leitura do CLAST.DAT a partir da linha com 9999 ===
with open(arquivo_dat, "r", encoding="latin1") as file:
    linhas = file.readlines()

inicio_idx = next(i for i, linha in enumerate(linhas) if linha.strip().startswith("9999")) + 1
cabecalho = linhas[:inicio_idx]
linhas_dados = linhas[inicio_idx:]

usinas = []
for linha in linhas_dados:
    match = re.match(r'\s*(\d+)\s+([\d.]+)\s+(\d+)\s+(\d+)\s+(\d+)?\s*(\d+)?\s+(.*)', linha)
    if match:
        num = int(match.group(1))
        custo = float(match.group(2))
        mes_ini = int(match.group(3))
        ano_ini = int(match.group(4))
        mes_fim = int(match.group(5)) if match.group(5) else None
        ano_fim = int(match.group(6)) if match.group(6) else None
        nome = match.group(7).strip()
        usinas.append({
            "NUM": num,
            "CUSTO_ANTIGO": custo,
            "MES_INI": mes_ini,
            "ANO_INI": ano_ini,
            "MES_FIM": mes_fim,
            "ANO_FIM": ano_fim,
            "NOME": nome
        })

# === Leitura do CSV com separador ',' e coluna corrigida ===

df_csv = pd.read_csv(arquivo_csv, sep=',', encoding='latin1')

# Corrige nomes de colunas com acentos e erros de codificação
df_csv.columns = df_csv.columns.str.normalize('NFKD').str.encode('ascii', errors='ignore').str.decode('utf-8')
df_csv.rename(columns={"CODIGO_MODELO_PREAO": "CODIGO_MODELO_PRECO"}, inplace=True)

# Converte colunas de data com dia primeiro
df_csv["INICIO_SUPRIMENTO"] = pd.to_datetime(df_csv["INICIO_SUPRIMENTO"], errors='coerce', dayfirst=True)
df_csv["TERMINO_SUPRIMENTO"] = pd.to_datetime(df_csv["TERMINO_SUPRIMENTO"], errors='coerce', dayfirst=True)

# MES_REFERENCIA tratado como string no formato 'AAAAMM'
df_csv["MES_REFERENCIA"] = df_csv["MES_REFERENCIA"].astype(str).str.extract(r'(\d{6})')[0]

# Aplica o filtro
df_csv = df_csv[df_csv["MES_REFERENCIA"] == mes_referencia_input]

# Verifica se algum registro foi encontrado
if df_csv.empty:
    print(f"❌ Nenhuma linha encontrada com MES_REFERENCIA = {mes_referencia_input}")
else:
    print(f"✅ {len(df_csv)} registros encontrados com MES_REFERENCIA = {mes_referencia_input}")



# Atualiza os dados das usinas
for usina in usinas:
    cod = usina["NUM"]
    candidatos = df_csv[df_csv["CODIGO_MODELO_PRECO"] == cod]

    if candidatos.empty:
        continue

    if candidatos["CVU_CONJUNTURAL"].nunique() > 1:
        print(f"⚠️ Usina {cod} ({usina['NOME']}) tem múltiplos CVUs no CSV:")
        print(candidatos[["LEILAO", "PRODUTO", "CVU_CONJUNTURAL"]])

    candidato = candidatos.iloc[0]

    data_ini_csv = candidato["INICIO_SUPRIMENTO"]
    data_fim_csv = candidato["TERMINO_SUPRIMENTO"]

    if pd.isna(data_ini_csv) or pd.isna(data_fim_csv):
        print(f"❌ Datas inválidas para usina {cod} ({usina['NOME']}) — ignorada.")
        continue

    data_ini_final = max(mes_ref_dt, data_ini_csv)

    if data_fim_csv <= data_ini_final:
        print(f"⚠️ Término <= início para usina {cod}: {data_fim_csv} <= {data_ini_final}")
        continue

    # Atualiza os dados da usina
    usina["CUSTO_NOVO"] = float(candidato["CVU_CONJUNTURAL"])
    usina["MES_INI"] = data_ini_final.month
    usina["ANO_INI"] = data_ini_final.year
    usina["MES_FIM"] = data_fim_csv.month
    usina["ANO_FIM"] = data_fim_csv.year

# === Gerar novo CLAST_CONJ_ATT.DAT ===
linhas_saida = cabecalho.copy()

for u in usinas:
    custo_antigo = u["CUSTO_ANTIGO"]
    custo = u.get("CUSTO_NOVO", custo_antigo)

    if "CUSTO_NOVO" in u:
        diferenca = custo - custo_antigo
        sinal = "↑ aumento" if diferenca > 0 else "↓ redução" if diferenca < 0 else "↔ igual"
        print(f"✅ Usina {u['NUM']} ({u['NOME']}): CVU {custo_antigo:.2f} → {custo:.2f} ({sinal}, dif = {diferenca:.2f})")
    else:
        print(f"ℹ️ Usina {u['NUM']} ({u['NOME']}) não encontrada no CSV — mantendo dados originais.")

    if None not in (u['MES_INI'], u['ANO_INI'], u['MES_FIM'], u['ANO_FIM']):
        linha_formatada = f"{u['NUM']:5d}  {custo:8.2f}  {u['MES_INI']:2d} {u['ANO_INI']:4d}  {u['MES_FIM']:2d} {u['ANO_FIM']:4d}  {u['NOME']}\n"
        linhas_saida.append(linha_formatada)
    else:
        print(f"⚠️ Dados incompletos para usina {u['NUM']} ({u['NOME']}), linha ignorada.")




with open(arquivo_saida, "w", encoding="latin1") as out_file:
    out_file.writelines(linhas_saida)

print(f"\n✅ Arquivo atualizado salvo como: {arquivo_saida} com MES_REFERENCIA = {mes_referencia_input}")
