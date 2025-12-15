import pandas as pd
import re
from datetime import datetime
from dateutil.relativedelta import relativedelta
from pathlib import Path

# === INPUTS DO USUÁRIO ===
# Se quiser forçar manualmente, informe "AAAAMM"; senão deixe None para autodetectar do CSV.
OVERRIDE_MES_REFERENCIA = None
csv_path = r"C:\Users\FelipeTartaroPereira\Documents\LIPE\CVU_AUTO\custo_variavel_unitario_estrutural_2025.csv"
clast_path = r"C:\Users\FelipeTartaroPereira\Documents\LIPE\CVU_AUTO\CLAST.DAT"
saida_path = r"C:\Users\FelipeTartaroPereira\Documents\LIPE\CVU_AUTO\CLAST_ATT.DAT"
resumo_csv_out = str(Path(saida_path).with_name("resumo_alteracoes_cvu.csv"))

TOL = 1e-9  # tolerância numérica

# === FUNÇÕES AUXILIARES ===
def detectar_mes_referencia(df: pd.DataFrame) -> str:
    col = df["MES_REFERENCIA"].astype(str).str.extract(r"(\d{6})", expand=False).dropna()
    if col.empty:
        raise ValueError("Não foi possível detectar MES_REFERENCIA no CSV.")
    ultimo = col.max()
    ano, mes = int(ultimo[:4]), int(ultimo[4:])
    if not (1 <= mes <= 12):
        raise ValueError(f"MES_REFERENCIA inválido detectado: {ultimo}")
    return ultimo

def mes_anterior_str(mes_ref_str: str) -> str:
    dt = datetime.strptime(mes_ref_str + "01", "%Y%m%d")
    prev = dt - relativedelta(months=1)
    return prev.strftime("%Y%m")

def formatar_blocos_substituidos(linha: str, novos5):
    match_custos = re.search(r"(\s+[\d.]+){5}$", linha)
    if not match_custos:
        novos_txt = "".join([f" {v:.2f}" for v in novos5])
        return linha.rstrip("\n") + novos_txt + "\n"
    start = match_custos.start()
    trecho_custos = linha[start:]
    blocos = re.findall(r"(\s+[\d.]+)", trecho_custos)
    novos_blocos_formatados = []
    for bloco_original, valor_novo in zip(blocos[-5:], novos5):
        tam = len(bloco_original)
        valor_str = f"{valor_novo:.2f}"
        espacos = tam - len(valor_str)
        novo_bloco = (" " * max(1, espacos)) + valor_str
        novos_blocos_formatados.append(novo_bloco)
    return linha[:start] + "".join(novos_blocos_formatados) + "\n"

# === LEITURA DO CSV ===
df = pd.read_csv(csv_path, delimiter=",", dtype=str)
df["ANO_HORIZONTE"] = df["ANO_HORIZONTE"].astype(int)
df["CVU_ESTRUTURAL"] = df["CVU_ESTRUTURAL"].astype(float)

# Detecta MES_REFERENCIA (ou usa override)
MES_REFERENCIA = OVERRIDE_MES_REFERENCIA or detectar_mes_referencia(df)
MES_ANTERIOR = mes_anterior_str(MES_REFERENCIA)
ANO_BASE = int(MES_REFERENCIA[:4])

# Janela dinâmica de horizontes:
# - Para ANÁLISE: ANO_BASE .. ANO_BASE+5 (6 anos)
# - Para CLAST (5 blocos): ANO_BASE .. ANO_BASE+4
ANOS_ANALISE = list(range(ANO_BASE, ANO_BASE + 6))
ANOS_CLAST = list(range(ANO_BASE, ANO_BASE + 5))

print(f"➡ MES_REFERENCIA detectado: {MES_REFERENCIA} (ANO_BASE={ANO_BASE})")
print(f"➡ MES_ANTERIOR calculado:   {MES_ANTERIOR}")
print(f"➡ ANOS_ANALISE: {ANOS_ANALISE}")
print(f"➡ ANOS_CLAST (5 blocos): {ANOS_CLAST}")

# Filtra apenas anos da janela dinâmica
df = df[df["ANO_HORIZONTE"].isin(ANOS_ANALISE)].copy()

# Particiona mês novo e anterior
df_novo = df[df["MES_REFERENCIA"] == MES_REFERENCIA].copy()
df_ant  = df[df["MES_REFERENCIA"] == MES_ANTERIOR].copy()
if df_novo.empty:
    raise ValueError(f"Não há registros para MES_REFERENCIA={MES_REFERENCIA} no CSV.")

