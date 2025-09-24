# local_dessem.py — compatível com Python 3.9
import io
import json
import re
from datetime import datetime, date
from typing import List, Tuple, Dict, Optional

import requests
from openpyxl import load_workbook

from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine

import config  # deve expor CONNECTION_STRING_URCA

# Chave de upsert (só documentação; não é usada diretamente no código)
UPSERT_KEYS = ("cod_decomp", "data")

def _parse_date_ddmmyyyy(s: str) -> date:
    return datetime.strptime(s.strip(), "%d/%m/%Y").date()

def _to_float_maybe_comma(s: str) -> Optional[float]:
    if s is None:
        return None
    if isinstance(s, (int, float)):
        return float(s)
    s = str(s).strip()
    if not s:
        return None
    # troca vírgula por ponto, remove separador de milhar
    s = s.replace(".", "").replace(",", ".")
    try:
        return float(s)
    except ValueError:
        return None

def _normalize_name(s: str) -> str:
    # Normaliza para comparar Excel x nome_Dessem do banco
    return re.sub(r"\s+", " ", str(s).strip()).casefold()

# =========================
# Banco de dados
# =========================

def get_engine() -> Engine:
    return create_engine(
        config.CONNECTION_STRING_URCA,
        fast_executemany=True,  # pyodbc optimization
    )

def ensure_table(engine: Engine) -> None:
    """
    Cria a tabela [urca].[niveis_dessem] se não existir.
    """
    ddl = text(
        """
        IF NOT EXISTS (
            SELECT 1
            FROM sys.tables t
            JOIN sys.schemas s ON s.schema_id = t.schema_id
            WHERE t.name = 'niveis_dessem' AND s.name = 'urca'
        )
        BEGIN
            CREATE TABLE urca.niveis_dessem (
                id           BIGINT IDENTITY(1,1) PRIMARY KEY,
                cod_decomp   INT           NOT NULL,
                nome_decomp  NVARCHAR(255) NOT NULL,
                nivel        FLOAT         NULL,
                data         DATE          NOT NULL,
                dt_cadastro  DATETIME2     NOT NULL DEFAULT SYSDATETIME()
            );
            CREATE UNIQUE INDEX UX_niveis_dessem_cod_data
                ON urca.niveis_dessem (cod_decomp, data);
        END
        """
    )
    with engine.begin() as conn:
        conn.execute(ddl)

def load_nome_posto_map(engine: Engine) -> Dict[str, Tuple[int, str]]:
    """
    Carrega mapeamento nome_Dessem -> (cod_decomp, nome_decomp)
    Retorna dict com chave normalizada por _normalize_name.
    """
    REF_TABLE = "urca.nome_posto"
    sql = text(
        f"""
        SELECT
            cod_decomp,
            nome_decomp,
            nome_Dessem
        FROM {REF_TABLE}
        """
    )
    mapping: Dict[str, Tuple[int, str]] = {}
    with engine.begin() as conn:
        rows = conn.execute(sql).fetchall()
        for r in rows:
            cod_decomp = int(r.cod_decomp)
            nome_decomp = str(r.nome_decomp)
            nome_dessem = str(r.nome_Dessem)
            mapping[_normalize_name(nome_dessem)] = (cod_decomp, nome_decomp)
    return mapping

def upsert_niveis(engine: Engine, rows: List[Tuple[int, str, Optional[float], date]]) -> int:
    """
    Faz MERGE por (cod_decomp, data). Se já existe, atualiza nivel; senão, insere.
    rows: lista de tuplas (cod_decomp, nome_decomp, nivel, data)
    """
    DEST_TABLE = "urca.niveis_dessem"

    if not rows:
        return 0

    with engine.begin() as conn:
        conn.execute(text("IF OBJECT_ID('tempdb..#niveis_upsert') IS NOT NULL DROP TABLE #niveis_upsert;"))
        conn.execute(text("""
            CREATE TABLE #niveis_upsert (
                cod_decomp  INT NOT NULL,
                nome_decomp NVARCHAR(255) NOT NULL,
                nivel       FLOAT NULL,
                data        DATE NOT NULL
            );
        """))

        insert_sql = text("""
            INSERT INTO #niveis_upsert (cod_decomp, nome_decomp, nivel, data)
            VALUES (:cod_decomp, :nome_decomp, :nivel, :data)
        """)
        conn.execute(insert_sql, [
            {"cod_decomp": r[0], "nome_decomp": r[1], "nivel": r[2], "data": r[3]}
            for r in rows
        ])

        merge_sql = text(f"""
            MERGE {DEST_TABLE} AS tgt
            USING #niveis_upsert AS src
                ON tgt.cod_decomp = src.cod_decomp AND tgt.data = src.data
            WHEN MATCHED THEN
                UPDATE SET
                    tgt.nivel = src.nivel
            WHEN NOT MATCHED BY TARGET THEN
                INSERT (cod_decomp, nome_decomp, nivel, data)
                VALUES (src.cod_decomp, src.nome_decomp, src.nivel, src.data)
            ;
        """)
        conn.execute(merge_sql)
        return len(rows)

# =========================
# XLSX
# =========================

