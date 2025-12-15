# -*- coding: utf-8 -*-
"""
Atualização de DADGER com WEOL (Urca) — versão organizada e comentada.

Principais melhorias:
- Organização em classe (WEOLDadgerUpdater) com responsabilidades claras.
- Tipagem, docstrings e mensagens de log mais explícitas.
- Correção do uso de calendar.monthrange(ano, mes).
- Utilidades de datas e formatação centralizadas.
- Mapeamento seguro de subsistemas e patamares.
- Construção da linha PQ de forma determinística, evitando concatenações confusas.
- Cópia do DADGER para pasta-destino com estrutura mês/dia (locale PT-BR).
"""

from __future__ import annotations

import os
import shutil
import calendar
import locale
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Dict, List, Tuple, Optional

import chardet
import pandas as pd
from sqlalchemy import create_engine, text

import config


# =========================
# Utilidades de Datas
# =========================

def gerar_datas(input_date: str) -> Tuple[str, str]:
    """
    Recebe data 'YYYYMMDD' e devolve duas datas (D+4, D+39) no mesmo formato.
    """
    d = datetime.strptime(input_date, "%Y%m%d")
    return (d + timedelta(days=4)).strftime("%Y%m%d"), (d + timedelta(days=39)).strftime("%Y%m%d")


def contar_rv(data_ddmmaa: str) -> int:
    """
    Conta quantos estágios semanais (sextas-feiras) existem no mês da data.
    Regra histórica: se o último dia do mês NÃO for sexta-feira, considera-se 1 estágio a mais.
    """
    d = datetime.strptime(data_ddmmaa, "%d/%m/%Y")
    ano, mes = d.year, d.month

    # Conta sextas-feiras do mês
    _, ultimo_dia = calendar.monthrange(ano, mes)  # (weekday_do_primeiro_dia, qtd_dias)
    sextas = sum(1 for dia in range(1, ultimo_dia + 1) if calendar.weekday(ano, mes, dia) == 4)

    # Se o último dia do mês NÃO for sexta, soma 1 estágio
    ultimo_weekday = datetime(ano, mes, ultimo_dia).weekday()
    if ultimo_weekday != 4:
        sextas += 1

    return sextas


def proximo_sabado(data: datetime) -> datetime:
    """
    Retorna o próximo sábado após 'data' (se já for sábado, retorna o sábado seguinte).
    """
    delta = (5 - data.weekday()) % 7
    if delta == 0:
        delta = 7
    return data + timedelta(days=delta)


# =========================
# Utilidades de Arquivo / Texto
# =========================

def detectar_codificacao(caminho_arquivo: str) -> str:
    """
    Detecta a codificação de um arquivo via chardet.
    """
    with open(caminho_arquivo, "rb") as f:
        enc = chardet.detect(f.read()).get("encoding") or "utf-8"
    print(f"[INFO] Codificação detectada: {enc}")
    return enc


def formatar_valor_patamar(valor: str | int | float) -> str:
    """
    Formata valores dos patamares para largura de 5 caracteres:
    - Se < 10000: 4 dígitos + ponto (ex.: 123 -> '0123.')
    - Se >= 10000: 5 dígitos sem ponto (ex.: 12345 -> '12345')
    Observação: o WEOL vem com uma casa decimal; aqui usamos parte inteira conforme lógica original.
    """
    v = int(str(valor).split(".")[0])
    if v < 10000:
        return f"{v:04d}."
    return f"{v:05d}"


# =========================
# Domínio: Atualizador de DADGER com WEOL
# =========================

SUBSISTEMA_MAP = {2: "S", 3: "NE", 4: "N"}          # id_subsistema -> rótulo interno
SUBSISTEMA_PQ_ROTULO = {"S": "SUL", "NE": "NE", "N": "N"}  # rótulo interno -> rótulo que aparece no DADGER (registro PQ)


@dataclass
class WEOLRegistro:
    """
    Estrutura com valores por subsistema e patamar para um dado RVx.
    Exemplo:
    valores["S"]["Pesado"] = '1234.'   (já formatado)
    """
    valores: Dict[str, Dict[str, str]]  # subsistema -> {patamar: valor_formatado}


