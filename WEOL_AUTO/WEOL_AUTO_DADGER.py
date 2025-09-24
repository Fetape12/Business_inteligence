# weol_rvx_pipeline.py
from __future__ import annotations

import os
import re
import shutil
import calendar
import locale
from pathlib import Path
from datetime import datetime, timedelta
from typing import Dict, List, Optional

import pandas as pd
from sqlalchemy import create_engine, text

import chardet
import config  # deve conter CONNECTION_STRING_URCA

# =========================
# CONFIGURAÇÕES DO PROJETO
# =========================
# Diretório base do repositório WEOL_AUTO
REPO_BASE = Path(r"C:\Users\FelipeTartaroPereira\Documents\LIPE\WEOL_AUTO")

# Onde ficarão os dadger organizados por data de previsão e RV (padrão \in)
IN_BASE = REPO_BASE / "in"

# (Opcional) repositório para cópia/backup pós-atualização
DESTINO_BACKUP = Path(
    r"C:\Users\FelipeTartaroPereira\Urca Energia Participações Ltda\Urca Energia - Geral\_Preços 2025\dadger_rvx_weol"
)

# Caso você ainda receba arquivos "soltos" (sem a estrutura \in), aponte a pasta-fonte:
# Se não usar, deixe como None.
FONTE_SOLTA: Optional[Path] = None  # Path(r"C:\Users\FelipeTartaroPereira\Downloads\dadgers")


# ======================
# UTILITÁRIOS DE DATAS
# ======================
def detectar_codificacao(caminho_arquivo: Path) -> str:
    """Detecta codificação de um arquivo texto."""
    raw = caminho_arquivo.read_bytes()
    resultado = chardet.detect(raw)
    enc = resultado.get("encoding") or "utf-8"
    print(f"[info] Codificação detectada para {caminho_arquivo.name}: {enc}")
    return enc


def ordinal_sexta_no_mes(d: datetime) -> int:
    """
    Retorna o índice (1..5) de qual sexta-feira no mês é a data d.
    Ex.: 1 = primeira sexta, 2 = segunda, ... 5 = quinta sexta (raro).
    Lança ValueError se d não for sexta (weekday == 4).
    """
    if d.weekday() != 4:
        raise ValueError(f"{d:%Y-%m-%d} não é sexta-feira (weekday={d.weekday()}).")
    # Conta quantas sextas já ocorreram até d
    count = 0
    for dia in range(1, d.day + 1):
        if datetime(d.year, d.month, dia).weekday() == 4:
            count += 1
    return count


def rvx_from_data_previsao(d: datetime) -> int:
    """
    Converte data_previsao (que deve ser uma sexta-feira) em RVX:
    primeira sexta => RV0, segunda => RV1, etc.
    """
    return ordinal_sexta_no_mes(d) - 1


def total_sextas_no_mes(year: int, month: int) -> int:
    """Quantidade de sextas num dado mês."""
    _, last_day = calendar.monthrange(year, month)
    return sum(datetime(year, month, dia).weekday() == 4 for dia in range(1, last_day + 1))


# ======================
# BANCO (WEOL)
# ======================
def carregar_weol_ultima_publicacao() -> pd.DataFrame:
    """
    Carrega WEOL para a última data_publicacao disponível.
    Supõe que 'urca.weol' contenha colunas:
      - data_publicacao (date/datetime)
      - data_previsao (date/datetime)
      - id_subsistema (2=S, 3=NE, 4=N)
      - patamar (Pesado/Medio/Leve, com possíveis espaços)
      - geracao_prev (float)
    """
    eng = create_engine(config.CONNECTION_STRING_URCA)
    with eng.begin() as conn:
        # busca a última data_publicacao
        last_dt = pd.read_sql(text("SELECT MAX(data_publicacao) AS dt FROM urca.weol"), conn)["dt"][0]
        if pd.isna(last_dt):
            raise RuntimeError("Tabela urca.weol está vazia (sem data_publicacao).")

        # carrega o WEOL inteiro da última publicação
        weol = pd.read_sql(
            text("SELECT * FROM urca.weol WHERE data_publicacao = :dt"),
            conn,
            params={"dt": pd.to_datetime(last_dt).date()},
        )

    # normalizações
    weol["data_publicacao"] = pd.to_datetime(weol["data_publicacao"]).dt.date
    weol["data_previsao"] = pd.to_datetime(weol["data_previsao"]).dt.date
    subsistema_map = {2: "S", 3: "NE", 4: "N"}
    weol["subsistema"] = weol["id_subsistema"].map(subsistema_map)

    # RVX por linha (a partir da data_previsao)
    def _rvx_safe(x: pd.Timestamp) -> str:
        d = datetime(x.year, x.month, x.day)
        if d.weekday() != 4:
            # Se, por algum motivo, a data não for sexta, mandamos para a próxima sexta
            # (ou você pode preferir dar erro)
            while d.weekday() != 4:
                d += timedelta(days=1)
        return f"rv{rvx_from_data_previsao(d)}"

    weol["RVX"] = weol["data_previsao"].apply(_rvx_safe)

    # padroniza patamar
    weol["patamar"] = weol["patamar"].astype(str).str.strip().str.capitalize()

    print(f"[info] Última data_publicacao WEOL: {weol['data_publicacao'].iloc[0]}")
    print(f"[info] data_previsao únicas: {sorted(weol['data_previsao'].unique())}")
    print(f"[info] RVX únicas: {sorted(weol['RVX'].unique())}")
    return weol


