# -*- coding: utf-8 -*-
"""
Atualização de DADGER com WEOL (Urca) — versão dinâmica (múltiplos arquivos no diretório "in")

Principais pontos:
- Detecta mês/ano operacional lendo a linha:
    & MES INICIAL DO ESTUDO             => 10   2025
- Usa somente 'dadger.rvX' (sem 'dadger_.rvX').
- Alinha o WEOL pela data exata do horizonte (rv e sexta específica).
- Copia a saída para a pasta da REDE usando o MÊS e o DIA da **execução**.
- Mantém: substituição preservando layout + fallback (N_EOL/NE_EOL/SUL_EOL), logs detalhados.
"""

from __future__ import annotations

import os
import re
import shutil
import calendar
import locale
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Dict, List, Tuple, Optional, NamedTuple

import chardet
import pandas as pd
from sqlalchemy import create_engine, text

import config


# =========================
# Utilidades de datas
# =========================

def sexta_da_semana_corrente(hoje: Optional[datetime] = None) -> datetime:
    """Semana operativa: sábado→sexta; retorna a SEXTA que encerra a semana corrente."""
    if hoje is None:
        hoje = datetime.today()
    dias_desde_sabado = (hoje.weekday() - 5) % 7  # 5 = sábado
    sabado = hoje - timedelta(days=dias_desde_sabado)
    sexta = sabado + timedelta(days=6)
    return sexta.replace(hour=0, minute=0, second=0, microsecond=0)


def sextas_no_mes(ano: int, mes: int) -> List[datetime]:
    """Retorna todas as sextas do mês."""
    _, ndias = calendar.monthrange(ano, mes)
    out = []
    for dia in range(1, ndias + 1):
        d = datetime(ano, mes, dia)
        if d.weekday() == 4:
            out.append(d.replace(hour=0, minute=0, second=0, microsecond=0))
    return out


def rv_idx_da_data(sexta: datetime) -> int:
    """Índice (0..5) da sexta dentro do mês da própria sexta."""
    lista = sextas_no_mes(sexta.year, sexta.month)
    for i, d in enumerate(lista):
        if d == sexta:
            return i
    for i, d in enumerate(lista):  # fallback por dia
        if d.day == sexta.day:
            return i
    raise ValueError("Sexta informada não pertence ao mês calculado.")


def horizonte_weol_proximas_5(sexta_corrente: datetime) -> List[Tuple[int, int, datetime]]:
    """
    5 próximas sextas após a sexta corrente.
    Retorna lista de (delta_mes, rv_idx, data_sexta) relativos à sexta corrente.
    """
    base_mes = sexta_corrente.month
    base_ano = sexta_corrente.year
    out = []
    for k in range(1, 6):
        s = sexta_corrente + timedelta(days=7 * k)
        rv = rv_idx_da_data(s)
        dm = (s.year - base_ano) * 12 + (s.month - base_mes)
        out.append((dm, rv, s))
    return out


def contar_rv_do_mes_por_data(d: datetime) -> int:
    """
    Conta quantos estágios semanais (sextas) existem no mês de d,
    e soma +1 se o último dia do mês NÃO é sexta (regra operacional).
    """
    ano, mes = d.year, d.month
    _, ultimo_dia = calendar.monthrange(ano, mes)
    sextas = sum(1 for dia in range(1, ultimo_dia + 1) if calendar.weekday(ano, mes, dia) == 4)
    ultimo_weekday = datetime(ano, mes, ultimo_dia).weekday()
    if ultimo_weekday != 4:
        sextas += 1
    return sextas


# =========================
# Utilidades de arquivo / texto
# =========================

def detectar_codificacao(caminho_arquivo: str) -> str:
    """Detecta a codificação via chardet."""
    with open(caminho_arquivo, "rb") as f:
        enc = chardet.detect(f.read()).get("encoding") or "utf-8"
    print(f"[INFO] Codificação detectada: {enc} ({os.path.basename(caminho_arquivo)})")
    return enc


def formatar_valor_patamar(valor: str | int | float) -> str:
    """
    Formata valores para largura 5:
      - < 10000 → 'NNNN.' (4 dígitos + ponto)
      - >=10000 → 'NNNNN' (5 dígitos)
    Usa a parte inteira.
    """
    v = int(str(valor).split(".")[0])
    return f"{v:04d}." if v < 10000 else f"{v:05d}"


