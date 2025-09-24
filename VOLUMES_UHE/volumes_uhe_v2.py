# volumes_uhe_prompt.py
# Script simples com entradas via prompt.
# - Projeta volume por posto usando RDH (Volume Percentual) em janela configurável.
# - Opcional: mistura com IPDO (ontem) por posto (peso 0..1).
# - Opcional: usa niveis_dessem (hoje) quando existir; fallback para modelo quando não existir.
# - Itaipu: conversão nível->% (cotas).
# - Atualiza volume_uhe_atualizado.csv e copia para pasta datada.

from __future__ import annotations
import os, shutil, locale
from pathlib import Path
from datetime import datetime, timedelta
from typing import Dict, Optional

import numpy as np
import pandas as pd
from sklearn.linear_model import LinearRegression
from sqlalchemy import create_engine, text

import config  # deve expor CONNECTION_STRING_URCA

# =======================
# Caminhos e parâmetros
# =======================
FOLDER_PATH = Path(r"C:\Users\FelipeTartaroPereira\Documents\LIPE\VOLUMES_UHE")
EXCEL_RESERVATORIOS = FOLDER_PATH / "RESERVATORIOS.xlsx"
CSV_ENTRADA = FOLDER_PATH / "volume_uhe.csv"
CSV_SAIDA = FOLDER_PATH / "volume_uhe_atualizado.csv"
DESTINO_BASE_DADGER = Path(
    r"C:\Users\FelipeTartaroPereira\Urca Energia Participações Ltda\Urca Energia - Geral\_Preços 2025\dadger_rvx_weol"
)

# Mapeamento RDH -> DECOMP
MAP_RDH_TO_DECOMP: Dict[int, int] = {
    1: 1, 6: 6, 7: 7, 14: 14, 17: 17, 18: 18, 251: 21, 22: 20, 24: 24, 25: 25,
    206: 26, 207: 27, 205: 29, 209: 30, 31: 31, 33: 33, 237: 37, 240: 40, 243: 43,
    34: 34, 47: 47, 49: 49, 61: 61, 117: 117, 118: 118, 120: 120, 121: 121,
    122: 122, 123: 123, 202: 124, 263: 135, 255: 148, 155: 155, 156: 156,
    158: 162, 23: 203, 270: 251, 257: 257, 145: 276, 227: 227, 278: 278,
    279: 279, 99: 290, 247: 311, 57: 57, 71: 71, 73: 73, 74: 74, 76: 76,
    77: 77, 215: 86, 89: 89, 88: 88, 216: 90, 217: 91, 93: 93, 286: 95,
    110: 110, 111: 111, 115: 115, 169: 169, 172: 172, 254: 189, 190: 190,
    277: 272, 275: 275, 269: 277, 266: 66  # Itaipu
}
ITAIPU_RDH = 266
ITAIPU_DECOMP = MAP_RDH_TO_DECOMP[ITAIPU_RDH]
ITAIPU_COTA_MAX = 220.3
ITAIPU_COTA_MIN = 219.0

# =======================
# Utilidades de data
# =======================
def hoje() -> pd.Timestamp:
    return pd.to_datetime(datetime.today().date())

def ontem() -> pd.Timestamp:
    return hoje() - pd.Timedelta(days=1)

def proximo_sabado(ref: Optional[pd.Timestamp] = None) -> pd.Timestamp:
    ref = hoje() if ref is None else pd.to_datetime(ref)
    # weekday(): 0=seg ... 5=sáb 6=dom
    dias = (5 - ref.weekday() + 7) % 7
    return ref + pd.Timedelta(days=dias)

def parse_date_safe(s: str) -> Optional[pd.Timestamp]:
    try:
        return pd.to_datetime(s).normalize()
    except Exception:
        return None