# ======================
# FILESYSTEM (\in)
# ======================
def destino_in_para(d_previsao: datetime, rvx: int) -> Path:
    """
    Retorna o caminho \in\YYYY\YYYY-MM\YYYY-MM-DD__rv{rvx}\dadger.rv{rvx}
    """
    y = d_previsao.year
    ym = f"{d_previsao:%Y-%m}"
    ymd = f"{d_previsao:%Y-%m-%d}"
    pasta = IN_BASE / f"{y}" / ym / f"{ymd}__rv{rvx}"
    return pasta / f"dadger.rv{rvx}"


def garantir_locale_pt_br():
    """Tenta setar locale PT-BR (apenas se precisar para prints de mês em português)."""
    for loc in ("pt_BR.utf8", "pt_BR.UTF-8", "pt_BR", "Portuguese_Brazil.1252"):
        try:
            locale.setlocale(locale.LC_TIME, loc)
            return
        except locale.Error:
            continue


def copiar_para_in_orientado_por_previsao(
    caminho_origem: Path,
    data_previsao: datetime,
) -> Path:
    """
    Copia um arquivo DADGER origem para a pasta correta em \in, com base na data_previsao.
    O RV é inferido de data_previsao.
    Retorna o caminho final do DADGER copiado.
    """
    rvx = rvx_from_data_previsao(data_previsao)
    destino = destino_in_para(data_previsao, rvx)
    destino.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(caminho_origem, destino)
    print(f"[info] Copiado para: {destino}")
    return destino


# ======================
# PARSER/WRITER DADGER
# ======================
def format_value(v: str | float | int) -> str:
    """
    Formata exatamente 5 caracteres:
    - se < 10000, zero-fill e adiciona '.' ao final (ex.: 35 -> '0035.')
    - se >= 10000, mantém 5 dígitos sem ponto (ex.: 12000 -> '12000')
    """
    iv = int(float(v))
    if iv < 10000:
        return f"{iv:04d}."
    return f"{iv:05d}"


def atualizar_dadger_com_weol(dadger_path: Path, weol_para_data: pd.DataFrame) -> None:
    """
    Atualiza linhas 'PQ' do DADGER com valores do WEOL (última publicação) para a 'data_previsao' correspondente.
    weol_para_data: dataframe filtrado para UMA data_previsao específica.
    Espera colunas: subsistema ∈ {'S','NE','N'}, patamar in {'Pesado','Medio','Leve'}, geracao_prev (float).
    """
    if weol_para_data["data_previsao"].nunique() != 1:
        raise ValueError("weol_para_data deve conter exatamente 1 data_previsao.")

    # organiza dict por subsistema/patamar
    rv_values: Dict[str, Dict[str, str]] = {}
    for (subs, pat), g in weol_para_data.groupby(["subsistema", "patamar"]):
        val = float(g["geracao_prev"].iloc[0])
        rv_values.setdefault(subs, {})[pat] = f"{val:.1f}"

    enc = detectar_codificacao(dadger_path)
    lines = dadger_path.read_text(encoding=enc).splitlines(keepends=False)

    new_lines: List[str] = []
    for line in lines:
        if not line.startswith("PQ"):
            new_lines.append(line)
            continue

        partes = line.split()
        if len(partes) < 5:
            new_lines.append(line)
            continue

        registro = partes[1]  # e.g., SUL_EOL, NE_EOL, N_EOL
        subsistema_nominal = registro.split("_")[0]  # "SUL", "NE", "N"

        # mapeia para chaves do WEOL
        if subsistema_nominal == "SUL":
            chave_sub = "S"
        elif subsistema_nominal in ("NE", "N"):
            chave_sub = subsistema_nominal
        else:
            new_lines.append(line)
            continue

        if not registro.endswith("_EOL"):
            new_lines.append(line)
            continue

        # Estágio (pos 3) — no seu DADGER, você usava isso como filtro do bloco
        estagio = partes[3]

        if chave_sub not in rv_values:
            new_lines.append(line)
            continue

        try:
            pesado = rv_values[chave_sub]["Pesado"].split(".")[0]
            medio = rv_values[chave_sub]["Medio"].split(".")[0]
            leve = rv_values[chave_sub]["Leve"].split(".")[0]
        except KeyError:
            # faltou algum patamar — mantém a linha
            new_lines.append(line)
            continue

        # Formatação conforme sua regra
        v1 = pesado
        if len(v1) < 5:
            v1 = v1 + "."

        v2 = format_value(medio)
        v3 = format_value(leve)

        # Reconstrói com espaçamentos previsíveis (sem depender de contagens mágicas)
        # Mantendo colunas base (PQ, registro, algum campo, estagio)
        base = f"{partes[0]}  {partes[1]:<8} {partes[2]:>4} {partes[3]:>4}"
        nova = f"{base} {v1:>5}{v2:>6}{v3:>6}"
        new_lines.append(nova)

    dadger_path.write_text("\n".join(new_lines) + "\n", encoding=enc)
    print(f"[ok] DADGER atualizado: {dadger_path}")