def download_xlsx(url: str) -> bytes:
    r = requests.get(url, timeout=60)
    r.raise_for_status()
    return r.content

def parse_xlsx_for_posto_nivel(xlsx_bytes: bytes) -> List[Tuple[str, Optional[float]]]:
    """
    Lê (nome_posto, nivel) do XLSX (coluna B e L a partir da linha 7)
    até encontrar linhas vazias consecutivas.
    """
    START_ROW = 7
    COL_POSTO = 2  # B
    COL_NIVEL = 12 # L

    wb = load_workbook(io.BytesIO(xlsx_bytes), data_only=True)
    ws = wb.active

    items: List[Tuple[str, Optional[float]]] = []
    blanks_in_a_row = 0
    row = START_ROW

    while True:
        nome = ws.cell(row=row, column=COL_POSTO).value
        nivel = ws.cell(row=row, column=COL_NIVEL).value

        nome_s = (str(nome).strip() if nome is not None else "")
        if not nome_s and (nivel is None or str(nivel).strip() == ""):
            blanks_in_a_row += 1
            if blanks_in_a_row >= 10:
                break
            row += 1
            continue

        blanks_in_a_row = 0

        if nome_s:
            nivel_f = _to_float_maybe_comma(nivel)
            items.append((nome_s, nivel_f))

        row += 1

    return items

# =========================
# Orquestração
# =========================

def process_payload(json_response: dict) -> dict:
    """
    Orquestra o fluxo:
    - lê dataProduto
    - baixa e parseia XLSX
    - junta com tabela de referência
    - upsert na tabela de destino
    Retorna um resumo (dict) com contagens.
    """
    data_produto = _parse_date_ddmmyyyy(json_response["dataProduto"])
    url = json_response["url"]
    xlsx_bytes = download_xlsx(url)

    pares = parse_xlsx_for_posto_nivel(xlsx_bytes)  # [(nome_excel, nivel), ...]

    engine = get_engine()
    ensure_table(engine)
    ref_map = load_nome_posto_map(engine)  # chave normalizada do nome_Dessem

    upsert_rows: List[Tuple[int, str, Optional[float], date]] = []
    sem_mapeamento: List[str] = []

    for nome_excel, nivel in pares:
        key = _normalize_name(nome_excel)
        if key not in ref_map:
            sem_mapeamento.append(nome_excel)
            continue
        cod_decomp, nome_decomp = ref_map[key]
        upsert_rows.append((cod_decomp, nome_decomp, nivel, data_produto))

    affected = upsert_niveis(engine, upsert_rows)

    return {
        "dataProduto": data_produto.isoformat(),
        "lidos_xlsx": len(pares),
        "mapeados": len(upsert_rows),
        "sem_mapeamento": sorted(set(sem_mapeamento)),
        "upsert_enviados": len(upsert_rows),
        "upsert_efetivo_estimado": affected,
    }

# Fallback local (opcional)
TEST_JSON = {"nome": "N\u00edveis de Partida para o DESSEM", "processo": "Programa\u00e7\u00e3o di\u00e1ria da opera\u00e7\u00e3o", "dataProduto": "04/09/2025", "macroProcesso": "Programa\u00e7\u00e3o da Opera\u00e7\u00e3o", "periodicidade": "2025-09-04T00:00:00", "periodicidadeFinal": "2025-09-04T23:59:59", "url": "https://apps08.ons.org.br/ONS.Sintegre.Proxy/webhook?token=eyJ0eXAiOiJKV1QiLCJhbGciOiJIUzI1NiJ9.eyJVUkwiOiJodHRwczovL3NpbnRlZ3JlLm9ucy5vcmcuYnIvc2l0ZXMvOS81MS9Qcm9kdXRvcy81MTgvTlAwNDA5MjAyNS54bHN4IiwidXNlcm5hbWUiOiJlcmluYWxkbyIsIm5vbWVQcm9kdXRvIjoiTsOtdmVpcyBkZSBQYXJ0aWRhIHBhcmEgbyBERVNTRU0iLCJJc0ZpbGUiOiJUcnVlIiwiaXNzIjoiaHR0cDovL2xvY2FsLm9ucy5vcmcuYnIiLCJhdWQiOiJodHRwOi8vbG9jYWwub25zLm9yZy5iciIsImV4cCI6MTc1NzA3NDQ5NywibmJmIjoxNzU2OTg3ODU3fQ.eW9KH72FMjugvrCeJ2SZJKh94cnn_9XzoKFCA_ySBoE"}


def att_niveis_dessem(req=None):
    """
    - Se usado como Azure Function HTTP Trigger, `req` virá do runtime
      e terá `get_json()`.
    - Se rodar local, usa TEST_JSON como fallback.
    """
    try:
        if req is not None and hasattr(req, "get_json"):
            json_response = req.get_json()
        else:
            print("req vazio — usando TEST_JSON")
            json_response = TEST_JSON

        result = process_payload(json_response)
        print(json.dumps(result, ensure_ascii=False, indent=2, default=str))
        return result

    except Exception as e:
        msg = {"error": str(e)}
        print(json.dumps(msg, ensure_ascii=False))
        return msg

if __name__ == "__main__":
    att_niveis_dessem()
