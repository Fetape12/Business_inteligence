# webhook.py
from __future__ import annotations

import io
import json
from dataclasses import dataclass
from datetime import date
from typing import Any, Mapping, Union

import requests

from utils import parse_dd_mm_yyyy, parse_iso_datetime, extract_date_from_filename


@dataclass
class WebhookPayload:
    url: str
    file_date: date


def parse_webhook_json(payload: Union[str, Mapping[str, Any]]) -> WebhookPayload:
    """
    Aceita:
      - string JSON (antes)
      - dict já parseado (ex.: json_response = req.get_json())
    """
    if isinstance(payload, Mapping):
        obj = payload
    else:
        obj = json.loads(payload)

    if "url" not in obj or not obj["url"]:
        raise ValueError("Payload não contém 'url'.")

    d = (
        parse_dd_mm_yyyy(obj.get("dataProduto", ""))  # "02/09/2025"
        or parse_iso_datetime(obj.get("periodicidade", ""))  # "2025-09-02T00:00:00"
        or extract_date_from_filename(obj.get("url", ""))  # fallback extraindo da URL
    )
    if not d:
        raise ValueError("Não foi possível inferir a data a partir do payload/URL.")
    return WebhookPayload(url=obj["url"], file_date=d)


def download_ipdo(url: str, timeout: int = 60) -> io.BytesIO:
    headers = {"User-Agent": "urca-ipdo-loader/1.0"}
    r = requests.get(url, headers=headers, timeout=timeout)
    r.raise_for_status()
    return io.BytesIO(r.content)
