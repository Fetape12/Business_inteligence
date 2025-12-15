# Script para comparar duas planilhas de carga mes a mes, usando apenas anos em
# comum entre os arquivos e separando por subsistema (SOURCE).
# Exemplo de uso:
#   python main.py --arquivo_a "C:\\...\\CargaMensal_PLAN20262030.xlsx" \
#       --arquivo_b "C:\\...\\CargaMensal_PMO-Dezembro2025.xlsx" \
#       --type MEDIUM --out "comparativo_PLAN_vs_PMO.xlsx"
# Flags de revisao sao opcionais; se omitidos, o script usa a REVISION mais
# recente do TYPE escolhido em cada arquivo.
# Requisitos: pip install pandas openpyxl

import argparse
from pathlib import Path
from typing import Optional
import pandas as pd

# Ajuste aqui para rodar direto no VSCode (sem terminal). Ao dar "Run"/"Play"
# o script usara estes caminhos se nenhum argumento for passado.
DEFAULT_CONFIG = {
    "arquivo_a": r"C:\Users\FelipeTartaroPereira\Documents\LIPE\CARGA_NW\CargaMensal_PLAN20262030.xlsx",
    "arquivo_b": r"C:\Users\FelipeTartaroPereira\Documents\LIPE\CARGA_NW\CargaMensal_PMO-Dezembro2025.xlsx",
    "rev_a": None,
    "rev_b": None,
    "sheet": "Sheet1",
    "type": "MEDIUM",
    "out": None,  # se None, gera nome automatico
    "tolerance": 1e-9,
}


def carregar_filtrar(path: Path, sheet: str, tipo: str, revision: Optional[str]):
    df = pd.read_excel(path, sheet_name=sheet)
    df["DATE"] = pd.to_datetime(df["DATE"], errors="coerce")
    df["REVISION"] = pd.to_datetime(df["REVISION"], errors="coerce")

    df = df[df["TYPE"] == tipo].copy()
    if df.empty:
        raise ValueError(f"Sem linhas TYPE={tipo} em {path}.")

    if revision:
        rev = pd.Timestamp(revision)
    else:
        # Escolhe a REVISION com maior cobertura (mais linhas)
        counts = df["REVISION"].value_counts()
        if counts.empty:
            raise ValueError(f"REVISION vazia em {path} para TYPE={tipo}.")
        rev = counts.idxmax()

    if not (df["REVISION"] == rev).any():
        raise ValueError(f"REVISION {rev.date()} nao encontrada em {path} para TYPE={tipo}.")

    df = df[df["REVISION"] == rev].copy()
    return df, rev


