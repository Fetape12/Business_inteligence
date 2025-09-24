import os
import re
import math
import pandas as pd
from typing import Tuple, Optional, List, Dict

# ====== CAMINHOS ======
CSV_2024 = r"C:\Users\FelipeTartaroPereira\Documents\LIPE\API_CCEE\disponibilidade_leilao_gf_geracao_2024.csv"
CSV_2025 = r"C:\Users\FelipeTartaroPereira\Documents\LIPE\API_CCEE\disponibilidade_leilao_gf_geracao_2025.csv"
MAPA_XLSX = r"C:\Users\FelipeTartaroPereira\Documents\LIPE\API_CCEE\PCHs_Grupos_att.xlsx"
SAIDA_XLSX = os.path.join(os.path.dirname(CSV_2025), "PCH_ACR_ACL_percentuais.xlsx")

# ====== CONFIG MAPA (colunas exatas no mapeamento) ======
COL_CEG_MAP   = "CodCEG"
COL_NOME_MAP  = "NomEmpreendimento"
COL_GRUPO_MAP = "Grupo Economico"   # ajuste se no arquivo estiver "Grupo Econômico"

# ====== HELPERS ======
def read_csv_auto(path: str) -> pd.DataFrame:
    last_err = None
    for enc in ("latin1", "utf-8", "cp1252"):
        for sep in (";", ","):
            try:
                df = pd.read_csv(path, sep=sep, encoding=enc)
                if df.shape[1] > 1:
                    return df
            except Exception as e:
                last_err = e
    raise last_err if last_err else RuntimeError(f"Falha ao ler CSV: {path}")

PROD_RE = re.compile(r"^\s*(20\d{2})\s*[-_/]\s*(\d{2})\s*$")

def parse_produto(prod: str) -> Tuple[Optional[int], Optional[int]]:
    """Produto 'YYYY-XX' → (ano_inicio, duracao_anos)."""
    if not isinstance(prod, str):
        return None, None
    m = PROD_RE.match(prod.strip())
    if not m:
        return None, None
    return int(m.group(1)), int(m.group(2))

def to_num(s: pd.Series) -> pd.Series:
    return pd.to_numeric(s, errors="coerce")

def pick_if_exists(df: pd.DataFrame, candidates: List[str]) -> Optional[str]:
    norm = {c.lower(): c for c in df.columns}
    for cand in candidates:
        c = norm.get(cand.lower())
        if c:
            return c
    # tentativa por "contém"
    for c in df.columns:
        cl = c.lower()
        for cand in candidates:
            if cand.lower() in cl:
                return c
    return None

# >>>>>> NOVO: normalizador de CEG para join (remove zero do sufixo final -X.0Y → -X.Y)
CEG_TAIL_RE = re.compile(r"^(.*-)(\d+)\.(\d+)$")
def norm_ceg_for_join(value: object) -> str:
    s = str(value).strip().upper()
    m = CEG_TAIL_RE.match(s)
    if m:
        head, a, b = m.group(1), m.group(2), m.group(3)
        try:
            a_int = int(a)   # remove zeros à esquerda de X (se houver)
            b_int = int(b)   # remove zero à esquerda de Y (ex.: 01 -> 1)
            s = f"{head}{a_int}.{b_int}"
        except Exception:
            pass
    return s

def carregar_mapa_pch(path: str) -> pd.DataFrame:
    if not os.path.exists(path):
        raise FileNotFoundError(f"Arquivo de mapeamento não encontrado: {path}")
    mapa = pd.read_excel(path)
    req = [COL_CEG_MAP, COL_NOME_MAP, COL_GRUPO_MAP]
    miss = [c for c in req if c not in mapa.columns]
    if miss:
        raise RuntimeError(f"Colunas do mapa ausentes: {miss}\nColunas disponíveis no mapa: {list(mapa.columns)}")
    # normalizar chaves para casar com CEG dos CSVs (inclui ajuste -X.0Y -> -X.Y)
    mapa["_CEG_KEY"] = mapa[COL_CEG_MAP].map(norm_ceg_for_join)
    mapa = mapa.rename(columns={
        COL_NOME_MAP: "NomEmpreendimento",
        COL_GRUPO_MAP: "Grupo_Economico"
    })
    return mapa[["_CEG_KEY", "NomEmpreendimento", "Grupo_Economico"]].drop_duplicates()

