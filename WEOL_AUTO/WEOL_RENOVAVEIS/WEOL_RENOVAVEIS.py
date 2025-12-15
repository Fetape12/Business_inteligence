# -*- coding: utf-8 -*-
"""
Atualiza renovaveis.csv com WEOL por patamar/submercado para todos os
períodos que couberem no horizonte de previsão do WEOL.

Regras principais:
- Lê renovaveis.csv da pasta "in".
- Copia o arquivo para a pasta "out" e só atualiza o renovaveis.csv da pasta "out".
- Atualiza APENAS até PerFin-1 (último período global é preservado).
- SOMENTE edita linhas em que CodPEE ∈ {2, 3, 4} (SUL, NE, N).
  * Nunca edita CodPEE 1 (SECO) nem 11,12,13,14 (fotovoltaica).
- Usa WEOL (urca.weol) da data_publicacao = hoje-1.
- Mantém apenas datas_previsao futuras em relação à próxima sexta operativa.
- Mapeia datas_previsao ordenadas -> períodos alvo (PerIni == PerFin).
- Para cada Per alvo:
    - Agrega WEOL por (submercado, patamar).
    - Atualiza TODAS as linhas PEE-GER-PER-PAT-CEN com CodPEE ∈ {2,3,4},
      replicando o MESMO valor para todos os cenários (Cen) daquele CodPEE/patamar.
- Linhas editadas permanecem na MESMA POSIÇÃO no arquivo.
- Se não houver nenhuma linha editável em um Per, criamos novas linhas ao final.
- Faz backup .bak do arquivo de saída antes de sobrescrever.
"""

from __future__ import annotations

import os
import re
import shutil
from datetime import datetime, timedelta
from typing import Dict, List, Tuple, Optional

import chardet
import pandas as pd
from sqlalchemy import create_engine, text

import config  # usa config.CONNECTION_STRING_URCA


# =========================
# CONFIGURAÇÃO
# =========================

# Arquivo de ENTRADA (não é modificado)
ARQ_RENOV_IN = r"C:\Users\FelipeTartaroPereira\Documents\LIPE\WEOL_AUTO\in\renovaveis.csv"

# Pasta e arquivo de SAÍDA (este será atualizado)
OUT_DIR = r"C:\Users\FelipeTartaroPereira\Documents\LIPE\WEOL_AUTO\out"
os.makedirs(OUT_DIR, exist_ok=True)
ARQ_RENOV_OUT = os.path.join(OUT_DIR, "renovaveis.csv")

BACKUP = True

CONNECTION_STRING_URCA = config.CONNECTION_STRING_URCA

# Nomes de colunas na tabela urca.weol (ajuste se necessário)
COL_SUBSISTEMA_ID = "id_subsistema"
COL_PATAMAR_TXT = "patamar"
COL_GERACAO = "geracao_prev"
COL_DATA_PREV = "data_previsao"
COL_DATA_PUB = "data_publicacao"

# Mapeamentos
SUBSISTEMA_SIGLA = {1: "SE", 2: "S", 3: "NE", 4: "N"}  # id_subsistema → sigla

PAT_MAP = {"Pesado": 1, "Médio": 2, "Medio": 2, "LEVE": 3, "Leve": 3, "PESADO": 1}
PAT_IDX_NOME = {1: "Pesado", 2: "Medio", 3: "Leve"}

ID_BLOCO_SUBM = "PEE-SUBM"
ID_BLOCO_GER = "PEE-GER-PER-PAT-CEN"

# CodPEE eólicos editáveis
CODPEE_EDITAVEIS = {2, 3, 4}


# =========================
# Utilidades de data
# =========================

def sexta_da_semana_corrente(hoje: Optional[datetime] = None) -> datetime:
    """
    Semana operativa: sábado→sexta. Retorna a SEXTA que encerra a semana corrente.
    Usado como referência para definir a "próxima revisão".
    """
    if hoje is None:
        hoje = datetime.today()
    # weekday: 0=segunda, 5=sábado, 6=domingo
    dias_desde_sabado = (hoje.weekday() - 5) % 7
    sabado = hoje - timedelta(days=dias_desde_sabado)
    sexta = sabado + timedelta(days=6)
    return sexta.replace(hour=0, minute=0, second=0, microsecond=0)


