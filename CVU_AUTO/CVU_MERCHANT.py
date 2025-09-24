# CVU_MERCHANT.py
import pandas as pd
import numpy as np
import re
import unicodedata

# === Entradas e caminhos dos arquivos ===
mes_referencia_input = "202509"  # <-- altere aqui (AAAAMM)
arquivo_dat = r"C:\Users\FelipeTartaroPereira\Documents\LIPE\CVU_AUTO\CLAST.DAT"
arquivo_csv = r"C:\Users\FelipeTartaroPereira\Documents\LIPE\CVU_AUTO\custo_variavel_unitario_merchant_2025.csv"
arquivo_saida = r"C:\Users\FelipeTartaroPereira\Documents\LIPE\CVU_AUTO\CLAST_MERCHANT_ATT.DAT"

# === Converter MES_REFERENCIA para datetime (início do mês)
mes_ref_dt = pd.to_datetime(mes_referencia_input, format="%Y%m")

# === Utilitários ===
def _strip_bom(s: str) -> str:
    if not isinstance(s, str): return s
    s = s.replace("\ufeff", "")
    if s.startswith("ï»¿"):  # BOM lido como latin1
        s = s[3:]
    return s

def _upper_no_accent(s: str) -> str:
    if s is None:
        return ""
    s = str(s)
    s = unicodedata.normalize("NFKD", s)
    s = "".join(ch for ch in s if not unicodedata.combining(ch))
    s = s.upper()
    return s

def _upper_no_accent_line(line: str) -> str:
    # aplica uppercase/sem acento à linha inteira (mantém números e espaçamentos)
    return _upper_no_accent(line)

def _to_float_local(x):
    if pd.isna(x): return np.nan
    s = str(x).strip()
    if s == "": return np.nan
    if s.count(",") == 1 and s.count(".") >= 1:
        s = s.replace(".", "").replace(",", ".")
    else:
        s = s.replace(",", ".")
    try: return float(s)
    except Exception: return np.nan

def _clean_col(col: str) -> str:
    col = _strip_bom(col or "")
    col = (pd.Series([col]).str.normalize('NFKD').str.encode('ascii', 'ignore').str.decode('utf-8').iloc[0])
    col = re.sub(r"[^0-9A-Za-z]+", "_", col)
    col = re.sub(r"_+", "_", col).strip("_").upper()
    return col

def _read_csv_robusto(path: str) -> pd.DataFrame:
    # tenta utf-8-sig (remove BOM), depois latin1; autodetecta sep, cai pra ';' se necessário
    for enc in ("utf-8-sig", "latin1"):
        try:
            df = pd.read_csv(path, sep=None, engine="python", encoding=enc)
            if df.shape[1] == 1:
                df = pd.read_csv(path, sep=";", encoding=enc)
            return df
        except Exception:
            continue
    return pd.read_csv(path, sep=";", encoding="latin1")

# === Leitura do CLAST.DAT a partir da linha com 9999 ===
with open(arquivo_dat, "r", encoding="latin1") as file:
    linhas = file.readlines()

try:
    inicio_idx = next(i for i, linha in enumerate(linhas) if linha.strip().startswith("9999")) + 1
except StopIteration:
    raise RuntimeError("Cabeçalho do CLAST.DAT não encontrado (linha iniciada por '9999').")

# cabeçalho transformado para MAIÚSCULO/sem acento
cabecalho = [_upper_no_accent_line(l) for l in linhas[:inicio_idx]]
linhas_dados = linhas[inicio_idx:]

# Parse dos registros existentes no CLAST.DAT
usinas = []
pad = re.compile(r'\s*(\d+)\s+([\d.]+)\s+(\d+)\s+(\d+)\s+(\d+)?\s*(\d+)?\s+(.*)')
for linha in linhas_dados:
    m = pad.match(linha)
    if not m:
        continue
    num = int(m.group(1))
    custo = float(m.group(2))
    mes_ini = int(m.group(3)); ano_ini = int(m.group(4))
    mes_fim = int(m.group(5)) if m.group(5) else None
    ano_fim = int(m.group(6)) if m.group(6) else None
    nome = (m.group(7) or "").strip()
    usinas.append({"NUM": num, "CUSTO_ANTIGO": custo, "MES_INI": mes_ini, "ANO_INI": ano_ini,
                   "MES_FIM": mes_fim, "ANO_FIM": ano_fim, "NOME": nome})