# =========================
# Domínio: WEOL → DADGER
# =========================

SUBSISTEMA_MAP = {2: "S", 3: "NE", 4: "N"}                 # id_subsistema → rótulo interno
SUBSISTEMA_PQ_ROTULO = {"S": "SUL", "NE": "NE", "N": "N"}  # interno → rótulo no DADGER (registro PQ)


@dataclass
class WEOLRegistro:
    """Valores por subsistema e patamar para uma semana (uma sexta)."""
    data: datetime  # sexta da previsão (normalizada)
    valores: Dict[str, Dict[str, str]]  # 'S'|'NE'|'N' -> {'Pesado': '0123.', 'Medio': ..., 'Leve': ...}


class RVAlvo(NamedTuple):
    delta_mes: int  # diferença em meses entre o mês operacional do arquivo e a sexta corrente
    rv_idx: int     # 0..5


def extrair_mes_ano_operacional(caminho_dadger: str) -> Tuple[int, int]:
    """
    Lê o arquivo DADGER e extrai 'MES INICIAL DO ESTUDO => MM YYYY'.
    Retorna (mes, ano). Levanta exceção se não encontrar.
    """
    enc = detectar_codificacao(caminho_dadger)
    padrao = re.compile(r"MES\s+INICIAL\s+DO\s+ESTUDO.*?=>\s*(\d{1,2})\s+(\d{4})")
    with open(caminho_dadger, "r", encoding=enc, errors="ignore") as f:
        for linha in f:
            m = padrao.search(linha.upper())
            if m:
                mes = int(m.group(1))
                ano = int(m.group(2))
                print(f"[INFO] Mês/Ano operacional (header): {mes:02d}/{ano}")
                return mes, ano
    raise RuntimeError("Não foi possível localizar 'MES INICIAL DO ESTUDO => MM YYYY' no DADGER.")


def parse_rv_idx_pelo_nome(caminho_dadger: str) -> int:
    """Extrai rv_idx (0..5) do nome do arquivo (…dadger.rvX)."""
    nome = os.path.basename(caminho_dadger).lower()
    m = re.search(r"(?:^|[_\-])dadger\.rv([0-5])$", nome)
    if not m:
        m = re.search(r"\.rv([0-5])$", nome)
    if not m:
        raise ValueError(f"Não foi possível inferir rv_idx pelo nome: '{nome}'")
    return int(m.group(1))


def delta_meses(ano_base: int, mes_base: int, ano_alvo: int, mes_alvo: int) -> int:
    """Retorna (ano_alvo, mes_alvo) - (ano_base, mes_base) em meses."""
    return (ano_alvo - ano_base) * 12 + (mes_alvo - mes_base)


def descobrir_prox_rev(caminho_dadger: str, hoje: Optional[datetime] = None) -> Tuple[int, List[Tuple[int, int, datetime]], RVAlvo]:
    """
    Descobre prox_rev a partir:
      - rv_idx pelo nome (rvX)
      - delta_mes pelo MÊS/ANO lidos dentro do arquivo comparados com a sexta corrente
    Retorna (prox_rev, horizonte, alvo).
    """
    rv_idx = parse_rv_idx_pelo_nome(caminho_dadger)
    sexta_corr = sexta_da_semana_corrente(hoje)
    mes_op, ano_op = extrair_mes_ano_operacional(caminho_dadger)
    dm_header = delta_meses(sexta_corr.year, sexta_corr.month, ano_op, mes_op)

    horizonte = horizonte_weol_proximas_5(sexta_corr)
    alvo = RVAlvo(delta_mes=dm_header, rv_idx=rv_idx)

    for i, (dm, rv, _s) in enumerate(horizonte):
        if dm == alvo.delta_mes and rv == alvo.rv_idx:
            return i, horizonte, alvo

    dicas = ", ".join([f"(+{dm}m, rv{rv}, {_s:%Y-%m-%d})" for dm, rv, _s in horizonte])
    raise RuntimeError(
        f"Alvo (delta_mes={alvo.delta_mes}, rv{alvo.rv_idx}) não está nas próximas 5 sextas: {dicas}"
    )