# =========================
# Utilidades gerais
# =========================

def detectar_codificacao(caminho: str) -> str:
    with open(caminho, "rb") as f:
        enc = chardet.detect(f.read()).get("encoding") or "utf-8"
    print(f"[INFO] Codificação detectada: {enc} ({os.path.basename(caminho)})")
    return enc


def backup_arquivo(caminho: str) -> None:
    if not BACKUP:
        return
    bak = caminho + f".{datetime.now():%Y%m%d_%H%M%S}.bak"
    shutil.copy(caminho, bak)
    print(f"[OK] Backup gerado: {bak}")


def normalizar_patamar_txt(s: str) -> str:
    s = str(s).strip()
    if s.upper() in ("MÉDIO", "MEDIO"):
        return "Medio"
    if s.upper() == "LEVE":
        return "Leve"
    if s.upper() == "PESADO":
        return "Pesado"
    return s


def formatar_ger_mw(ger_mw: float) -> str:
    if abs(ger_mw - int(ger_mw)) < 1e-6:
        return str(int(round(ger_mw)))
    return f"{ger_mw:.3f}".rstrip("0").rstrip(".")


# =========================
# WEOL no banco
# =========================

def carregar_weol_horizonte(connection_string: str,
                            data_publicacao: Optional[datetime] = None) -> pd.DataFrame:
    """
    Carrega WEOL (urca.weol) e devolve dataframe agregado por:
        (data_previsao, subs_sigla, pat_idx) -> ger_mw

    Mantém apenas datas_previsao FUTURAS em relação à "próxima sexta"
    (próxima revisão).
    """
    if data_publicacao is None:
        data_publicacao = datetime.today() - timedelta(days=1)
    data_str = data_publicacao.strftime("%Y-%m-%d")

    sexta_corr = sexta_da_semana_corrente()

    eng = create_engine(connection_string)
    query = text(f"""
        SELECT
            {COL_SUBSISTEMA_ID} AS id_subsistema,
            {COL_PATAMAR_TXT}   AS patamar,
            {COL_GERACAO}       AS geracao_prev,
            {COL_DATA_PREV}     AS data_previsao,
            {COL_DATA_PUB}      AS data_publicacao
        FROM urca.weol
        WHERE CONVERT(date, {COL_DATA_PUB}) = :data_pub
    """)

    with eng.begin() as con:
        df = pd.read_sql(query, con, params={"data_pub": data_str})

    if df.empty:
        raise RuntimeError(f"Sem WEOL para data_publicacao={data_str}")

    df["data_previsao"] = pd.to_datetime(df["data_previsao"]).dt.normalize()
    df["patamar"] = df["patamar"].apply(normalizar_patamar_txt)

    # Mantém apenas datas_previsao posteriores à sexta corrente
    df = df[df["data_previsao"] > sexta_corr].copy()
    if df.empty:
        raise RuntimeError(
            f"WEOL não possui datas_previsao futuras em relação à próxima sexta ({sexta_corr:%Y-%m-%d})."
        )

    df["pat_idx"] = df["patamar"].map(PAT_MAP)
    if df["pat_idx"].isna().any():
        falt = df[df["pat_idx"].isna()]["patamar"].unique().tolist()
        raise ValueError(f"Patamar sem mapeamento em PAT_MAP: {falt}")

    df["subs_sigla"] = df["id_subsistema"].map(SUBSISTEMA_SIGLA)
    if df["subs_sigla"].isna().any():
        falt = df[df["subs_sigla"].isna()]["id_subsistema"].unique().tolist()
        raise ValueError(f"id_subsistema sem mapeamento em SUBSISTEMA_SIGLA: {falt}")

    # Agrega por data_previsao + subsistema + patamar
    df_agg = (
        df.groupby(["data_previsao", "subs_sigla", "pat_idx"], as_index=False)[COL_GERACAO]
        .sum()
        .rename(columns={COL_GERACAO: "ger_mw"})
    )

    print("[WEOL] Horizonte agregado (data, subs, patamar):")
    print(df_agg.sort_values(["data_previsao", "subs_sigla", "pat_idx"])
          .to_string(index=False)[:1200])

    return df_agg


