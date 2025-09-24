# aliases.py
from __future__ import annotations
import json
from utils import normalize_name

def load_aliases_map(path: str | None) -> dict[str, str]:
    if not path:
        return {}
    try:
        with open(path, "r", encoding="utf-8") as f:
            raw = json.load(f)
    except FileNotFoundError:
        print(f"[info] Arquivo de aliases não encontrado: {path} (seguindo sem aliases)")
        return {}
    except Exception as e:
        print(f"[warn] Falha ao ler aliases em {path}: {e} (seguindo sem aliases)")
        return {}

    aliases: dict[str, str] = {}
    for ipdo_name, canonical_db_name in raw.items():
        key = normalize_name(ipdo_name)
        aliases[key] = str(canonical_db_name).strip()
    return aliases