# === Leitura do CSV merchant ===
df = _read_csv_robusto(arquivo_csv)
raw_cols = list(df.columns)
df.columns = [_clean_col(c) for c in df.columns]
print(f"[info] Colunas (originais): {raw_cols}")
print(f"[info] Colunas (normalizadas): {list(df.columns)}")

needed = {"MES_REFERENCIA", "CODIGO_MODELO_PRECO", "EMPREENDIMENTO",
          "DATA_INICIO", "DATA_FIM", "CVU_SCF", "CVU_CF"}
missing = needed - set(df.columns)
if missing:
    raise ValueError(f"Colunas ausentes no CSV merchant (após normalização): {sorted(missing)}")

# Filtro MES_REFERENCIA
df["MES_REFERENCIA"] = df["MES_REFERENCIA"].astype(str).str.replace(r"\D", "", regex=True).str[:6]
df = df[df["MES_REFERENCIA"] == mes_referencia_input].copy()
if df.empty:
    print(f"❌ Nenhuma linha encontrada no CSV merchant com MES_REFERENCIA = {mes_referencia_input}")
else:
    print(f"✅ {len(df)} linhas no CSV merchant para MES_REFERENCIA = {mes_referencia_input}")

# Datas e CVU escolhido
df["DATA_INICIO"] = pd.to_datetime(df["DATA_INICIO"].astype(str).map(_strip_bom), errors="coerce", dayfirst=True)
df["DATA_FIM"]    = pd.to_datetime(df["DATA_FIM"].astype(str).map(_strip_bom), errors="coerce", dayfirst=True)
df["CVU_SCF"] = df["CVU_SCF"].apply(_to_float_local)
df["CVU_CF"]  = df["CVU_CF"].apply(_to_float_local)
df["CVU_ESCOLHIDO"] = df[["CVU_SCF", "CVU_CF"]].max(axis=1, skipna=True)

mask_bad = df["DATA_INICIO"].isna() | df["DATA_FIM"].isna() | df["CVU_ESCOLHIDO"].isna()
if mask_bad.any():
    print(f"⚠️ {mask_bad.sum()} linha(s) com DATA/CVU inválidos foram ignoradas.")
df = df[~mask_bad].copy()

# Tipagem código
df["CODIGO_MODELO_PRECO"] = pd.to_numeric(df["CODIGO_MODELO_PRECO"].astype(str).map(_strip_bom), errors="coerce").astype("Int64")
codigos_csv = set(df["CODIGO_MODELO_PRECO"].dropna().astype(int))
codigos_dat = set(u["NUM"] for u in usinas)

# === util para montar linhas únicas (dedupe por NUM, CVU_2CASAS, MES/ANO ini/fim) ===
def _add_unique_line(seen_keys: set, out_lines: list,
                     num: int, cvu: float,
                     mes_ini: int, ano_ini: int, mes_fim: int, ano_fim: int,
                     nome: str) -> bool:
    if None in (mes_ini, ano_ini, mes_fim, ano_fim):
        return False
    cvu_2 = float(f"{float(cvu):.2f}")  # normaliza para 2 casas para chave/arquivo
    key = (num, cvu_2, mes_ini, ano_ini, mes_fim, ano_fim)
    if key in seen_keys:
        return False
    seen_keys.add(key)
    nome_fmt = _upper_no_accent(nome).strip()
    linha = f"{num:5d}  {cvu_2:8.2f}  {mes_ini:2d} {ano_ini:4d}  {mes_fim:2d} {ano_fim:4d}  {nome_fmt}\n"
    out_lines.append(linha)
    return True