# ====== PIPELINE ======
def main():
    # 1) ler CSVs e unir
    df24 = read_csv_auto(CSV_2024)
    df25 = read_csv_auto(CSV_2025)
    df = pd.concat([df24, df25], ignore_index=True)

    # 2) checar colunas necessárias (nomes EXATOS)
    required = ["CEG", "PRODUTO", "GARANTIA_FISICA", "GARANTIA_FISICA_COMPROMETIDA"]
    missing = [c for c in required if c not in df.columns]
    if missing:
        raise RuntimeError(f"Colunas obrigatórias ausentes: {missing}\nColunas disponíveis: {list(df.columns)}")

    # 2.1) colunas opcionais para reforçar detecção de PCH
    col_sigla = pick_if_exists(df, ["SIGLA PARCELA - USINA", "SIGLA_USINA", "SIGLA USINA", "PARCELA", "USINA"])
    col_fonte = pick_if_exists(df, ["FONTE ENERGIA PRIMÁRIA", "FONTE ENERGIA PRIMARIA", "FONTE"])

    # 3) filtrar PCH
    is_pch = df["CEG"].astype(str).str.contains("PCH", case=False, na=False)
    if col_sigla:
        is_pch = is_pch | df[col_sigla].astype(str).str.contains("PCH", case=False, na=False)
    if col_fonte:
        is_pch = is_pch | df[col_fonte].astype(str).str.contains("PCH", case=False, na=False)
    df_pch = df[is_pch].copy()
    if df_pch.empty:
        raise RuntimeError("Nenhuma linha PCH encontrada (CEG/SIGLA/FONTE não contém 'PCH').")

    # 4) normalizar números
    df_pch["GF_total"] = to_num(df_pch["GARANTIA_FISICA"])
    df_pch["GF_comp"]  = to_num(df_pch["GARANTIA_FISICA_COMPROMETIDA"]).fillna(0.0)

    # 5) parse de Produto → vigência
    df_pch["ano_inicio"], df_pch["dur_anos"] = zip(*df_pch["PRODUTO"].map(parse_produto))
    df_pch["ano_fim"] = df_pch.apply(
        lambda r: (int(r["ano_inicio"]) + int(r["dur_anos"]) - 1)
        if pd.notna(r["ano_inicio"]) and pd.notna(r["dur_anos"]) else pd.NA, axis=1
    )
    df_pch["parse_ok"] = df_pch["ano_inicio"].notna() & df_pch["ano_fim"].notna()

    # 6) consolidar por (CEG, PRODUTO) → evita duplicidade mensal
    base = (df_pch.groupby(["CEG", "PRODUTO", "ano_inicio", "ano_fim", "parse_ok"], dropna=False)
                  .agg(GF_comp_prod=("GF_comp", "max"),
                       GF_total_ref=("GF_total", "max"))
                  .reset_index())

    # 7) GF total por CEG
    gf_total_por_ceg = (base.groupby("CEG")["GF_total_ref"].max().rename("GF_total").to_dict())

    # 8) construir painel anual e depois limpar anos <= 2024
    registros: List[Dict] = []
    for ceg, g in base.groupby("CEG"):
        g_ok = g[g["parse_ok"]]
        anos = []
        for _, row in g_ok.iterrows():
            anos.extend(range(int(row["ano_inicio"]), int(row["ano_fim"]) + 1))
        anos = sorted(set(anos))
        if not anos:
            continue

        gf_total = float(gf_total_por_ceg.get(ceg, float("nan")))
        for ano in anos:
            if ano <= 2024:
                continue  # limpar anos de 2024 para trás
            ativos = g_ok[(g_ok["ano_inicio"] <= ano) & (g_ok["ano_fim"] >= ano)]
            gf_acr_ano = float(ativos["GF_comp_prod"].sum()) if not ativos.empty else 0.0

            if math.isnan(gf_total) or gf_total <= 0:
                perc_acr = float("nan")
                perc_acl = float("nan")
            else:
                perc_acr = min(1.0, gf_acr_ano / gf_total)
                perc_acl = 1.0 - perc_acr

            registros.append({
                "CEG": ceg,
                "Ano": int(ano),
                "GF_total_MWm": gf_total,
                "GF_ACR_ano_MWm": gf_acr_ano,
                "Perc_ACR_ano": perc_acr,
                "Perc_ACL_ano": perc_acl
            })

    painel = pd.DataFrame(registros).sort_values(["CEG", "Ano"]).reset_index(drop=True)

    # 9) mapeamento nome/grupo e merge (com normalização -X.0Y → -X.Y)
    mapa = carregar_mapa_pch(MAPA_XLSX)

    painel["_CEG_KEY"] = painel["CEG"].map(norm_ceg_for_join)
    base["_CEG_KEY"]   = base["CEG"].map(norm_ceg_for_join)

    painel = painel.merge(mapa, on="_CEG_KEY", how="left").drop(columns=["_CEG_KEY"])
    base   = base.merge(mapa, on="_CEG_KEY", how="left").drop(columns=["_CEG_KEY"])

    # 10) salvar Excel (com nome/grupo)
    contratos_base = (base.copy()
        .rename(columns={
            "GF_comp_prod": "GF_ACR_usada_MWm",
            "GF_total_ref": "GF_total_observada_MWm"
        })
        .loc[:, ["CEG","NomEmpreendimento","Grupo_Economico","PRODUTO","ano_inicio","ano_fim",
                 "GF_ACR_usada_MWm","GF_total_observada_MWm","parse_ok"]]
        .sort_values(["CEG","PRODUTO","ano_inicio"])
        .reset_index(drop=True))

    painel_out = (painel.loc[:, ["CEG","NomEmpreendimento","Grupo_Economico","Ano",
                                 "GF_total_MWm","GF_ACR_ano_MWm","Perc_ACR_ano","Perc_ACL_ano"]]
                        .sort_values(["CEG","Ano"])
                        .reset_index(drop=True))

    with pd.ExcelWriter(SAIDA_XLSX, engine="xlsxwriter") as xw:
        painel_out.to_excel(xw, sheet_name="Percentual_ACR_por_Ano", index=False)
        contratos_base.to_excel(xw, sheet_name="Contratos_base", index=False)

    # 11) métricas/diagnóstico
    df_pch_detectadas = df[ df["CEG"].astype(str).str.contains("PCH", case=False, na=False) |
                            (df[col_sigla].astype(str).str.contains("PCH", case=False, na=False) if col_sigla else False) |
                            (df[col_fonte].astype(str).str.contains("PCH", case=False, na=False) if col_fonte else False) ]
    pchs_detectadas = df_pch_detectadas["CEG"].dropna().astype(str).str.strip().nunique()

    pchs_computadas = painel_out["CEG"].dropna().astype(str).str.strip().nunique() if not painel_out.empty else 0
    nao_computadas = sorted(
        set(df_pch_detectadas["CEG"].dropna().astype(str).str.strip().unique()) -
        set(painel_out["CEG"].dropna().astype(str).str.strip().unique() if not painel_out.empty else [])
    )

    print(f"OK! Gerado: {SAIDA_XLSX}")
    print(f"PCHs detectadas nos CSVs: {pchs_detectadas}")
    print(f"PCHs computadas (com Produto parseado) [Anos >= 2025]: {pchs_computadas}")
    if nao_computadas:
        print(f"PCHs NÃO computadas (Produto não parseável ou sem anos >= 2025): {len(nao_computadas)}")
        print("Exemplos:", nao_computadas[:10])
    print(f"Linhas anuais no painel (anos >= 2025): {len(painel_out)}")
    print(f"PCHs diferentes listadas (computadas): {pchs_computadas}")

if __name__ == "__main__":
    main()