def _get_registro_por_data(registros: List[WEOLRegistro], data_alvo: datetime) -> WEOLRegistro:
    """Retorna o bloco WEOL cuja data == data_alvo (normalizada)."""
    data_alvo_norm = data_alvo.replace(hour=0, minute=0, second=0, microsecond=0)
    for r in registros:
        if r.data == data_alvo_norm:
            return r
    raise RuntimeError(f"Não encontrei WEOL para a data {data_alvo_norm:%Y-%m-%d} "
                       f"(verifique data_publicacao e datas do WEOL).")


class WEOLDadgerUpdater:
    """
    Fluxo:
      1) Carrega WEOL de data_publicacao = hoje-1 (ou outra).
      2) Agrega em 5 blocos ordenados por data_previsao (uma sexta por bloco).
      3) Para cada arquivo DADGER em DADGER_IN_DIR:
         a) Descobre prox_rev e a data-alvo (via mês/ano interno + rv_idx do nome).
         b) Atualiza estágios restantes do mês-alvo (est=rv_idx+1 .. fim) alinhando pela DATA exata do horizonte.
         c) Copia o DADGER atualizado para pasta do **mês/dia da EXECUÇÃO** e também para \out.
    """

    def __init__(self, connection_string: str):
        self._engine = create_engine(connection_string)

    @staticmethod
    def copiar_para_out(out_dir: str, caminho_dadger: str) -> str:
        """Copia o DADGER atualizado para a pasta OUT (flat)."""
        os.makedirs(out_dir, exist_ok=True)
        destino = os.path.join(out_dir, os.path.basename(caminho_dadger))
        shutil.copy(caminho_dadger, destino)
        print(f"[OK] Copiado para (out): {destino}")
        return destino

    def carregar_weol(self, data_publicacao: Optional[datetime] = None) -> pd.DataFrame:
        """Carrega urca.weol para a data_publicacao (default: hoje-1) e normaliza campos."""
        if data_publicacao is None:
            data_publicacao = datetime.today() - timedelta(days=1)
        data_str = data_publicacao.strftime("%Y-%m-%d")

        query = text(f"SELECT * FROM urca.weol WHERE data_publicacao = '{data_str}'")
        with self._engine.begin() as conn:
            df = pd.read_sql(query, conn)

        if df.empty:
            raise RuntimeError(f"Nenhum WEOL para data_publicacao={data_str}.")

        # Normalização de tipos/campos
        df = df.copy()
        if not pd.api.types.is_datetime64_any_dtype(df.get("data_previsao")):
            df["data_previsao"] = pd.to_datetime(df["data_previsao"])
        df["data_previsao"] = df["data_previsao"].dt.normalize()

        df["subsistema"] = df["id_subsistema"].map(SUBSISTEMA_MAP)
        if df["subsistema"].isna().any():
            falt = df.loc[df["subsistema"].isna(), "id_subsistema"].unique().tolist()
            raise ValueError(f"id_subsistema sem mapeamento: {falt}")

        df["patamar"] = df["patamar"].astype(str).str.strip()
        df["patamar"] = df["patamar"].replace({
            "Médio": "Medio", "medio": "Medio", "MÉDIO": "Medio",
            "LEVE": "Leve", "leve": "Leve",
            "PESADO": "Pesado", "pesado": "Pesado"
        })

        print("[WEOL] Amostra normalizada:")
        print(df[["data_publicacao", "data_previsao", "subsistema", "patamar", "geracao_prev"]]
              .sort_values(["data_previsao", "subsistema", "patamar"])
              .head(15).to_string(index=False))
        return df

    @staticmethod
    def _eh_linha_pq_de_eol(linha: str) -> bool:
        """Detector robusto de 'PQ ... *_EOL' ignorando espaços iniciais e caixa."""
        s = linha.lstrip()
        if not s.upper().startswith("PQ"):
            return False
        partes = s.split()
        return len(partes) >= 2 and partes[1].upper().endswith("_EOL")

    @staticmethod
    def _montar_linha_pq(original: str,
                         subsistema_rotulo: str,
                         est: int,
                         pesado: str,
                         medio: str,
                         leve: str) -> str:
        """
        Monta a linha 'PQ' com espaçamento calibrado para cada subsistema:
        - N_EOL  → 1 espaço a mais entre registro e cod
        - NE_EOL → padrão
        - SUL_EOL → 1 espaço a menos entre registro e cod
        """
        partes = original.lstrip().rstrip("\n").split()
        cod = partes[2] if len(partes) >= 3 else "0"
        registro = f"{subsistema_rotulo}_EOL"

        if registro == "N_EOL":
            esp_reg_cod = " " * 6  # avança 1
        elif registro == "SUL_EOL":
            esp_reg_cod = " " * 4  # recua 1
        else:  # NE_EOL e padrão
            esp_reg_cod = " " * 5

        sep_cod_est = " " * 4
        sep_est_vals = " " * 3

        return f"PQ  {registro}{esp_reg_cod}{cod}{sep_cod_est}{est}{sep_est_vals}{pesado}{medio}{leve}\n"

    def _substituir_valores_preservando_layout(self,
                                               linha: str,
                                               pesado: str,
                                               medio: str,
                                               leve: str) -> Tuple[str, bool]:
        """
        Substitui os 3 últimos blocos numéricos preservando:
        - prefixo 'PQ  {REG}  {cod}  {est}  ' com os espaços originais;
        - separadores originais entre os três valores (inclusive 'sem separador').
        Retorna (nova_linha, True) se mudou; senão (linha, False).
        """
        import re

        def _fix5(v: str) -> str:
            v = str(v).strip()
            if re.fullmatch(r"\d{4}\.|\d{5}", v):
                return v
            try:
                n = int(str(v).split('.')[0])
            except ValueError:
                return v
            return f"{n:04d}." if n < 10000 else f"{n:05d}"

        p5 = _fix5(pesado)
        m5 = _fix5(medio)
        l5 = _fix5(leve)

        pat_sep = re.compile(
            r"^(?P<prefixo>\s*PQ\s+\S+\s+\d+\s+\d+\s+)"
            r"(?P<v1>\d{4}\.|\d{5})(?P<sep12>\s+)"
            r"(?P<v2>\d{4}\.|\d{5})(?P<sep23>\s+)"
            r"(?P<v3>\d{4}\.|\d{5})\s*$",
            re.IGNORECASE
        )
        m = pat_sep.match(linha)
        if m:
            prefixo = m.group("prefixo")
            sep12   = m.group("sep12")
            sep23   = m.group("sep23")
            nova = f"{prefixo}{p5}{sep12}{m5}{sep23}{l5}\n"
            if nova != linha:
                return nova, True

        pat_colado = re.compile(
            r"^(?P<prefixo>\s*PQ\s+\S+\s+\d+\s+\d+\s+)"
            r"(?P<v1>\d{4}\.|\d{5})"
            r"(?P<v2>\d{4}\.|\d{5})"
            r"(?P<v3>\d{4}\.|\d{5})\s*$",
            re.IGNORECASE
        )
        m = pat_colado.match(linha)
        if m:
            prefixo = m.group("prefixo")
            nova = f"{prefixo}{p5}{m5}{l5}\n"
            if nova != linha:
                return nova, True

        return linha, False

    @staticmethod
    def _agrupar_em_registros(df: pd.DataFrame) -> List[WEOLRegistro]:
        """
        Gera lista de WEOLRegistro ORDENADA por data_previsao, preservando a data
        (para alinhar exatamente com o horizonte de sextas calculado no calendário).
        """
        registros: List[WEOLRegistro] = []
        df = df.copy()
        df["data_previsao"] = pd.to_datetime(df["data_previsao"]).dt.normalize()

        for data_previsao, bloco in df.sort_values("data_previsao").groupby("data_previsao"):
            valores: Dict[str, Dict[str, str]] = {}
            for subs in bloco["subsistema"].unique():
                sub_df = bloco[bloco["subsistema"] == subs]
                pats: Dict[str, str] = {}
                for _, row in sub_df.iterrows():
                    pat = str(row["patamar"]).strip()    # "Pesado", "Medio", "Leve"
                    val = formatar_valor_patamar(row["geracao_prev"])
                    pats[pat] = val
                valores[subs] = pats
            registros.append(WEOLRegistro(data=data_previsao.to_pydatetime(), valores=valores))
        return registros

    def atualizar_dadger_com_weol_arquivo(
        self,
        caminho_dadger: str,
        registros: List[WEOLRegistro],
        hoje: Optional[datetime] = None
    ) -> datetime:
        """
        Atualiza UM arquivo DADGER.
        Retorna a data de referência do MÊS-ALVO (para lógica interna de estágios).
        """
        prox_rev, horizonte, alvo = descobrir_prox_rev(caminho_dadger, hoje)

        # Data dentro do mês-alvo (usada só para dimensionar estágios)
        datas_mes_alvo = [s for (dm, _rv, s) in horizonte if dm == alvo.delta_mes]
        if not datas_mes_alvo:
            raise RuntimeError("Não há sexta correspondente ao mês-alvo no horizonte WEOL.")
        data_ref_mes_alvo = datas_mes_alvo[0]

        total_rv_mes_alvo = contar_rv_do_mes_por_data(data_ref_mes_alvo)

        enc = detectar_codificacao(caminho_dadger)
        with open(caminho_dadger, "r", encoding=enc) as f:
            linhas = f.readlines()

        # EST relativos dentro do arquivo
        est_relativos_no_arquivo = max(0, total_rv_mes_alvo - alvo.rv_idx)

        # Quantos blocos WEOL disponíveis a partir do prox_rev
        max_weol = len(registros) - prox_rev
        passos = min(est_relativos_no_arquivo, max_weol)
        if passos == 0:
            print(f"[WARN] Nada a atualizar em {os.path.basename(caminho_dadger)} (sem passos).")
            return data_ref_mes_alvo

        print(f"[MAP] alvo: delta_mes={alvo.delta_mes} rv={alvo.rv_idx} → EST_relativos=1..{passos}, "
              f"total_rv_mes_alvo={total_rv_mes_alvo}, prox_rev={prox_rev}")

        alteradas = 0

        for n in range(passos):
            # Data alvo exata vinda do horizonte (garante alinhamento correto com o RV)
            dm_n, rv_n, data_sexta_n = horizonte[prox_rev + n]
            reg = _get_registro_por_data(registros, data_sexta_n)
            est_rel = n + 1

            print(f"[ALIGN] WEOL ← {data_sexta_n:%Y-%m-%d} (dm={dm_n}, rv={rv_n})  → EST_rel={est_rel}")

            for i, linha in enumerate(linhas):
                if not self._eh_linha_pq_de_eol(linha):
                    continue

                partes = linha.lstrip().split()
                if len(partes) < 4:
                    continue

                registro = partes[1].upper()  # 'SUL_EOL'|'NE_EOL'|'N_EOL'
                subs_rotulo_pq = registro.replace("_EOL", "")  # 'SUL'|'NE'|'N'
                inv = {v: k for k, v in SUBSISTEMA_PQ_ROTULO.items()}  # "SUL"->"S"
                if subs_rotulo_pq not in inv:
                    continue
                subs_interno = inv[subs_rotulo_pq]

                try:
                    est_linha = int(partes[3])
                except ValueError:
                    continue
                if est_linha != est_rel:
                    continue

                pats = reg.valores.get(subs_interno, {})
                try:
                    pesado = pats["Pesado"]
                    medio  = pats["Medio"]
                    leve   = pats["Leve"]
                except KeyError as e:
                    raise KeyError(f"Patamar ausente para {subs_interno}: {e}")

                antes = linha
                nova, mudou = self._substituir_valores_preservando_layout(
                    linha=linha, pesado=pesado, medio=medio, leve=leve
                )

                if not mudou:
                    # fallback: reconstrói linha com layout calibrado
                    nova = self._montar_linha_pq(
                        original=linha,
                        subsistema_rotulo=subs_rotulo_pq,
                        est=est_rel,
                        pesado=pesado,
                        medio=medio,
                        leve=leve,
                    )

                if nova != antes:
                    linhas[i] = nova
                    alteradas += 1
                    print(f"[PQ] {subs_rotulo_pq:<3} EST={est_rel}  {pesado}/{medio}/{leve}  (alterada)")
                else:
                    print(f"[PQ] {subs_rotulo_pq:<3} EST={est_rel}  (sem alteração - layout?)")

        with open(caminho_dadger, "w", encoding=enc) as f:
            f.writelines(linhas)

        print(f"[OK] Atualizado: {os.path.basename(caminho_dadger)}  → {alteradas} linha(s) PQ alteradas")
        return data_ref_mes_alvo

    @staticmethod
    def copiar_dadger_para_execucao(destino_base: str, caminho_dadger: str, quando: Optional[datetime] = None) -> str:
        """
        Copia o DADGER para pasta destino do **mês e dia da execução**.
        Estrutura: {destino_base}/{MM_NomeMes}/{DD}/arquivo
        """
        if quando is None:
            quando = datetime.today()

        # Locale PT-BR p/ nome do mês (se disponível)
        for loc in ("pt_BR.utf8", "Portuguese_Brazil.1252"):
            try:
                locale.setlocale(locale.LC_TIME, loc)
                break
            except locale.Error:
                continue

        numero_mes = f"{quando.month}"
        nome_mes = quando.strftime("%B")
        dia = f"{quando.day:02d}"

        destino_final = os.path.join(destino_base, f"{numero_mes}_{nome_mes}", dia)
        os.makedirs(destino_final, exist_ok=True)

        shutil.copy(caminho_dadger, destino_final)
        final = os.path.join(destino_final, os.path.basename(caminho_dadger))
        print(f"[OK] Copiado para (execução): {final}")
        return final