# ======================
# PIPELINE PRINCIPAL
# ======================
def pipeline_weol_rvx(
    fonte_dadgers: Optional[Path] = FONTE_SOLTA,
    organizar_para_in: bool = True,
    fazer_backup: bool = True,
):
    """
    1) Carrega WEOL da última data_publicacao.
    2) Para cada data_previsao (ordem crescente por data_publicacao já garantida na tabela),
       - calcula RVX
       - localiza/copia o DADGER correspondente para \in (se organizar_para_in=True)
       - atualiza o DADGER com valores WEOL
       - opcional: copia para repositório de backup (DESTINO_BACKUP)
    """
    weol = carregar_weol_ultima_publicacao()

    # ordena por data_previsao (crescente) para aplicar na sequência desejada
    datas = sorted(weol["data_previsao"].unique())
    print(f"[info] Processando {len(datas)} data(s) de previsão: {datas}")

    for dpre in datas:
        dpre_dt = datetime(dpre.year, dpre.month, dpre.day)
        rvx = rvx_from_data_previsao(dpre_dt)
        alvo = destino_in_para(dpre_dt, rvx)

        if organizar_para_in:
            if fonte_dadgers and fonte_dadgers.exists():
                # procurar um arquivo com nome 'dadger.rv{rvx}' na fonte
                candidatos = list(fonte_dadgers.glob(f"**/dadger.rv{rvx}"))
                if not candidatos:
                    print(f"[warn] Não encontrei dadger.rv{rvx} na fonte {fonte_dadgers}. Pulei {dpre_dt:%Y-%m-%d}.")
                    continue
                # Quando houver vários (meses diferentes), copie o mais recente por mtime
                candidatos.sort(key=lambda p: p.stat().st_mtime, reverse=True)
                src = candidatos[0]
                alvo.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src, alvo)
                print(f"[info] {src.name} -> {alvo}")
            else:
                # pressupondo que o arquivo já foi colocado manualmente na pasta alvo
                if not alvo.exists():
                    print(f"[warn] Arquivo não encontrado: {alvo}. Coloque o DADGER e rode de novo.")
                    continue

        # filtra o WEOL da data específica e atualiza
        weol_d = weol.loc[weol["data_previsao"] == dpre]
        atualizar_dadger_com_weol(alvo, weol_d)

        if fazer_backup:
            # cópia para repositório de saída/backup com árvore por ano/mês/dia__rv
            destino_final = DESTINO_BACKUP / f"{dpre_dt:%Y}" / f"{dpre_dt:%Y-%m}" / f"{dpre_dt:%Y-%m-%d}__rv{rvx}"
            destino_final.mkdir(parents=True, exist_ok=True)
            shutil.copy2(alvo, destino_final / alvo.name)
            print(f"[ok] Backup em: {destino_final / alvo.name}")

    print("[fim] Pipeline concluído.")


# ======================
# MAIN
# ======================
if __name__ == "__main__":
    garantir_locale_pt_br()
    # Exemplo 1: você já coloca os dadgers nas pastas alvo (\in\YYYY\YYYY-MM\YYYY-MM-DD__rvX\dadger.rvX)
    # pipeline_weol_rvx(fonte_dadgers=None, organizar_para_in=False, fazer_backup=True)

    # Exemplo 2: você mantém uma pasta "solta" com vários dadger.rvX e o script copia para \in
    pipeline_weol_rvx(fonte_dadgers=FONTE_SOLTA, organizar_para_in=True, fazer_backup=True)
