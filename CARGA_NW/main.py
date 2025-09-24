# comparar_revisions_duas_planilhas.py
# Uso:
#   python comparar_revisions_duas_planilhas.py \
#       --arquivo_set "C:\caminho\CargaMensal_PMO-Setembro2025.xlsx" --rev_set 2025-08-25 \
#       --arquivo_out "C:\caminho\CargaMensal_PMO-Outubro2025.xlsx"  --rev_out 2025-09-22 \
#       --sheet "Sheet1" --type MEDIUM --out "comparativo_MEDIUM_Set_vs_Out.xlsx"
#
# O script:
# - Filtra TYPE=MEDIUM
# - Seleciona as revisões especificadas (uma por arquivo)
# - Faz inner join por DATE (+ SOURCE e GAUGE se existirem)
# - Gera colunas *_set, *_out e *_diff (out - set) para cada métrica numérica
# - Escreve apenas as linhas que mudaram (acima da tolerância)
#
# Requisitos:
#   pip install pandas openpyxl

import argparse
from pathlib import Path
import pandas as pd

def carregar_filtrar(path, sheet, tipo, revision):
    df = pd.read_excel(path, sheet_name=sheet)
    # Normaliza datas
    df["DATE"] = pd.to_datetime(df["DATE"], errors="coerce")
    df["REVISION"] = pd.to_datetime(df["REVISION"], errors="coerce")
    # Filtra TYPE
    df = df[df["TYPE"] == tipo].copy()
    if df.empty:
        raise ValueError(f"Sem linhas TYPE={tipo} em {path}")
    # Filtra REVISION específica
    rev = pd.Timestamp(revision)
    if not (df["REVISION"] == rev).any():
        raise ValueError(f"REVISION {revision} não encontrada em {path} para TYPE={tipo}.")
    df = df[df["REVISION"] == rev].copy()
    return df

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--arquivo_set", required=True)
    ap.add_argument("--rev_set", required=True, help="REVISION do arquivo de Setembro (ex: 2025-08-25)")
    ap.add_argument("--arquivo_out", required=True)
    ap.add_argument("--rev_out", required=True, help="REVISION do arquivo de Outubro (ex: 2025-09-22)")
    ap.add_argument("--sheet", default="Sheet1")
    ap.add_argument("--type", default="MEDIUM")
    ap.add_argument("--out", default=None)
    ap.add_argument("--tolerance", type=float, default=1e-9)
    args = ap.parse_args()

    path_set = Path(args.arquivo_set)
    path_out = Path(args.arquivo_out)
    out_path = Path(args.out) if args.out else Path.cwd() / "comparativo_MEDIUM_Set_vs_Out.xlsx"

    df_set = carregar_filtrar(path_set, args.sheet, args.type, args.rev_set)
    df_out = carregar_filtrar(path_out, args.sheet, args.type, args.rev_out)

    # Chaves
    key_cols = ["DATE"]
    for c in ["SOURCE", "GAUGE"]:
        if c in df_set.columns and c in df_out.columns:
            key_cols.append(c)

    # Colunas numéricas para comparar
    skip_cols = set(key_cols + ["WEEK", "TYPE", "REVISION"])
    common_cols = [c for c in df_set.columns if c in df_out.columns]
    value_cols = [c for c in common_cols if c not in skip_cols]

    # Converter possíveis textos para numérico
    for df in (df_set, df_out):
        for c in value_cols:
            if not pd.api.types.is_numeric_dtype(df[c]):
                df[c] = pd.to_numeric(df[c], errors="coerce")

    set_idx = df_set.set_index(key_cols)
    out_idx = df_out.set_index(key_cols)

    joined = set_idx[value_cols].join(out_idx[value_cols], how="inner", lsuffix="_set", rsuffix="_out")

    if joined.empty:
        with pd.ExcelWriter(out_path, engine="openpyxl") as writer:
            pd.DataFrame({"INFO": ["Nenhuma chave comum entre as duas planilhas nas revisões fornecidas."]}).to_excel(
                writer, index=False, sheet_name="comparativo"
            )
        print(f"Sem chaves comuns. Arquivo informativo criado: {out_path}")
        return

    # Diferenças (out - set)
    diffs = {}
    for col in value_cols:
        diffs[col] = joined[f"{col}_out"] - joined[f"{col}_set"]
    diff_df = pd.DataFrame(diffs, index=joined.index)

    changed_mask = diff_df.abs().gt(args.tolerance).any(axis=1)
    changed = joined.loc[changed_mask].copy()

    if changed.empty:
        with pd.ExcelWriter(out_path, engine="openpyxl") as writer:
            pd.DataFrame({"INFO": [f"Sem mudanças entre {args.rev_set} (Set) e {args.rev_out} (Out) para TYPE={args.type}."]}).to_excel(
                writer, index=False, sheet_name="comparativo"
            )
        print(f"Sem mudanças. Arquivo informativo criado: {out_path}")
        return

    final = changed.reset_index()
    for col in value_cols:
        final[f"{col}_diff"] = final[f"{col}_out"] - final[f"{col}_set"]

    sort_cols = [c for c in ["DATE", "SOURCE", "GAUGE"] if c in final.columns]
    if sort_cols:
        final = final.sort_values(sort_cols)

    with pd.ExcelWriter(out_path, engine="openpyxl") as writer:
        meta = pd.DataFrame({
            "ARQUIVO": ["Setembro", "Outubro"],
            "REVISION": [pd.Timestamp(args.rev_set).date(), pd.Timestamp(args.rev_out).date()],
            "LABEL": ["mais recente no Set", "mais recente no Out"]
        })
        meta.to_excel(writer, index=False, sheet_name="revisions")
        final.to_excel(writer, index=False, sheet_name="comparativo")

    print(f"Comparativo salvo em: {out_path}")
    print(f"Linhas com mudanças: {len(final)}")

if __name__ == "__main__":
    main()
