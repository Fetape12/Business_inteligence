import pandas as pd
import re
from datetime import datetime

# === Entradas e caminhos dos arquivos ===
mes_referencia_input = "202509"
arquivo_dat = "CVU_AUTO\\CLAST.DAT"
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

# === Extrai dados das usinas
usinas = []
for linha in linhas_dados:
    match = re.match(r'\s*(\d+)\s+([\d.]+)\s+(\d+)\s+(\d+)\s+(\d+)?\s*(\d+)?\s+(.*)', linha)
    if match:
        usinas.append({
            "NUM": int(match.group(1)),
            "CUSTO_ANTIGO": float(match.group(2)),
            "MES_INI": int(match.group(3)),
            "ANO_INI": int(match.group(4)),
            "MES_FIM": int(match.group(5)) if match.group(5) else None,
            "ANO_FIM": int(match.group(6)) if match.group(6) else None,
            "NOME": match.group(7).strip()
        })

# === Leitura e pré-processamento do CSV
df_csv = pd.read_csv(arquivo_csv, sep=',', encoding='latin1')
df_csv.columns = df_csv.columns.str.normalize('NFKD').str.encode('ascii', errors='ignore').str.decode('utf-8')
df_csv.rename(columns={"CODIGO_MODELO_PREAO": "CODIGO_MODELO_PRECO"}, inplace=True)

df_csv["INICIO_SUPRIMENTO"] = pd.to_datetime(df_csv["INICIO_SUPRIMENTO"], errors='coerce', dayfirst=True)
df_csv["TERMINO_SUPRIMENTO"] = pd.to_datetime(df_csv["TERMINO_SUPRIMENTO"], errors='coerce', dayfirst=True)
df_csv["MES_REFERENCIA"] = df_csv["MES_REFERENCIA"].astype(str).str.extract(r'(\d{6})')[0]

df_csv = df_csv[df_csv["MES_REFERENCIA"] == mes_referencia_input]

if df_csv.empty:
    print(f"❌ Nenhuma linha encontrada com MES_REFERENCIA = {mes_referencia_input}")
else:
    print(f"✅ {len(df_csv)} registros encontrados com MES_REFERENCIA = {mes_referencia_input}")

# === Atualização dos CVUs
alteracoes = []  # ← Aqui armazenamos as alterações para gerar a tabela

for usina in usinas:
    cod = usina["NUM"]
    candidatos = df_csv[df_csv["CODIGO_MODELO_PRECO"] == cod]

    if candidatos.empty:
        continue

    if candidatos["CVU_CONJUNTURAL"].nunique() > 1:
        print(f"⚠️ Usina {cod} ({usina['NOME']}) tem múltiplos CVUs:")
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

    custo_antigo = usina["CUSTO_ANTIGO"]
    custo_novo = float(candidato["CVU_CONJUNTURAL"])
    diferenca = custo_novo - custo_antigo

    usina.update({
        "CUSTO_NOVO": custo_novo,
        "MES_INI": data_ini_final.month,
        "ANO_INI": data_ini_final.year,
        "MES_FIM": data_fim_csv.month,
        "ANO_FIM": data_fim_csv.year
    })

    alteracoes.append({"NUM": cod, "NOME": usina["NOME"], "ANTIGO": custo_antigo, "NOVO": custo_novo, "DIF": diferenca})

    sinal = "↑ aumento" if diferenca > 0 else "↓ redução" if diferenca < 0 else "↔ igual"
    print(f"✅ Usina {cod} ({usina['NOME']}): CVU {custo_antigo:.2f} → {custo_novo:.2f} ({sinal}, dif = {diferenca:.2f})")

# === Grava CLAST_CONJ_ATT.DAT
linhas_saida = cabecalho.copy()
for u in usinas:
    custo = u.get("CUSTO_NOVO", u["CUSTO_ANTIGO"])
    if None not in (u['MES_INI'], u['ANO_INI'], u['MES_FIM'], u['ANO_FIM']):
        linha_formatada = f"{u['NUM']:5d}  {custo:8.2f}  {u['MES_INI']:2d} {u['ANO_INI']:4d}  {u['MES_FIM']:2d} {u['ANO_FIM']:4d}  {u['NOME']}\n"
        linhas_saida.append(linha_formatada)
    else:
        print(f"⚠️ Dados incompletos para usina {u['NUM']} ({u['NOME']}), linha ignorada.")

with open(arquivo_saida, "w", encoding="latin1") as out_file:
    out_file.writelines(linhas_saida)

print(f"\n✅ Arquivo atualizado salvo como: {arquivo_saida} com MES_REFERENCIA = {mes_referencia_input}")

# === Estatística das alterações agrupadas por faixa de custo antigo
df_alt = pd.DataFrame(alteracoes)
if not df_alt.empty:
    bins = [0, 120, 200, 350, 600, 5000]
    labels = ["0–120", "120–200", "200–350", "350–600", "600–5000"]
    df_alt["Faixa_CVU_Antigo"] = pd.cut(df_alt["ANTIGO"], bins=bins, labels=labels, right=False)

    media_dif = df_alt.groupby("Faixa_CVU_Antigo")["DIF"].mean().reset_index()
    print("\n📊 Média das alterações de CVU por faixa de custo anterior:")
    print(media_dif.to_string(index=False))
else:
    print("\nℹ️ Nenhuma alteração de CVU registrada para cálculo das médias por faixa.")