def run_compare(cfg: dict):
    path_a = Path(cfg["arquivo_a"])
    path_b = Path(cfg["arquivo_b"])

    out_base = (
        Path(cfg["out"])
        if cfg.get("out")
        else Path.cwd() / f"comparativo_{cfg['type']}_{path_a.stem}_vs_{path_b.stem}.xlsx"
    )
    # Evita erro de permissao se o arquivo estiver aberto: cria sufixos _1, _2, ...
    out_path = out_base
    if out_path.exists():
        for i in range(1, 50):
            candidate = out_base.with_name(f"{out_base.stem}_{i}{out_base.suffix}")
            if not candidate.exists():
                out_path = candidate
                break

    df_a, rev_a = carregar_filtrar(path_a, cfg["sheet"], cfg["type"], cfg["rev_a"])
    df_b, rev_b = carregar_filtrar(path_b, cfg["sheet"], cfg["type"], cfg["rev_b"])

    # Considera apenas anos em comum entre as duas planilhas
    years_a = set(df_a["DATE"].dt.year.dropna())
    years_b = set(df_b["DATE"].dt.year.dropna())
    common_years = sorted(years_a & years_b)
    if not common_years:
        with pd.ExcelWriter(out_path, engine="openpyxl") as writer:
            pd.DataFrame({"INFO": ["Sem anos em comum entre os arquivos fornecidos."]}).to_excel(
                writer, index=False, sheet_name="comparativo"
            )
        print(f"Nenhum ano em comum. Arquivo informativo criado: {out_path}")
        return

    df_a = df_a[df_a["DATE"].dt.year.isin(common_years)].copy()
    df_b = df_b[df_b["DATE"].dt.year.isin(common_years)].copy()

    # Chaves: mes/ano por subsistema (ignora GAUGE para garantir cobertura total por SOURCE)
    key_cols = ["DATE", "SOURCE"]
    if not all(c in df_a.columns for c in key_cols) or not all(c in df_b.columns for c in key_cols):
        raise ValueError("Colunas DATE e SOURCE precisam existir em ambos os arquivos.")

    # Converte campos numericos que eventualmente estejam como texto
    for df in (df_a, df_b):
        for c in df.columns:
            if c in key_cols or c in ["WEEK", "TYPE", "REVISION", "GAUGE"]:
                continue
            if not pd.api.types.is_numeric_dtype(df[c]):
                df[c] = pd.to_numeric(df[c], errors="coerce")

    # Agrega por DATA e SUBSISTEMA (soma as colunas numericas)
    agg_cols = [c for c in df_a.columns if c not in key_cols + ["WEEK", "TYPE", "REVISION", "GAUGE"]]
    df_a_group = df_a.groupby(key_cols)[agg_cols].sum(min_count=1)
    agg_cols_b = [c for c in df_b.columns if c not in key_cols + ["WEEK", "TYPE", "REVISION", "GAUGE"]]
    df_b_group = df_b.groupby(key_cols)[agg_cols_b].sum(min_count=1)

    common_cols = [c for c in df_a_group.columns if c in df_b_group.columns]
    value_cols = common_cols

    a_idx = df_a_group
    b_idx = df_b_group

    joined = a_idx[value_cols].join(b_idx[value_cols], how="inner", lsuffix="_a", rsuffix="_b")

    if joined.empty:
        with pd.ExcelWriter(out_path, engine="openpyxl") as writer:
            pd.DataFrame({"INFO": ["Nenhuma chave comum entre as duas planilhas nas revisoes fornecidas."]}).to_excel(
                writer, index=False, sheet_name="comparativo"
            )
        print(f"Sem chaves comuns. Arquivo informativo criado: {out_path}")
        return

    # Diferencas (b - a)
    diffs = {}
    for col in value_cols:
        diffs[col] = joined[f"{col}_b"] - joined[f"{col}_a"]
    diff_df = pd.DataFrame(diffs, index=joined.index)

    # Tabela completa: todas as datas/anos em comum
    final_all = joined.copy()
    for col in value_cols:
        final_all[f"{col}_diff"] = final_all[f"{col}_b"] - final_all[f"{col}_a"]
    final_all = final_all.reset_index()
    sort_cols = [c for c in ["DATE", "SOURCE", "GAUGE"] if c in final_all.columns]
    if sort_cols:
        final_all = final_all.sort_values(sort_cols)

    # Somente mudancas acima da tolerancia
    changed_mask = diff_df.abs().gt(cfg["tolerance"]).any(axis=1)
    final_changes = final_all.loc[changed_mask.values].copy()

    with pd.ExcelWriter(out_path, engine="openpyxl") as writer:
        meta = pd.DataFrame({
            "ARQUIVO": ["A", "B"],
            "CAMINHO": [str(path_a), str(path_b)],
            "REVISION": [rev_a.date(), rev_b.date()],
            "TYPE": [cfg["type"], cfg["type"]],
            "ANOS_COMPARADOS": [", ".join(map(str, common_years))] * 2,
            "LABEL": ["arquivo_a", "arquivo_b"],
        })
        meta.to_excel(writer, index=False, sheet_name="revisions")
        final_all.to_excel(writer, index=False, sheet_name="comparativo")
        if not final_changes.empty:
            final_changes.to_excel(writer, index=False, sheet_name="mudancas")

    print(f"Comparativo salvo em: {out_path}")
    print(f"Linhas comparadas (anos em comum): {len(final_all)}")
    print(f"Linhas com mudancas: {len(final_changes)}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--arquivo_a", help="Primeira planilha (ex: PLAN)", required=False)
    ap.add_argument("--arquivo_set", dest="arquivo_a", help=argparse.SUPPRESS)  # compat
    ap.add_argument("--rev_a", help="REVISION da planilha A (YYYY-MM-DD). Se vazio, usa a mais recente.", required=False)
    ap.add_argument("--rev_set", dest="rev_a", help=argparse.SUPPRESS)  # compat

    ap.add_argument("--arquivo_b", help="Segunda planilha (ex: PMO)", required=False)
    ap.add_argument("--arquivo_out", dest="arquivo_b", help=argparse.SUPPRESS)  # compat
    ap.add_argument("--rev_b", help="REVISION da planilha B (YYYY-MM-DD). Se vazio, usa a mais recente.", required=False)
    ap.add_argument("--rev_out", dest="rev_b", help=argparse.SUPPRESS)  # compat

    ap.add_argument("--sheet", default=None)
    ap.add_argument("--type", default=None)
    ap.add_argument("--out", default=None, help="Caminho do Excel de saida")
    ap.add_argument("--tolerance", type=float, default=None, help="Tolerancia absoluta para considerar diferenca")
    args = ap.parse_args()

    # Monta config final: CLI sobrescreve DEFAULT_CONFIG; se rodar sem args no VSCode,
    # cai direto nos defaults declarados no topo.
    cfg = DEFAULT_CONFIG.copy()
    if args.arquivo_a:
        cfg["arquivo_a"] = args.arquivo_a
    if args.arquivo_b:
        cfg["arquivo_b"] = args.arquivo_b
    if args.rev_a is not None:
        cfg["rev_a"] = args.rev_a
    if args.rev_b is not None:
        cfg["rev_b"] = args.rev_b
    if args.sheet:
        cfg["sheet"] = args.sheet
    if args.type:
        cfg["type"] = args.type
    if args.out is not None:
        cfg["out"] = args.out
    if args.tolerance is not None:
        cfg["tolerance"] = args.tolerance

    if not cfg["arquivo_a"] or not cfg["arquivo_b"]:
        ap.error("Informe --arquivo_a e --arquivo_b (ou ajuste DEFAULT_CONFIG no topo).")

    run_compare(cfg)


if __name__ == "__main__":
    main()