# === MAPEAMENTO PARA ATUALIZAÇÃO DO CLAST (exactamente 5 anos ANO_BASE..ANO_BASE+4) ===
# Monta matriz por usina (linhas) x anos (colunas) e garante ordem dos 5 anos para o CLAST
pivot_novo = (
    df_novo[df_novo["ANO_HORIZONTE"].isin(ANOS_CLAST)]
    .pivot_table(index="CODIGO_MODELO_PRECO",
                 columns="ANO_HORIZONTE",
                 values="CVU_ESTRUTURAL",
                 aggfunc="first")
    .reindex(columns=ANOS_CLAST)
)

# Dicionário: usina -> lista de 5 CVUs (se algum dos 5 anos estiver ausente, a usina é ignorada)
grupo_cvus_5 = {}
for cod, row in pivot_novo.iterrows():
    if row.isna().any():
        continue  # pula usina sem os 5 anos necessários
    grupo_cvus_5[str(cod)] = row.astype(float).tolist()

# === ATUALIZAÇÃO DO CLAST.DAT ===
re_num = re.compile(r"^\s*(\d{1,4})\s+")
linhas_modificadas = []
with open(clast_path, "r", encoding="utf-8") as f:
    for linha in f:
        if "9999" in linha:
            linhas_modificadas.append(linha)
            break
        m_num = re_num.match(linha)
        if m_num:
            num = m_num.group(1)
            novos5 = grupo_cvus_5.get(num)
            if novos5:
                linha_nova = formatar_blocos_substituidos(linha, novos5)
                if linha_nova != linha:
                    print(f"✔ Substituindo NUM {num}:\n  OLD: {linha.strip()}\n  NEW: {linha_nova.strip()}\n")
                linhas_modificadas.append(linha_nova)
                continue
        linhas_modificadas.append(linha)

with open(saida_path, "w", encoding="utf-8") as f_out:
    f_out.writelines(linhas_modificadas)
print(f"\n✅ Arquivo salvo como: {saida_path}")

# === ANÁLISE DE ALTERAÇÕES (MÊS NOVO x MÊS ANTERIOR, usando ANOS_ANALISE) ===
chaves = ["CODIGO_MODELO_PRECO", "ANO_HORIZONTE"]
cols_keep = chaves + ["CVU_ESTRUTURAL"]

novo_ren = df_novo[cols_keep].rename(columns={"CVU_ESTRUTURAL": "CVU_NOVO"})
ant_ren  = df_ant [cols_keep].rename(columns={"CVU_ESTRUTURAL": "CVU_ANT"})

cmp = pd.merge(novo_ren, ant_ren, on=chaves, how="left")

# Diferenças e variação “sobre o novo”
cmp["dif_abs"] = cmp["CVU_NOVO"] - cmp["CVU_ANT"]
cmp["var_perc_sobre_novo"] = (cmp["CVU_NOVO"] - cmp["CVU_ANT"]) / cmp["CVU_NOVO"]

# Exclusões:
# - sem valor anterior (usina nova/ausente)
# - var == 100% do valor novo (anterior=0 -> (novo-ant)/novo == 1)
cmp["excluir"] = cmp["CVU_ANT"].isna() | (
    (cmp["CVU_NOVO"].abs() > TOL) & ((cmp["var_perc_sobre_novo"] - 1.0).abs() <= 1e-9)
)

# Faixas por CVU do mês novo
bins = [0, 70, 150, 250, 400, 700, 5000]
labels = ["0–70", "70–150", "150–250", "250–400", "400–700", "700–5000"]
cmp["faixa_cvu_novo"] = pd.cut(cmp["CVU_NOVO"], bins=bins, labels=labels, right=True, include_lowest=True)

# Resumo por faixa
agr = cmp.groupby("faixa_cvu_novo", dropna=False)
resumo = pd.DataFrame({
    "count_incluidos": agr.apply(lambda g: (~g["excluir"]).sum()),
    "media_diferenca_abs": agr.apply(lambda g: g.loc[~g["excluir"], "dif_abs"].mean()),
    "media_var_perc_sobre_novo_%": agr.apply(lambda g: (100 * g.loc[~g["excluir"], "var_perc_sobre_novo"]).mean()),
    "count_excluidos_100pct_ou_sem_anterior": agr.apply(lambda g: g["excluir"].sum()),
}).reset_index()

resumo["media_diferenca_abs"] = resumo["media_diferenca_abs"].fillna(0.0)
resumo["media_var_perc_sobre_novo_%"] = resumo["media_var_perc_sobre_novo_%"].fillna(0.0)

# Salvar e mostrar
resumo.to_csv(resumo_csv_out, index=False, encoding="utf-8")
print("\n=== RESUMO DAS ALTERAÇÕES POR FAIXA DO CVU (mês novo) ===")
print(resumo.to_string(index=False))
print(f"\n📄 Resumo salvo em: {resumo_csv_out}")