# === Geração do CLAST_MERCHANT_ATT.DAT ===
linhas_saida = cabecalho.copy()
seen = set()  # (NUM, CVU_2CASAS, MES_INI, ANO_INI, MES_FIM, ANO_FIM)

# 1) Para cada linha do CLAST.DAT:
#    - se houver merchant, escreve as linhas merchant;
#    - se não houver, preserva a linha original do CLAST.
for u in usinas:
    cod = u["NUM"]
    candidatos = df[df["CODIGO_MODELO_PRECO"] == cod].sort_values(["DATA_INICIO", "DATA_FIM"])

    if candidatos.empty:
        ok = _add_unique_line(
            seen, linhas_saida, cod, u["CUSTO_ANTIGO"],
            u["MES_INI"], u["ANO_INI"], u["MES_FIM"], u["ANO_FIM"],
            u["NOME"]
        )
        if not ok:
            print(f"⚠️ Dados incompletos ou duplicados no CLAST original para {cod} ({u['NOME']}) — linha ignorada.")
        continue

    # Há períodos merchant
    for _, row in candidatos.iterrows():
        ini = row["DATA_INICIO"]; fim = row["DATA_FIM"]
        if fim <= ini:
            print(f"⚠️ Término <= início para {cod}: {fim.date()} <= {ini.date()}")
            continue

        ini_final = max(mes_ref_dt, ini)
        if fim <= ini_final:
            print(f"⚠️ Término <= início (após MES_REFERENCIA) para {cod}: {fim.date()} <= {ini_final.date()}")
            continue

        custo = float(row["CVU_ESCOLHIDO"])
        nome_saida = str(row.get("EMPREENDIMENTO", u["NOME"])).strip() or u["NOME"]

        added = _add_unique_line(
            seen, linhas_saida, cod, custo,
            ini_final.month, ini_final.year, fim.month, fim.year,
            nome_saida
        )
        if added:
            print(f"✅ Merchant {cod} ({nome_saida}): CVU {custo:.2f} | {ini_final.date()} → {fim.date()}")
        else:
            print(f"⏭️ Merchant duplicado suprimido para {cod} ({nome_saida}) {custo:.2f} | "
                  f"{ini_final.date()} → {fim.date()}")

# 2) Códigos que estão no CSV mas não no CLAST.DAT (adiciona)
extra_codigos = sorted(codigos_csv - codigos_dat)
if extra_codigos:
    print(f"ℹ️ Adicionando {len(extra_codigos)} código(s) presente(s) só no CSV merchant.")
for cod in extra_codigos:
    candidatos = df[df["CODIGO_MODELO_PRECO"] == cod].sort_values(["DATA_INICIO", "DATA_FIM"])
    for _, row in candidatos.iterrows():
        ini = row["DATA_INICIO"]; fim = row["DATA_FIM"]
        if fim <= ini:
            print(f"⚠️ Término <= início (novo código {cod}): {fim.date()} <= {ini.date()}")
            continue

        ini_final = max(mes_ref_dt, ini)
        if fim <= ini_final:
            print(f"⚠️ Término <= início (após MES_REFERENCIA) para novo código {cod}: {fim.date()} <= {ini_final.date()}")
            continue

        custo = float(row["CVU_ESCOLHIDO"])
        nome_saida = str(row.get("EMPREENDIMENTO", "")).strip()

        added = _add_unique_line(
            seen, linhas_saida, cod, custo,
            ini_final.month, ini_final.year, fim.month, fim.year,
            nome_saida
        )
        if added:
            print(f"✅ Novo merchant {cod} ({nome_saida}): CVU {custo:.2f} | {ini_final.date()} → {fim.date()}")
        else:
            print(f"⏭️ Novo merchant duplicado suprimido {cod} ({nome_saida}) {custo:.2f} | "
                  f"{ini_final.date()} → {fim.date()}")

# === Escrever arquivo de saída ===
with open(arquivo_saida, "w", encoding="latin1") as out_file:
    out_file.writelines(linhas_saida)

print(f"\n✅ Arquivo gerado: {arquivo_saida} (MES_REFERENCIA = {mes_referencia_input})")