# =========================
# Parse renovaveis.csv
# =========================

def parse_codpee_por_subm(linhas: List[str]) -> Dict[str, int]:
    """
    Lê blocos PEE-SUBM e devolve: {'SE': CodPEE, 'S': ..., 'NE': ..., 'N': ...},
    porém filtrando apenas CodPEE editáveis (2,3,4).
    """
    codmap: Dict[str, int] = {}
    pad = re.compile(rf"^{ID_BLOCO_SUBM};\s*(\d+);\s*(\d+)\s*$")

    for ln in linhas:
        if not ln.startswith(ID_BLOCO_SUBM + ";"):
            continue
        m = pad.match(ln)
        if not m:
            continue
        codpee = int(m.group(1))
        codsubm = int(m.group(2))
        if codpee not in CODPEE_EDITAVEIS:
            continue
        sigla = SUBSISTEMA_SIGLA.get(codsubm)
        if sigla:
            codmap[sigla] = codpee

    if not codmap:
        raise RuntimeError(
            "Não foi possível obter CodPEE por submercado (PEE-SUBM) "
            f"apenas para CodPEE em {sorted(CODPEE_EDITAVEIS)}."
        )

    print(f"[MAP] CodPEE por submercado (apenas editáveis {sorted(CODPEE_EDITAVEIS)}): {codmap}")
    return codmap


def descobrir_periodos_existentes(linhas: List[str]) -> List[int]:
    """
    Descobre todos os períodos (PerIni/PerFin) existentes no bloco PEE-GER-PER-PAT-CEN
    e devolve uma lista ordenada crescente, sem repetição.
    """
    pat_ger = re.compile(
        rf"^{ID_BLOCO_GER};\s*\d+;\s*(\d+);\s*(\d+);\s*\d+;\s*\d+;\s*[+-]?\d+(?:\.\d+)?\s*$"
    )
    periods: List[int] = []
    for ln in linhas:
        if not ln.startswith(ID_BLOCO_GER + ";"):
            continue
        m = pat_ger.match(ln)
        if not m:
            continue
        perini = int(m.group(1))
        perfin = int(m.group(2))
        if perini != perfin:
            periods.append(perini)
            periods.append(perfin)
        else:
            periods.append(perini)

    uniq = sorted(set(periods))
    print(f"[INFO] Períodos encontrados em {ID_BLOCO_GER}: {uniq}")
    return uniq


def montar_linha_ger(codpee: int, per: int, pat_idx: int, cenario: int, ger_mw: float) -> str:
    """
    Monta linha PEE-GER-PER-PAT-CEN;CodPEE;PerIni;PerFin;Pat;Cen;GerEolica
    GerEolica em MW (formato simples).
    """
    val = formatar_ger_mw(ger_mw)
    return f"{ID_BLOCO_GER};{codpee};{per};{per};{pat_idx};{cenario};{val}"