class WEOLDadgerUpdater:
    """
    Responsável por:
    1) Ler WEOL do banco (data_publicacao = D-1).
    2) Calcular rótulos de RV por semana operativa (rv0, rv1, ...).
    3) Organizar valores por RVx e subsistema/patamar.
    4) Substituir linhas 'PQ' do DADGER conforme estágio (est) e subsistema.
    5) Copiar DADGER para repositório datado (mês/dia).
    """

    def __init__(self, connection_string: str):
        self._engine = create_engine(connection_string)

    def carregar_weol(self, data_publicacao: Optional[datetime] = None) -> pd.DataFrame:
        """
        Carrega tabela urca.weol referente a data_publicacao (default: hoje-1).
        """
        if data_publicacao is None:
            data_publicacao = datetime.today() - timedelta(days=1)
        data_str = data_publicacao.strftime("%Y-%m-%d")

        query = text(f"SELECT * FROM urca.weol WHERE data_publicacao = '{data_str}'")
        with self._engine.begin() as conn:
            df = pd.read_sql(query, conn)

        if df.empty:
            raise RuntimeError(f"Nenhum registro WEOL encontrado para data_publicacao={data_str}.")

        # Tipagem/normalização de datas
        if not pd.api.types.is_datetime64_any_dtype(df.get("data_previsao")):
            df["data_previsao"] = pd.to_datetime(df["data_previsao"])

        # Subsistema mapeado
        df["subsistema"] = df["id_subsistema"].map(SUBSISTEMA_MAP)
        if df["subsistema"].isna().any():
            faltantes = df.loc[df["subsistema"].isna(), "id_subsistema"].unique().tolist()
            raise ValueError(f"id_subsistema sem mapeamento: {faltantes}")

        return df

    @staticmethod
    def _rotulo_semana_operativa(dt: pd.Timestamp) -> str:
        """
        Converte data fim da semana em rótulo 'YYYY-MM-S{n}' e RV = S{n}-1 -> rv{n-1}
        """
        ano = dt.strftime("%Y")
        mes = dt.strftime("%m")
        semana_num = (dt.day - 1) // 7 + 1
        return f"{ano}-{mes}-S{semana_num}"

    def _anotar_rvx(self, df: pd.DataFrame) -> pd.DataFrame:
        """
        Adiciona coluna 'RVX' ao WEOL com base na 'data_previsao'.
        Regra: RV é (nº da semana operativa - 1).
        """
        semanas = df["data_previsao"].tolist()
        rotulos_semana = [self._rotulo_semana_operativa(fim) for fim in semanas]
        rv_nums = [int(r.split("-")[2].replace("S", "")) - 1 for r in rotulos_semana]
        rv_labels = [f"rv{i}" for i in rv_nums]

        # Atribuição por ordem (preserva cardinalidade de df)
        df = df.copy()
        df["Semana_Operativa"] = rotulos_semana
        df["RVX"] = rv_labels
        return df

    @staticmethod
    def _agrupar_por_rvx(df: pd.DataFrame) -> List[WEOLRegistro]:
        """
        Constrói uma lista de WEOLRegistro (um por RVX), contendo valores por subsistema/patamar.
        """
        registros: List[WEOLRegistro] = []

        # para cada combinação de RVX e data_previsao (ordem cronológica)
        for (rvx, data_prev), bloco in df.sort_values("data_previsao").groupby(["RVX", "data_previsao"]):
            valores: Dict[str, Dict[str, str]] = {}

            # por subsistema
            for subs in bloco["subsistema"].unique():
                sub_df = bloco[bloco["subsistema"] == subs]
                # patamares esperados: Pesado, Medio, Leve (ajuste se necessário)
                patamares = {}
                for _, row in sub_df.iterrows():
                    pat = str(row["patamar"]).strip()          # "Pesado", "Medio", "Leve"
                    ger = row["geracao_prev"]                   # float
                    patamares[pat] = formatar_valor_patamar(ger)

                valores[subs] = patamares

            registros.append(WEOLRegistro(valores=valores))

        return registros

    @staticmethod
    def _montar_linha_pq(original: str,
                         subsistema_rotulo: str,
                         est: int,
                         pesado: str,
                         medio: str,
                         leve: str) -> str:
        """
        Reconstrói uma linha 'PQ' mantendo campos obrigatórios e alinhamentos simples.
        Formato-alvo:
        PQ  {SUBSISTEMA_ROTULO}_EOL  {COD?}   {EST}   {PESADO}{MEDIO}{LEVE}\n
        Observação: o DADGER PQ tem colunas fixas; aqui seguimos aproximação estável e legível.
        """

        # Divide pelo espaço para isolar os 4 primeiros tokens (PQ, registro, cod, est).
        partes = original.rstrip("\n").split()
        if len(partes) < 4:
            # fallback: reconstroi do zero com est e valores
            registro = f"{subsistema_rotulo}_EOL"
            cod = "0"
        else:
            # PQ, registro, cod, est
            registro = partes[1]
            cod = partes[2]

        # Ajusta registro para o subsistema correto
        registro = f"{subsistema_rotulo}_EOL"

        # Monta com espaçamentos previsíveis
        # Notas:
        # - est é inteiro (estágio)
        # - valores já vêm com largura de 5 cada (ex.: '0123.'), então podem ser colados em sequência
        linha = f"PQ  {registro:<12} {cod:>3}   {est:<2}   {pesado}{medio}{leve}\n"
        return linha

    def atualizar_dadger_com_weol(
        self,
        caminho_dadger: str,
        codificacao: Optional[str] = None,
        prox_rev: int = 0
    ) -> None:
        """
        Atualiza linhas 'PQ' do DADGER com valores do WEOL por RV.
        - prox_rev: deslocamento para começar a aplicar a partir de rv{prox_rev}.
        """
        df = self.carregar_weol()
        df = self._anotar_rvx(df)

        # total de RVs do mês (com a regra da última sexta)
        data_referencia = df["data_previsao"].iloc[0].strftime("%d/%m/%Y")
        total_rv_mes = contar_rv(data_referencia)

        registros = self._agrupar_por_rvx(df)

        if codificacao is None:
            codificacao = detectar_codificacao(caminho_dadger)

        with open(caminho_dadger, "r", encoding=codificacao) as f:
            linhas = f.readlines()

        # Itera estágios esperados no mês conforme arquivo alvo (rv0..rvK)
        # n: 0 -> rv0, 1 -> rv1...
        for n in range(total_rv_mes - int(caminho_dadger.strip()[-1]) + 1):
            idx = n + prox_rev
            if idx >= len(registros):
                print(f"[WARN] Não há WEOLRegistro suficiente para rv{idx}. Parando a atualização.")
                break

            reg = registros[idx]

            # percorre linhas e substitui PQ pertinentes
            for i, linha in enumerate(linhas):
                if not linha.startswith("PQ"):
                    continue

                partes = linha.split()
                if len(partes) < 4:
                    continue

                # Ex.: registro: "SUL_EOL", "NE_EOL", "N_EOL"
                registro = partes[1]
                if not registro.endswith("_EOL"):
                    continue

                # Subsistema no DADGER: SUL, NE, N
                subs_rotulo_pq = registro.replace("_EOL", "")
                # Converte de rótulo PQ para rótulo interno (S, NE, N)
                # (map invertido)
                inv = {v: k for k, v in SUBSISTEMA_PQ_ROTULO.items()}
                if subs_rotulo_pq not in inv:
                    continue
                subs_interno = inv[subs_rotulo_pq]

                # estágio da linha
                try:
                    est_linha = int(partes[3])
                except ValueError:
                    continue

                # Só atualiza a linha cujo estágio coincide com (n+1) do ciclo
                if est_linha != (n + 1):
                    continue

                # Recupera valores por patamar
                patamares = reg.valores.get(subs_interno, {})
                try:
                    pesado = patamares["Pesado"]
                    medio = patamares["Medio"]
                    leve = patamares["Leve"]
                except KeyError as e:
                    raise KeyError(f"Patamar ausente em WEOL para {subs_interno}: {e}")

                # Reconstrói a linha PQ de forma determinística
                nova = self._montar_linha_pq(
                    original=linha,
                    subsistema_rotulo=SUBSISTEMA_PQ_ROTULO[subs_interno],
                    est=est_linha,
                    pesado=pesado,
                    medio=medio,
                    leve=leve,
                )
                linhas[i] = nova

        with open(caminho_dadger, "w", encoding=codificacao) as f:
            f.writelines(linhas)

        print("[OK] Arquivo DADGER atualizado com sucesso.")

    @staticmethod
    def copiar_dadger(destino_base: str, caminho_dadger: str) -> str:
        """
        Copia o DADGER para pasta destino estruturada por mês/dia (PT-BR).
        Retorna o caminho final.
        """
        # Locale PT-BR para mostrar nome do mês
        try:
            locale.setlocale(locale.LC_TIME, "pt_BR.utf8")
        except locale.Error:
            # fallback silencioso (alguns Windows usam "Portuguese_Brazil.1252")
            try:
                locale.setlocale(locale.LC_TIME, "Portuguese_Brazil.1252")
            except locale.Error:
                pass

        mes_nome = datetime.today().strftime("%B")
        dia = datetime.today().strftime("%d")
        numero_mes = str(datetime.today().month)

        destino_final = os.path.join(destino_base, f"{numero_mes}_{mes_nome}", dia)
        os.makedirs(destino_final, exist_ok=True)

        shutil.copy(caminho_dadger, destino_final)
        caminho_copiado = os.path.join(destino_final, os.path.basename(caminho_dadger))
        print(f"[OK] DADGER copiado para: {caminho_copiado}")
        return caminho_copiado


# =========================
# Execução (exemplo)
# =========================

if __name__ == "__main__":
    # Ajuste os caminhos conforme sua máquina
    DADGER_PATH = r"C:\Users\FelipeTartaroPereira\Documents\LIPE\WEOL_AUTO\in\dadger.rv0"
    DESTINO_BASE = r"C:\Users\FelipeTartaroPereira\Urca Energia Participações Ltda\Urca Energia - Geral\_Preços 2025\dadger_rvx_weol"

    updater = WEOLDadgerUpdater(connection_string=config.CONNECTION_STRING_URCA)
    codif = detectar_codificacao(DADGER_PATH)
    updater.atualizar_dadger_com_weol(
        caminho_dadger=DADGER_PATH,
        codificacao=codif,
        prox_rev=1
    )

    # Copia o arquivo atualizado para o repositório com estrutura mês/dia
    updater.copiar_dadger(destino_base=DESTINO_BASE, caminho_dadger=DADGER_PATH)