# =========================
# Descoberta de arquivos no diretório "in"
# =========================

DADGER_IN_DIR = r"C:\Users\FelipeTartaroPereira\Documents\LIPE\WEOL_AUTO\in"
DESTINO_BASE = r"C:\Users\FelipeTartaroPereira\Urca Energia Participações Ltda\Urca Energia - Geral\_Preços 2025\dadger_rvx_weol"

# novo: out = pasta irmã do "in"
OUT_DIR = os.path.join(os.path.dirname(DADGER_IN_DIR), "out")
os.makedirs(OUT_DIR, exist_ok=True)

# apenas ...dadger.rv0..5 (sem dadger_.rvX)
DADGER_REGEX = re.compile(r".*dadger\.rv([0-5])$", re.IGNORECASE)


def listar_dadgers(diretorio: str) -> List[str]:
    """Lista arquivos no diretório que casam com o padrão de DADGER (somente dadger.rvX)."""
    if not os.path.isdir(diretorio):
        raise NotADirectoryError(f"Diretório não encontrado: {diretorio}")
    arquivos = []
    for nome in os.listdir(diretorio):
        caminho = os.path.join(diretorio, nome)
        if os.path.isfile(caminho) and DADGER_REGEX.match(nome):
            arquivos.append(caminho)
    arquivos.sort(key=lambda p: p.lower())
    return arquivos


