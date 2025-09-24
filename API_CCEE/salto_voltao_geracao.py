import os
import re
import logging
import unicodedata
import pandas as pd
from typing import List, Dict, Optional

# --------------- CONFIGURAÇÕES ----------------
BASE_DIR = r"C:\Users\FelipeTartaroPereira\Documents\LIPE\API_CCEE\geracao_horaria"
SIGLA_ALVO = "SALTO VOLTAO"  # filtro exato (com normalização sem acento/caixa)
ARQ_PADRAO = r"geracao_horaria_usina_\d{6}\.csv\.gz"  # YYYYMM
OUT_XLSX = None  # se None, será montado automaticamente com min/max YYYYMM

# Lista "canônica" das colunas desejadas (como você forneceu)
COLS_ALVO = [
    "MES_REFERENCIA","DATA","PERIODO_COMERCIALIZACAO","CODIGO_PARCELA_USINA","SIGLA_USINA","FONTE_PRIMARIA",
    "SUBMERCADO","TIPO_USINA","GERACAO_CENTRO_GRAVIDADE","FATOR_PERDA_INTERNA","FATOR_RATEIO_PERDA_GERACAO",
    "GERACAO_SEGURANCA_ENERGETICA","GERACAO_RESTRICAO_OPERATIVA_CONST_ON",
    "ENERGIA_AJUSTADA_ENCARGO_RESTRICAO_OPERATIVA","INDISPONIBILIDADE_UTE_ORDEM_MERITO_ECONOMICO",
    "CUSTO_DECLARADO_PARCELA_USINA","FATOR_DESLOCAMENTO_HIDRAULICO","GERACAO_VERIFICADA_ONS",
    "DISPONIBILIDADE_VERIFICADA_UG","GERACAO_INFLEXIVEL","GERACAO_SUBSTITUTA_COMPENSACAO_INDISPONIBILIDADE",
    "DESPACHO_RESTRICAO_ENERGETICA_EX_ANTE","DESPACHO_PAGAMENTO_ENCARGO_RESTRICAO_OPERACAO",
    "GERACAO_FORA_ORDEM_MERITO","DESPACHO_ORDEM_MERITO_DECK_ONS","DESPACHO_ORDEM_MERITO_PRECO",
    "DESPACHO_ORDEM_MERITO","GERACAO_RESERVA_POTENCIA","PRECO_ENCARGO_RESERVA_POTENCIA",
    "GERACAO_UNIT_COMMITMENT","GERACAO_FINAL_ORDEM_MERITO","DESLOCAMENTO_HIDRAULICO_ENERGETICO_PRELIMINAR",
    "GARANTIA_FISICA_AJUSTADA_FATOR_DISPONIBILIDADE","GARANTIA_FISICA_RRH_MODULADA_AJUSTADA_2",
    "GARANTIA_FISICA_RRH_MODULADA_AJUSTADA_3","FATOR_RISCO_HIDROLOGICO",
]

LOGLEVEL = logging.INFO
logging.basicConfig(level=LOGLEVEL, format="%(levelname)s: %(message)s")

# --------------- HELPERS ----------------
def norm_text(s: object) -> str:
    """Remove acentos, normaliza espaços e caixa."""
    t = str(s or "").strip()
    t = unicodedata.normalize("NFKD", t)
    t = "".join(ch for ch in t if not unicodedata.combining(ch))
    t = re.sub(r"\s+", " ", t).upper()
    return t

def norm_colname(c: str) -> str:
    """Normaliza cabeçalho de coluna: remove acentos, troca não-alfa-num por underscore e comprime."""
    t = unicodedata.normalize("NFKD", c)
    t = "".join(ch for ch in t if not unicodedata.combining(ch))
    t = re.sub(r"[^A-Za-z0-9]+", "_", t).strip("_").upper()
    # alguns aliases clássicos:
    # (ex.: 'FONTE_ENERGIA_PRIMARIA' -> 'FONTE_PRIMARIA', 'MÊS_REFERÊNCIA' -> 'MES_REFERENCIA')
    t = t.replace("FONTE_ENERGIA_PRIMARIA", "FONTE_PRIMARIA")
    t = t.replace("MES_REFERENCIA", "MES_REFERENCIA")
    return t

def map_columns(df: pd.DataFrame, cols_alvo: List[str]) -> Dict[str, Optional[str]]:
    """Cria um mapa {col_canonica -> col_atual_ou_None} baseado em normalização do header."""
    norm_map = {norm_colname(c): c for c in df.columns}
    mapping = {}
    for canon in cols_alvo + ["SIGLA_USINA"]:  # garante que SIGLA_USINA entre para o filtro
        norm_c = norm_colname(canon)
        mapping[canon] = norm_map.get(norm_c)  # None se não achou
        # tentativas leves de alias:
        if mapping[canon] is None:
            # SIGLA_USINA costuma aparecer como "SIGLA PARCELA - USINA"
            if canon == "SIGLA_USINA":
                for k, v in norm_map.items():
                    if "SIGLA" in k and "USINA" in k:
                        mapping[canon] = v
                        break
    return mapping