# =======================
# Entradas via prompt
# =======================
def escolher_janela_rdh() -> tuple[pd.Timestamp, pd.Timestamp]:
    print("\n== Janela de dados RDH ==")
    print("1) Usar últimos 2 dias anteriores (padrão)")
    print("2) Usar N dias anteriores (ex.: 3 -> de hoje-3 até ontem)")
    print("3) Informar datas explícitas (YYYY-MM-DD a YYYY-MM-DD)")
    op = input("Escolha [1/2/3]: ").strip() or "1"

    if op == "2":
        n_str = input("Quantos dias anteriores? (ex.: 3, 4, 5): ").strip()
        try:
            n = max(2, int(n_str))
        except:
            n = 2
        data_fim = ontem()
        data_ini = hoje() - pd.Timedelta(days=n)
        return data_ini, data_fim

    if op == "3":
        d_ini = parse_date_safe(input("Data inicial (YYYY-MM-DD): ").strip())
        d_fim = parse_date_safe(input("Data final   (YYYY-MM-DD): ").strip())
        if d_ini is None or d_fim is None or d_ini > d_fim:
            print("[warn] Datas inválidas; usando padrão (últimos 2 dias).")
            return hoje() - pd.Timedelta(days=2), ontem()
        return d_ini, d_fim

    # padrão
    return hoje() - pd.Timedelta(days=2), ontem()

def escolher_data_alvo() -> pd.Timestamp:
    print("\n== Data-alvo da projeção ==")
    print("1) Próximo sábado (padrão)")
    print("2) Informar uma data (YYYY-MM-DD)")
    op = input("Escolha [1/2]: ").strip() or "1"
    if op == "2":
        d = parse_date_safe(input("Data-alvo (YYYY-MM-DD): ").strip())
        if d is not None:
            return d
        print("[warn] Data inválida; usando próximo sábado.")
    return proximo_sabado()

def escolher_ipdo() -> tuple[bool, float]:
    print("\n== IPDO (ontem) ==")
    usa = (input("Deseja misturar IPDO de ontem? [s/N]: ").strip().lower() or "n") == "s"
    peso = 0.0
    if usa:
        try:
            peso = float(input("Peso do IPDO (0..1), ex. 0.3: ").strip() or "0.3")
        except:
            peso = 0.3
        peso = max(0.0, min(1.0, peso))
    return usa, peso

def escolher_niveis() -> bool:
    print("\n== NÍVEIS DESSEM (hoje) ==")
    return (input("Usar niveis_dessem de HOJE quando existir? [s/N]: ").strip().lower() or "n") == "s"

# =======================
# Banco: carregamentos
# =======================
def carregar_rdh(engine, data_ini: pd.Timestamp, data_fim: pd.Timestamp) -> pd.DataFrame:
    q = text("""
        SELECT cod_posto, data, valor
        FROM urca.rdh
        WHERE tipo = 'Volume Percentual'
          AND data BETWEEN :ini AND :fim
    """)
    df = pd.read_sql(q, engine, params={"ini": data_ini.date(), "fim": data_fim.date()})
    df["data"] = pd.to_datetime(df["data"])
    return df

def carregar_rdh_itaipu_nivel(engine, data_ini: pd.Timestamp, data_fim: pd.Timestamp) -> pd.DataFrame:
    q = text("""
        SELECT cod_posto, data, valor
        FROM urca.rdh
        WHERE tipo = 'nivel'
          AND cod_posto = :cod
          AND data BETWEEN :ini AND :fim
    """)
    df = pd.read_sql(q, engine, params={"cod": ITAIPU_RDH, "ini": data_ini.date(), "fim": data_fim.date()})
    df["data"] = pd.to_datetime(df["data"])
    return df

def carregar_ipdo_ontem(engine) -> pd.DataFrame:
    q = text("""
        SELECT cod_decomp, CAST(data AS date) AS data, AVG(valor) AS ipdo_prev
        FROM urca.ipdo_posto
        WHERE CAST(data AS date) = :d
        GROUP BY cod_decomp, CAST(data AS date)
    """)
    return pd.read_sql(q, engine, params={"d": ontem().date()})

def carregar_niveis_hoje(engine) -> pd.DataFrame:
    q = text("""
        SELECT cod_decomp, CAST(data AS date) AS data, COALESCE(nivel, valor) AS nivel
        FROM urca.niveis_dessem
        WHERE CAST(data AS date) = :d
    """)
    return pd.read_sql(q, engine, params={"d": hoje().date()})

# =======================
# Excel base
# =======================
def carregar_excel_reservatorios(path: Path) -> pd.DataFrame:
    df = pd.read_excel(path)
    # Garante nomes das colunas: 1ª = cod_posto ; 6ª = tipo_posto
    df = df.rename(columns={df.columns[0]: "cod_posto", df.columns[5]: "tipo_posto"})
    return df

