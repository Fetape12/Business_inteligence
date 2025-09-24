# run_ipdo.py
# Runner simples mantendo a arquitetura solicitada.
# - Usa TEST_JSON embutido quando rodado sem argumentos (VSCode Run)
# - Aceita --webhook-json / --webhook-stdin / --excel (legado)
# - Fornece helper run_from_json_response(json_response) para uso em webhooks (Azure/Flask/etc)

from __future__ import annotations

import argparse
import io
import os
import json

from pipeline import load_ipdo_posto, LoadParams
from webhook import parse_webhook_json, download_ipdo
from utils import extract_date_from_filename

from settings import (
    START_ROW, END_ROW, USECOLS, DEBUG_DUMPS, DEFAULT_ALIASES_PATH
)

# JSON de teste embutido (usado se rodar sem argumentos)
TEST_JSON = r'{"nome":"IPDO Edit\u00e1vel","processo":"Opera\u00e7\u00e3o em Tempo Real","dataProduto":"02/09/2025","macroProcesso":"Opera\u00e7\u00e3o do Sistema","periodicidade":"2025-09-02T00:00:00","periodicidadeFinal":"2025-09-02T23:59:59","url":"https://apps08.ons.org.br/ONS.Sintegre.Proxy/webhook?token=eyJ0eXAiOiJKV1QiLCJhbGciOiJIUzI1NiJ9.eyJVUkwiOiJodHRwczovL3NpbnRlZ3JlLm9ucy5vcmcuYnIvc2l0ZXMvNy8zOS9Qcm9kdXRvcy8xNTYvSVBETy0wMi0wOS0yMDI1Lnhsc20iLCJ1c2VybmFtZSI6ImVyaW5hbGRvIiwibm9tZVByb2R1dG8iOiJJUERPIEVkaXTDoXZlbCIsIklzRmlsZSI6IlRydWUiLCJpc3MiOiJodHRwOi8vbG9jYWwub25zLm9yZy5iciIsImF1ZCI6Imh0dHA6Ly9sb2NhbC5vbnMub3JnLmJyIiwiZXhwIjoxNzU2OTg3OTc0LCJuYmYiOjE3NTY5MDEzMzR9.qdhsPAT2PrDp8Q3ypxSDTbYPrv1qAz04UDhLBUxop3s"}'

# Opcional: aliases embutidos (nome IPDO -> nome canônico do banco)
EMBEDDED_ALIASES = {
  "Amador Aguiar 1": "C. BRANCO 1",
  "S. do Facão": "S. FACÃO",
  "M. Moraes": "M.MORAES",
  "A. Vermelha": "A.VERMELHA",
  "P. Estrela": "P.ESTRELA",
  "Barra Bonita": "B. BONITA",
  "Três Irmãos": "TRES IRMAOS",
  "Gov. J. Canet Jr": "MAUÁ",
  "I. Solteira": "ILHA SOLTEIRA",
  "S. Branca": "STA. BRANCA",
  "Sta. Clara": "STA CLARA PR",
  "Jordão": "JORDAO",
  "G. B. Munhoz": "FOZ DO AREIA",
  "G. Ney Braga": "SEGREDO",
  "S. Santiago": "S.SANTIAGO",
  "Campos Novos": "C. NOVOS",
  "Quebra Queixo": "Q. QUEIXO",
  "Barra Grande": "B. GRANDE",
  "G. P. Souza": "C.CACHOEIRA",
  "Serra da Mesa": "S. MESA",
  "Peixe Angical": "PEIXE ANGIC",
  "Luiz Gonzaga": "ITAPARICA",
  "Pedra do Cavalo": "P.CAVALO",
  "B. Esperança": "B.ESPERANÇA"
}


def parse_args():
    p = argparse.ArgumentParser(description="Runner IPDO (modular).")
    src = p.add_mutually_exclusive_group(required=False)
    src.add_argument("--webhook-json", help="Caminho para arquivo JSON do webhook.")
    src.add_argument("--webhook-stdin", action="store_true", help="Lê JSON do webhook do STDIN.")
    src.add_argument("--excel", help="(Legado) Caminho local para .xlsm/.xlsx (infere data do nome).")

    p.add_argument("--sheet", default="auto")
    p.add_argument("--start-row", type=int, default=START_ROW)
    p.add_argument("--end-row", type=int, default=END_ROW)
    p.add_argument("--usecols", default=USECOLS)
    p.add_argument("--replace", action="store_true")
    p.add_argument("--no-upsert", action="store_true")
    p.add_argument("--debug", action="store_true")
    p.add_argument("--aliases", default=DEFAULT_ALIASES_PATH, help="JSON opcional de aliases.")
    p.add_argument("--no-embedded", action="store_true", help="Não usar o TEST_JSON embutido quando sem args.")
    return p.parse_args()