# =========================
# Execução
# =========================
if __name__ == "__main__":
    updater = WEOLDadgerUpdater(connection_string=config.CONNECTION_STRING_URCA)

    # 1) Carrega WEOL (D-1) e agrupa em 5 registros (uma sexta por registro) com data preservada
    df_weol = updater.carregar_weol()
    registros_weol = updater._agrupar_em_registros(df_weol)
    if len(registros_weol) < 1:
        raise RuntimeError("WEOL sem registros agregáveis (data_previsao).")

    # 2) Varre todos os DADGERs do diretório "in"
    dadgers = listar_dadgers(DADGER_IN_DIR)
    if not dadgers:
        raise FileNotFoundError(f"Nenhum DADGER encontrado em: {DADGER_IN_DIR}")

    print(f"[INFO] Encontrados {len(dadgers)} arquivo(s) DADGER em '{DADGER_IN_DIR}'.")

    # 3) Atualiza cada arquivo e copia:
    #    - para a árvore por **data de execução** (mês/dia atuais)
    #    - e para \out (flat)
    exec_agora = datetime.today()
    for caminho in dadgers:
        try:
            _data_mes_alvo = updater.atualizar_dadger_com_weol_arquivo(
                caminho_dadger=caminho,
                registros=registros_weol,
                hoje=None
            )
            # cópia por mês/dia da **execução**
            updater.copiar_dadger_para_execucao(
                destino_base=DESTINO_BASE,
                caminho_dadger=caminho,
                quando=exec_agora
            )
            # cópia extra para \out (flat)
            updater.copiar_para_out(
                out_dir=OUT_DIR,
                caminho_dadger=caminho
            )

        except Exception as e:
            print(f"[ERRO] Falha ao processar '{os.path.basename(caminho)}': {e}")