# =======================
# Projeção por posto (simples)
# =======================
def projetar_por_posto(
    df_rdh: pd.DataFrame,
    df_excel: pd.DataFrame,
    data_alvo: pd.Timestamp,
    df_rdh_itaipu_nivel: pd.DataFrame,
    usar_ipdo: bool,
    peso_ipdo: float,
    usar_niveis: bool,
    df_ipdo: Optional[pd.DataFrame] = None,
    df_niveis: Optional[pd.DataFrame] = None,
) -> Dict[int, float]:
    tipo_by_decomp = dict(zip(df_excel["cod_posto"], df_excel["tipo_posto"]))

    ipdo_map = {}
    if usar_ipdo and df_ipdo is not None and not df_ipdo.empty:
        ipdo_map = dict(zip(df_ipdo["cod_decomp"], df_ipdo["ipdo_prev"]))

    nivel_map = {}
    if usar_niveis and df_niveis is not None and not df_niveis.empty:
        nivel_map = dict(zip(df_niveis["cod_decomp"], df_niveis["nivel"]))

    # Preparar modelo de nível p/ Itaipu (fallback)
    modelo_itaipu = None
    if not df_rdh_itaipu_nivel.empty:
        dfi = df_rdh_itaipu_nivel.sort_values("data").copy()
        dfi["dias"] = (dfi["data"] - dfi["data"].min()).dt.days
        if len(dfi) >= 2:
            modelo_itaipu = LinearRegression().fit(dfi[["dias"]], dfi["valor"].values)

    usados_niveis, usados_modelo = [], []
    previsoes: Dict[int, float] = {}

    for cod_rdh, grupo in df_rdh.groupby("cod_posto"):
        if cod_rdh not in MAP_RDH_TO_DECOMP:
            continue
        cod_decomp = MAP_RDH_TO_DECOMP[cod_rdh]

        grupo = grupo.sort_values("data").copy()
        grupo["dias"] = (grupo["data"] - grupo["data"].min()).dt.days

        # Modelo linear simples no tempo
        valor_prev = 0.0
        if len(grupo) >= 2:
            X = grupo[["dias"]]
            y = grupo["valor"].values
            modelo = LinearRegression().fit(X, y)
            dias = int((pd.to_datetime(data_alvo) - grupo["data"].min()).days)
            valor_prev = float(modelo.predict([[dias]])[0])

        # Regra fio d’água (zera), exceto Itaipu
        tipo = (tipo_by_decomp.get(cod_decomp, "") or "").strip().lower()
        if tipo == "fio d'água" and cod_rdh != ITAIPU_RDH:
            valor_prev = 0.0

        # NIVEIS DESSEM quando existir para o posto (prioridade)
        if usar_niveis and (cod_decomp in nivel_map):
            nivel_hoje = float(nivel_map[cod_decomp])
            if cod_decomp == ITAIPU_DECOMP:
                if nivel_hoje <= ITAIPU_COTA_MIN:
                    valor_prev = 0.0
                else:
                    valor_prev = (nivel_hoje / ITAIPU_COTA_MAX) * 100.0
            else:
                # usa direto; se quiser conversão, acrescentar curvas no futuro
                valor_prev = nivel_hoje
            usados_niveis.append(cod_decomp)

        # Fallback para Itaipu via tendência de nível RDH se não houve niveis_dessem
        elif cod_rdh == ITAIPU_RDH and modelo_itaipu is not None:
            dfi = df_rdh_itaipu_nivel.sort_values("data").copy()
            dias_i = int((pd.to_datetime(data_alvo) - dfi["data"].min()).days)
            nivel_prev = float(modelo_itaipu.predict([[dias_i]])[0])
            if nivel_prev <= ITAIPU_COTA_MIN:
                valor_prev = 0.0
            else:
                valor_prev = (nivel_prev / ITAIPU_COTA_MAX) * 100.0
            usados_modelo.append(cod_decomp)
        else:
            usados_modelo.append(cod_decomp)

        # Mistura com IPDO (ontem), se habilitado
        if usar_ipdo and (cod_decomp in ipdo_map):
            ipdo_y = float(ipdo_map[cod_decomp])
            w = max(0.0, min(1.0, float(peso_ipdo)))
            valor_prev = (1 - w) * valor_prev + w * ipdo_y

        previsoes[cod_decomp] = round(float(valor_prev), 2)

    if usados_niveis:
        print(f"[info] niveis_dessem usados em {len(usados_niveis)} posto(s): {sorted(set(usados_niveis))}")
    if usados_modelo:
        print(f"[info] fallback por modelo em {len(usados_modelo)} posto(s): {sorted(set(usados_modelo))}")

    return previsoes