def run_from_json_response(json_response: dict, *,
                           sheet="auto",
                           start_row=START_ROW, end_row=END_ROW, usecols=USECOLS,
                           replace=False, upsert=True, debug=DEBUG_DUMPS,
                           aliases_path=DEFAULT_ALIASES_PATH, embedded_aliases=EMBEDDED_ALIASES):
    """
    Use quando já tiver o dict do webhook (ex.: json_response = req.get_json()).
    """
    # parse_webhook_json já aceita dict; fallback para string se necessário
    try:
        payload = parse_webhook_json(json_response)
    except TypeError:
        payload = parse_webhook_json(json.dumps(json_response))

    bio = download_ipdo(payload.url)
    params = LoadParams(
        excel_source=io.BytesIO(bio.getvalue()),
        file_date=payload.file_date,
        aliases_path=aliases_path,
        embedded_aliases=embedded_aliases,
        sheet_name=sheet,
        start_row=start_row,
        end_row=end_row,
        usecols=usecols,
        replace_table=replace,
        upsert_by_day=upsert,
        debug=debug,
    )
    load_ipdo_posto(params)


def main():
    args = parse_args()

    # Sem args: usa TEST_JSON embutido (modo VSCode/Run)
    if len(os.sys.argv) == 1 and not args.no_embedded:
        print("[info] Rodando com JSON embutido (modo VSCode/Run).")
        payload = parse_webhook_json(TEST_JSON)
        bio = download_ipdo(payload.url)
        params = LoadParams(
            excel_source=io.BytesIO(bio.getvalue()),
            file_date=payload.file_date,
            aliases_path=args.aliases,
            embedded_aliases=EMBEDDED_ALIASES,
            sheet_name="auto",
            start_row=START_ROW,
            end_row=END_ROW,
            usecols=USECOLS,
            replace_table=False,
            upsert_by_day=True,
            debug=True if DEBUG_DUMPS else args.debug
        )
        load_ipdo_posto(params)
        return

    # Com args:
    sheet = int(args.sheet) if isinstance(args.sheet, str) and args.sheet.isdigit() else args.sheet

    if args.webhook_json:
        with open(args.webhook_json, "r", encoding="utf-8") as f:
            payload = parse_webhook_json(f.read())
        bio = download_ipdo(payload.url)
        params = LoadParams(
            excel_source=io.BytesIO(bio.getvalue()),
            file_date=payload.file_date,
            aliases_path=args.aliases,
            embedded_aliases=EMBEDDED_ALIASES,
            sheet_name=sheet,
            start_row=args.start_row,
            end_row=args.end_row,
            usecols=args.usecols,
            replace_table=args.replace,
            upsert_by_day=(not args.no_upsert),
            debug=args.debug
        )
        load_ipdo_posto(params)
        return

    if args.webhook_stdin:
        # Lê o JSON bruto, transforma em dict e usa o helper unificado
        json_response = json.loads(input())
        run_from_json_response(
            json_response,
            sheet=sheet,
            start_row=args.start_row,
            end_row=args.end_row,
            usecols=args.usecols,
            replace=args.replace,
            upsert=(not args.no_upsert),
            debug=args.debug,
            aliases_path=args.aliases,
            embedded_aliases=EMBEDDED_ALIASES
        )
        return

    if args.excel:
        fd = extract_date_from_filename(args.excel)
        if not fd:
            raise RuntimeError("Arquivo local sem data no nome (DD-MM-YYYY). Use --webhook-json/--webhook-stdin ou rode sem args.")
        params = LoadParams(
            excel_source=args.excel,
            file_date=fd,
            aliases_path=args.aliases,
            embedded_aliases=EMBEDDED_ALIASES,
            sheet_name=sheet,
            start_row=args.start_row,
            end_row=args.end_row,
            usecols=args.usecols,
            replace_table=args.replace,
            upsert_by_day=(not args.no_upsert),
            debug=args.debug
        )
        load_ipdo_posto(params)
        return

    # Fallback: STDIN (se passou flags mas não fonte)
    print("[info] Lendo payload JSON do STDIN...")
    json_response = json.loads(input())
    run_from_json_response(
        json_response,
        sheet=sheet,
        start_row=args.start_row,
        end_row=args.end_row,
        usecols=args.usecols,
        replace=args.replace,
        upsert=(not args.no_upsert),
        debug=args.debug,
        aliases_path=args.aliases,
        embedded_aliases=EMBEDDED_ALIASES
    )


if __name__ == "__main__":
    main()