def atualizar_renovaveis_horizonte(arquivo: str, df_weol: pd.DataFrame) -> None:
    """
    Atualiza o renovaveis.csv (arquivo de SAÍDA):

    - Mapeia datas WEOL futuras para períodos existentes (Per), MAS:
      * NÃO atualiza o último Per (PerFin global).
      * Apenas períodos até PerFin-1 são candidatos à atualização.

    - Edição só ocorre em linhas PEE-GER-PER-PAT-CEN com CodPEE ∈ {2,3,4}.
      Linhas com CodPEE 1 ou 11,12,13,14 são SEMPRE preservadas.

    - Linhas atualizadas permanecem na MESMA POSIÇÃO.
    - Se um Per alvo não tiver nenhuma linha editável, criamos linhas novas ao final.
    """
    enc = detectar_codificacao(arquivo)
    with open(arquivo, "r", encoding=enc, errors="ignore") as f:
        linhas = [ln.rstrip("\n") for ln in f]

    # 1) CodPEE por submercado (apenas 2,3,4)
    codpee_por_subm = parse_codpee_por_subm(linhas)
    subm_por_codpee = {v: k for k, v in codpee_por_subm.items()}

    # 2) Descobre todos os períodos existentes
    periodos_todos = descobrir_periodos_existentes(linhas)
    if not periodos_todos:
        raise RuntimeError("Nenhum período encontrado no bloco PEE-GER-PER-PAT-CEN.")

    if len(periodos_todos) <= 1:
        print("[WARN] Apenas um período encontrado; nada a proteger como 'PerFin'.")
        periodos_alvo = periodos_todos
    else:
        # último Per é PerFin e NÃO será atualizado
        periodos_alvo = periodos_todos[:-1]
        print(f"[REGRA] Períodos alvo para atualização (até PerFin-1): {periodos_alvo}")
        print(f"[REGRA] Período final (PerFin) preservado sem alteração: {periodos_todos[-1]}")

    if not periodos_alvo:
        print("[WARN] Nenhum período alvo após remover PerFin. Encerrando sem alterações.")
        return

    # 3) Datas de WEOL (futuras) ordenadas
    datas_weol = sorted(df_weol["data_previsao"].unique())
    print(f"[INFO] Datas WEOL futuras: {[d.strftime('%Y-%m-%d') for d in datas_weol]}")

    max_preencher = min(len(periodos_alvo), len(datas_weol))
    if max_preencher == 0:
        print("[WARN] Não há interseção útil entre períodos-alvo e datas WEOL.")
        return

    # Mapeamento Periodo -> data_previsao
    mapa_periodo_data: Dict[int, datetime] = {
        periodos_alvo[i]: pd.to_datetime(datas_weol[i]).to_pydatetime()
        for i in range(max_preencher)
    }
    print("[MAP] Período -> data_previsao (WEOL):")
    for per, dt in mapa_periodo_data.items():
        print(f"  Per {per} -> {dt:%Y-%m-%d}")

    # 4) Pré-calcula WEOL por período: per -> {(sub_sigla, pat_idx): ger_mw}
    weol_por_periodo: Dict[int, Dict[Tuple[str, int], float]] = {}
    for per, dt in mapa_periodo_data.items():
        df_dia = df_weol[df_weol["data_previsao"] == dt].copy()
        if df_dia.empty:
            print(f"[WARN] Sem WEOL para data {dt:%Y-%m-%d} (Per {per}).")
            continue
        d: Dict[Tuple[str, int], float] = {}
        for _, row in (
            df_dia.groupby(["subs_sigla", "pat_idx"], as_index=False)["ger_mw"]
            .sum()
            .iterrows()
        ):
            chave = (row["subs_sigla"], int(row["pat_idx"]))
            d[chave] = float(row["ger_mw"])
        weol_por_periodo[per] = d

        print(f"[VALOR] Per {per} (WEOL {dt:%Y-%m-%d}) - valores por subsistema/patamar:")
        for (sub_sigla, pat_idx), ger_mw in sorted(d.items()):
            pat_nome = PAT_IDX_NOME.get(pat_idx, str(pat_idx))
            print(f"  {sub_sigla} patamar {pat_idx} ({pat_nome}): {formatar_ger_mw(ger_mw)} MW")

    # 5) Passagem única: edita in-place as linhas alvo; preserva demais
    pat_ger = re.compile(
        rf"^{ID_BLOCO_GER};\s*(\d+);\s*(\d+);\s*(\d+);\s*(\d+);\s*(\d+);\s*([+-]?\d+(?:\.\d+)?)\s*$"
    )

    novas_linhas: List[str] = []
    # Para saber quais períodos-alvo já tiveram ao menos uma linha editável atualizada
    periodos_com_linhas_editadas: Dict[int, bool] = {per: False for per in mapa_periodo_data.keys()}

    for ln in linhas:
        if not ln.startswith(ID_BLOCO_GER + ";"):
            # Não é linha de geração → preserva
            novas_linhas.append(ln)
            continue

        m = pat_ger.match(ln)
        if not m:
            # Formato estranho → preserva
            novas_linhas.append(ln)
            continue

        codpee = int(m.group(1))
        perini = int(m.group(2))
        perfin = int(m.group(3))
        patidx = int(m.group(4))
        cenario = int(m.group(5))
        # valor_original = m.group(6)  # se quiser logar depois

        # Critérios para edição:
        # - CodPEE editável
        # - PerIni == PerFin
        # - PerIni mapeado para uma data WEOL
        if (
            codpee in CODPEE_EDITAVEIS
            and perini == perfin
            and perini in mapa_periodo_data
        ):
            per = perini
            weol_map = weol_por_periodo.get(per)
            if not weol_map:
                # Não há WEOL para esse período → preserva linha
                novas_linhas.append(ln)
                continue

            sub_sigla = subm_por_codpee.get(codpee)
            if not sub_sigla:
                print(f"[WARN] CodPEE={codpee} sem submercado mapeado. Linha preservada.")
                novas_linhas.append(ln)
                continue

            chave = (sub_sigla, patidx)
            if chave not in weol_map:
                print(f"[WARN] Sem WEOL para ({sub_sigla}, pat={patidx}) no Per {per}. Linha preservada.")
                novas_linhas.append(ln)
                continue

            ger_mw = weol_map[chave]
            linha_nova = montar_linha_ger(codpee, per, patidx, cenario, ger_mw)
            novas_linhas.append(linha_nova)
            periodos_com_linhas_editadas[per] = True
        else:
            # Linha fora dos critérios de edição → preserva
            novas_linhas.append(ln)

    # 6) Para os períodos que têm WEOL mas não tinham nenhuma linha editável,
    #    criamos novas linhas ao final (Cen=1) para cada (sub, patamar) disponível.
    linhas_extra: List[str] = []
    for per, dt in mapa_periodo_data.items():
        if periodos_com_linhas_editadas.get(per, False):
            continue  # já teve atualização in-place

        weol_map = weol_por_periodo.get(per)
        if not weol_map:
            continue

        print(f"[INFO] Per {per}: sem linhas PEE-GER editáveis encontradas; criando novas linhas no final.")
        aplicacoes_por_chave: Dict[Tuple[str, int], int] = {}
        for sub_sigla, codpee in codpee_por_subm.items():
            for (sub_s, pat_idx), ger_mw in sorted(weol_map.items()):
                if sub_s != sub_sigla:
                    continue
                linha_nova = montar_linha_ger(codpee, per, pat_idx, 1, ger_mw)
                linhas_extra.append(linha_nova)
                aplicacoes_por_chave[(sub_sigla, pat_idx)] = aplicacoes_por_chave.get(
                    (sub_sigla, pat_idx), 0
                ) + 1

        if aplicacoes_por_chave:
            print(f"[LOG] Per {per} (WEOL {dt:%Y-%m-%d}): novas linhas criadas por subsistema/patamar:")
            for (sub_sigla, pat_idx), qt in sorted(aplicacoes_por_chave.items()):
                pat_nome = PAT_IDX_NOME.get(pat_idx, str(pat_idx))
                plural = "cenário" if qt == 1 else "cenários"
                val_fmt = formatar_ger_mw(weol_map[(sub_sigla, pat_idx)])
                print(f"  {sub_sigla} patamar {pat_idx} ({pat_nome}) -> {val_fmt} MW em {qt} {plural}")

    print(f"[OK] Linhas extra criadas (sem estrutura prévia): {len(linhas_extra)}")

    linhas_final = novas_linhas + linhas_extra

    backup_arquivo(arquivo)
    with open(arquivo, "w", encoding=enc, newline="") as f:
        for ln in linhas_final:
            f.write(ln.rstrip() + "\n")

    print(f"[OK] Arquivo atualizado: {arquivo}")


# =========================
# Execução
# =========================

if __name__ == "__main__":
    # 1) Carrega horizonte WEOL do banco
    df_weol_horizonte = carregar_weol_horizonte(CONNECTION_STRING_URCA)

    # 2) Copia renovaveis.csv da pasta IN para a pasta OUT
    shutil.copy(ARQ_RENOV_IN, ARQ_RENOV_OUT)
    print(f"[OK] Copiado renovaveis.csv de IN para OUT: {ARQ_RENOV_OUT}")

    # 3) Atualiza o arquivo da pasta OUT (somente CodPEE 2,3,4; até PerFin-1; in-place)
    atualizar_renovaveis_horizonte(ARQ_RENOV_OUT, df_weol_horizonte)