# =======================
# Escrita de arquivos
# =======================
def atualizar_volume_csv(entrada: Path, saida: Path, mapa_vol: Dict[int, float]) -> None:
    with open(entrada, "r", encoding="utf-8") as f:
        linhas = f.readlines()

    with open(saida, "w", encoding="utf-8") as f:
        for i, linha in enumerate(linhas):
            partes = linha.strip().split(";")
            if i == 0 or i == len(linhas) - 1:
                f.write(linha)
                continue

            if len(partes) == 3:
                cod_posto, volume, tipo = partes
                try:
                    cod = int(cod_posto)
                except:
                    f.write(linha)
                    continue
                if cod in mapa_vol:
                    novo = str(mapa_vol[cod]).replace(".", ",")
                    f.write(f"{cod_posto};{novo};{tipo}\n")
                else:
                    f.write(linha)
            else:
                f.write(linha)

def copiar_para_destino(destino_base: Path, arquivo: Path) -> None:
    try:
        locale.setlocale(locale.LC_TIME, "pt_BR.utf8")
    except Exception:
        pass
    mes_nome = datetime.today().strftime("%B")
    dia = datetime.today().strftime("%d")
    mes_num = str(datetime.today().month)

    destino = destino_base / f"{mes_num}_{mes_nome}" / dia
    destino.mkdir(parents=True, exist_ok=True)
    shutil.copy(str(arquivo), str(destino))
    print(f"[ok] Copiado para: {destino}")

# =======================
# Main
# =======================
def main():
    print("=== Projeção de Volumes por Posto (RDH/IPDO/NÍVEIS) ===")
    data_ini, data_fim = escolher_janela_rdh()
    data_alvo = escolher_data_alvo()
    usar_ipdo, peso_ipdo = escolher_ipdo()
    usar_niveis = escolher_niveis()

    print(f"\n[info] Janela RDH: {data_ini.date()} -> {data_fim.date()}")
    print(f"[info] Data-alvo: {data_alvo.date()}")
    print(f"[info] IPDO: usar={usar_ipdo} peso={peso_ipdo}")
    print(f"[info] NÍVEIS: usar={usar_niveis}\n")

    engine = create_engine(config.CONNECTION_STRING_URCA)

    with engine.begin() as conn:
        df_rdh = carregar_rdh(conn, data_ini, data_fim)
        df_rdh_it_nivel = carregar_rdh_itaipu_nivel(conn, data_ini, data_fim)

        df_ipdo = carregar_ipdo_ontem(conn) if usar_ipdo else pd.DataFrame()
        df_niveis = carregar_niveis_hoje(conn) if usar_niveis else pd.DataFrame()

    if df_rdh.empty:
        raise RuntimeError("Sem dados RDH na janela escolhida.")

    df_excel = carregar_excel_reservatorios(EXCEL_RESERVATORIOS)

    previsoes = projetar_por_posto(
        df_rdh=df_rdh,
        df_excel=df_excel,
        data_alvo=data_alvo,
        df_rdh_itaipu_nivel=df_rdh_it_nivel,
        usar_ipdo=usar_ipdo,
        peso_ipdo=peso_ipdo,
        usar_niveis=usar_niveis,
        df_ipdo=df_ipdo if not df_ipdo.empty else None,
        df_niveis=df_niveis if not df_niveis.empty else None,
    )

    # Aplicar no Excel base (apenas para referência/log)
    df_excel["VOLUME"] = df_excel["cod_posto"].map(previsoes).fillna(0.0).astype(float).round(2)

    # Atualizar CSV do DADGER
    atualizar_volume_csv(CSV_ENTRADA, CSV_SAIDA, previsoes)

    # Copiar para destino datado
    copiar_para_destino(DESTINO_BASE_DADGER, CSV_SAIDA)

    print("\n[ok] Processamento concluído.")

if __name__ == "__main__":
    main()