def read_csv_gz_auto(path: str) -> pd.DataFrame:
    """Tenta ler csv.gz com ; ou , e encodings comuns."""
    last_err = None
    for enc in ("latin1", "utf-8", "cp1252"):
        for sep in (";", ","):
            try:
                df = pd.read_csv(path, compression="gzip", sep=sep, encoding=enc, low_memory=False)
                if df.shape[1] > 1:
                    return df
            except Exception as e:
                last_err = e
    raise last_err if last_err else RuntimeError(f"Falha ao ler: {path}")

def yyyymm_from_filename(fn: str) -> Optional[str]:
    m = re.search(r"(\d{6})", fn)
    return m.group(1) if m else None

# --------------- MAIN ----------------
def main():
    if not os.path.isdir(BASE_DIR):
        raise FileNotFoundError(f"Diretório não existe: {BASE_DIR}")

    files = [f for f in os.listdir(BASE_DIR) if re.fullmatch(ARQ_PADRAO, f)]
    files.sort()
    if not files:
        logging.warning("Nenhum arquivo .csv.gz encontrado com padrão %s", ARQ_PADRAO)

    registros = []
    log_rows = []

    alvo_norm = norm_text(SIGLA_ALVO)

    for i, fname in enumerate(files, 1):
        path = os.path.join(BASE_DIR, fname)
        ym = yyyymm_from_filename(fname) or "YYYYMM"
        logging.info("[%d/%d] Lendo %s ...", i, len(files), fname)
        try:
            df = read_csv_gz_auto(path)
        except Exception as e:
            logging.warning("  ! Falha ao ler %s: %s", fname, e)
            continue

        logging.info("  - linhas=%s  colunas=%s", len(df), len(df.columns))
        colmap = map_columns(df, COLS_ALVO)

        # coluna SIGLA_USINA (ou alias) para filtrar
        col_sigla = colmap.get("SIGLA_USINA")
        if not col_sigla or col_sigla not in df.columns:
            logging.info("  - coluna SIGLA_USINA (ou alias) não encontrada; pulando arquivo.")
            log_rows.append({"arquivo": fname, "YYYYMM": ym, "linhas_total": len(df), "linhas_salto_voltao": 0, "obs": "sem SIGLA_USINA"})
            continue

        # filtro SALTO VOLTAO (normalizado)
        mask = df[col_sigla].map(norm_text) == alvo_norm
        dff = df[mask].copy()
        logging.info("  -> linhas SALTO VOLTAO: %s", len(dff))

        if dff.empty:
            log_rows.append({"arquivo": fname, "YYYYMM": ym, "linhas_total": len(df), "linhas_salto_voltao": 0, "obs": ""})
            continue

        # garante todas as colunas solicitadas (adiciona vazias se faltar)
        out_cols = []
        for c in COLS_ALVO:
            src = colmap.get(c)
            if src and src in dff.columns:
                out_cols.append(src)
            else:
                # cria coluna vazia
                dff[c] = pd.NA
                out_cols.append(c)

        # seleciona e padroniza nomes das colunas de saída (renomeando para canônico)
        dff_out = dff[out_cols].copy()
        rename_map = {}
        for c in COLS_ALVO:
            src = colmap.get(c)
            if src and src in dff_out.columns and src != c:
                rename_map[src] = c
        if rename_map:
            dff_out = dff_out.rename(columns=rename_map)

        # adiciona metadados úteis
        dff_out.insert(0, "YYYYMM_ARQUIVO", ym)
        dff_out.insert(1, "ARQUIVO_ORIGEM", fname)

        registros.append(dff_out)
        log_rows.append({"arquivo": fname, "YYYYMM": ym, "linhas_total": len(df), "linhas_salto_voltao": len(dff_out), "obs": ""})

    if not registros:
        logging.warning("Nenhum registro de SALTO VOLTAO encontrado.")
        return

    df_all = pd.concat(registros, ignore_index=True)
    # ordena por mês, data (se existir) e período
    order_cols = [c for c in ["YYYYMM_ARQUIVO", "DATA", "PERIODO_COMERCIALIZACAO"] if c in df_all.columns]
    if order_cols:
        df_all = df_all.sort_values(order_cols).reset_index(drop=True)

    # monta nome do arquivo de saída
    yy = sorted({r["YYYYMM"] for r in log_rows if r["YYYYMM"] != "YYYYMM"})
    if yy:
        out_xlsx = OUT_XLSX or os.path.join(
            BASE_DIR,
            f"SALTO_VOLTAO_geracao_horaria_{yy[0]}_{yy[-1]}.xlsx"
        )
    else:
        out_xlsx = OUT_XLSX or os.path.join(BASE_DIR, "SALTO_VOLTAO_geracao_horaria.xlsx")

    # salva
    with pd.ExcelWriter(out_xlsx, engine="xlsxwriter") as xw:
        df_all.to_excel(xw, sheet_name="Geracao_Horaria", index=False)
        pd.DataFrame(log_rows).to_excel(xw, sheet_name="Arquivos_Processados", index=False)

    logging.info("Consolidado salvo em: %s", out_xlsx)
    print(f"OK! Linhas consolidadas: {len(df_all)}  |  Arquivo: {out_xlsx}")

if __name__ == "__main__":
    main()
