import os
import re
import logging
import pathlib
import tempfile
import requests
import pandas as pd
from zipfile import ZipFile
from typing import Dict, List, Any, Optional, Tuple, Iterable

# ========================= CONFIG =========================
HOST = "https://dadosabertos.ccee.org.br"
API  = "/api/3/action"

TARGETS_RAW = [
    "SALTO VOLTAO",
    "SALTO VOLTÃO",
    "Salto Voltao",
    "Salto Voltão"
]
    # "PCH.PH.SC.003047-3",
    # "PCH.PH.SC.003047-3.01",
    # "PCH.PH.SC.003047-3.1",
OUT_XLSX = os.path.join(os.getcwd(), f"{TARGETS_RAW[0]}_infomercado_hits.xlsx")

LOGLEVEL = logging.INFO
logging.basicConfig(level=LOGLEVEL, format="%(levelname)s: %(message)s")

# ========================= HELPERS =========================
# Normaliza '-X.0Y' -> '-X.Y' e remove zeros à esquerda em X/Y finais (aplicado a strings completas)
_CEG_TAIL_RE = re.compile(r"^(.*-)(\d+)\.(\d+)$")
def norm_ceg_full(value: object) -> str:
    s = str(value or "").strip().upper()
    m = _CEG_TAIL_RE.match(s)
    if m:
        head, a, b = m.group(1), m.group(2), m.group(3)
        try:
            s = f"{head}{int(a)}.{int(b)}"
        except Exception:
            pass
    return s

# Também tentamos normalizar *dentro* de um texto (ex.: "...PCH.PH...-3.01;...") -> "...-3.1..."
INLINE_ZERO_RE = re.compile(r"-(\d+)\.0(\d)\b")
def inline_norm(s: str) -> str:
    return INLINE_ZERO_RE.sub(r"-\1.\2", s)

TARGETS = {norm_ceg_full(t) for t in TARGETS_RAW}
TARGETS_UP = {t.upper() for t in TARGETS} | {t.upper() for t in TARGETS_RAW}

INVALID_SHEET_CHARS = r'[:\\/?*\[\]]'
def safe_sheet_name(name: str, used: set) -> str:
    base = re.sub(INVALID_SHEET_CHARS, "_", name)
    if len(base) > 31:
        base = base[:31]
    cand = base or "Sheet"
    i = 1
    while cand in used:
        suf = f"_{i}"
        cut = 31 - len(suf)
        cand = (base[:cut] if cut > 0 else base[:31]) + suf
        i += 1
    used.add(cand)
    return cand

def infer_ext_from_url(url: str) -> str:
    p = (url.split("?")[0] or "").lower()
    for ext in (".csv",".xlsx",".xls",".zip"):
        if p.endswith(ext):
            return ext
    return os.path.splitext(p)[1]  # pode retornar ""

# -------- leitura de arquivos --------
def read_csv_auto(path: str) -> pd.DataFrame:
    last_err = None
    for enc in ("latin1","utf-8","cp1252"):
        for sep in ("; ", ";", ","):
            try:
                df = pd.read_csv(path, sep=sep, encoding=enc)
                if df.shape[1] > 1:
                    return df
            except Exception as e:
                last_err = e
    raise last_err if last_err else RuntimeError(f"Falha ao ler CSV: {path}")

def read_excel_all_sheets(path: str) -> Dict[str, pd.DataFrame]:
    # Lê TODAS as planilhas do Excel
    book = pd.read_excel(path, sheet_name=None)
    # Garante DataFrame mesmo se alguma sheet vier vazia
    return {k: (v if isinstance(v, pd.DataFrame) else pd.DataFrame(v)) for k, v in book.items()}

# -------- busca por targets em TODAS as colunas --------
def series_contains_targets_anycell(s: pd.Series, targets_up: Iterable[str]) -> bool:
    # converte cada valor para string maiúscula e checa substring
    for v in s.values:
        text = str(v or "").upper()
        if any(t in text for t in targets_up):
            return True
        # tenta normalização inline (-X.0Y -> -X.Y) e checa de novo
        text2 = inline_norm(text)
        if text2 != text and any(t in text2 for t in targets_up):
            return True
    return False

def df_filter_rows_anycolumn(df: pd.DataFrame, targets_up: Iterable[str]) -> pd.DataFrame:
    if df is None or df.empty:
        return pd.DataFrame()
    mask = df.apply(lambda row: series_contains_targets_anycell(row, targets_up), axis=1)
    return df[mask].copy()

# ========================= CKAN CLIENT =========================
class CKAN:
    def __init__(self, host: str, api: str):
        self.base_api = f"{host.rstrip('/')}/{api.strip('/')}/"
        self.session = requests.Session()
        self.session.headers.update({"User-Agent": "Infomercado-CEG-Scanner/1.2"})
        self.tmpdir = os.path.join(tempfile.gettempdir(), tempfile.mkdtemp())
        pathlib.Path(self.tmpdir).mkdir(parents=True, exist_ok=True)
        logging.info("Diretório temporário: %s", self.tmpdir)

    def _action_get(self, action: str, params: Dict[str, Any] = None) -> Dict[str, Any]:
        url = self.base_api + action
        resp = self.session.get(url, params=params or {}, timeout=180)
        resp.raise_for_status()
        data = resp.json()
        if not data.get("success", False):
            raise RuntimeError(f"Falha em {action}: {data}")
        return data["result"]

    def package_list(self) -> List[str]:
        return self._action_get("package_list")

    def package_show(self, pid: str) -> Dict[str, Any]:
        return self._action_get("package_show", params={"id": pid})

    def download(self, url: str) -> str:
        r = self.session.get(url, timeout=600)
        r.raise_for_status()
        fname = os.path.basename((url.split("?")[0] or "arquivo").strip("/")) or "arquivo"
        path = os.path.join(self.tmpdir, fname)
        with open(path, "wb") as f:
            f.write(r.content)
        return path

# ========================= CORE SCAN =========================
def process_zip(zip_path: str, package_id: str, resource_name: str, url: str) -> List[Tuple[str, pd.DataFrame]]:
    hits = []
    with ZipFile(zip_path) as z:
        members = [n for n in z.namelist() if n.lower().endswith((".csv",".xlsx",".xls"))]
        logging.info("  ZIP contém %d arquivo(s) elegíveis", len(members))
        for name in members:
            logging.info("  • ZIP entry: %s", name)
            out_path = os.path.join(os.path.dirname(zip_path), os.path.basename(name))
            # extrai
            with z.open(name) as src, open(out_path, "wb") as dst:
                dst.write(src.read())
            try:
                if out_path.lower().endswith(".csv"):
                    df = read_csv_auto(out_path)
                    logging.info("    CSV lido: %s | linhas=%s cols=%s", os.path.basename(name), len(df), len(df.columns))
                    dff = df_filter_rows_anycolumn(df, TARGETS_UP)
                    if dff.empty:
                        logging.info("    - 0 linha(s) contendo targets em qualquer coluna.")
                    else:
                        logging.info("    -> %d linha(s) contendo targets.", len(dff))
                        dff["_package_id"]   = package_id
                        dff["_resource_name"] = resource_name
                        dff["_url"]          = url
                        dff["_arquivo"]      = os.path.basename(name)
                        base = os.path.splitext(os.path.basename(name))[0]
                        hits.append((base, dff))
                else:  # xlsx/xls
                    sheets = read_excel_all_sheets(out_path)
                    for sh_name, df in sheets.items():
                        logging.info("    Excel sheet: %s | linhas=%s cols=%s", sh_name, len(df), len(df.columns))
                        if df is None or df.empty:
                            continue
                        dff = df_filter_rows_anycolumn(df, TARGETS_UP)
                        if dff.empty:
                            logging.info("      - sheet sem matches.")
                        else:
                            logging.info("      -> %d linha(s) contendo targets.", len(dff))
                            dff["_package_id"]   = package_id
                            dff["_resource_name"] = resource_name
                            dff["_url"]          = url
                            dff["_arquivo"]      = f"{os.path.basename(name)}::{sh_name}"
                            base = f"{os.path.splitext(os.path.basename(name))[0]}__{sh_name}"
                            hits.append((base, dff))
            except Exception as e:
                logging.warning("    ! erro ao ler entry %s: %s", name, e)
            finally:
                try: os.remove(out_path)
                except Exception: pass
    return hits

def process_resource(client: CKAN, package_id: str, resource: Dict[str, Any]) -> List[Tuple[str, pd.DataFrame]]:
    hits = []
    fmt = (resource.get("format") or "").upper()
    url = resource.get("url")
    res_name = resource.get("name") or ""
    ext = infer_ext_from_url(url)
    logging.info("  Recurso: %s | formato: %s | ext/url: %s", res_name, fmt or "-", ext or "-")
    path = None
    try:
        path = client.download(url)
        logging.info("    baixado: %s", os.path.basename(path))
        if path.lower().endswith(".zip") or ext == ".zip" or fmt == "ZIP":
            hits.extend(process_zip(path, package_id, res_name, url))
        elif path.lower().endswith(".csv") or ext == ".csv" or fmt == "CSV":
            df = read_csv_auto(path)
            logging.info("    CSV lido: %s | linhas=%s cols=%s", os.path.basename(path), len(df), len(df.columns))
            dff = df_filter_rows_anycolumn(df, TARGETS_UP)
            if dff.empty:
                logging.info("    - 0 linha(s) contendo targets em qualquer coluna.")
            else:
                logging.info("    -> %d linha(s) contendo targets.", len(dff))
                dff["_package_id"]   = package_id
                dff["_resource_name"] = res_name
                dff["_url"]          = url
                dff["_arquivo"]      = os.path.basename(path)
                base = os.path.splitext(os.path.basename(path))[0]
                hits.append((base, dff))
        elif path.lower().endswith((".xlsx",".xls")) or ext in (".xlsx",".xls") or fmt in {"XLSX","XLS"}:
            sheets = read_excel_all_sheets(path)
            for sh_name, df in sheets.items():
                logging.info("    Excel sheet: %s | linhas=%s cols=%s", sh_name, len(df), len(df.columns))
                if df is None or df.empty:
                    continue
                dff = df_filter_rows_anycolumn(df, TARGETS_UP)
                if dff.empty:
                    logging.info("      - sheet sem matches.")
                else:
                    logging.info("      -> %d linha(s) contendo targets.", len(dff))
                    dff["_package_id"]   = package_id
                    dff["_resource_name"] = res_name
                    dff["_url"]          = url
                    dff["_arquivo"]      = f"{os.path.basename(path)}::{sh_name}"
                    base = f"{os.path.splitext(os.path.basename(path))[0]}__{sh_name}"
                    hits.append((base, dff))
        else:
            logging.info("    - formato ignorado.")
    except Exception as e:
        logging.warning("    ! erro no recurso (%s): %s", url, e)
    finally:
        if path:
            try:
                os.remove(path)
                logging.debug("    arquivo removido: %s", os.path.basename(path))
            except Exception:
                pass
    return hits

def main():
    logging.info("Targets (raw): %s", ", ".join(TARGETS_RAW))
    logging.info("Targets (check, upper+norm): %s", ", ".join(sorted(TARGETS_UP)))
    client = CKAN(HOST, API)
    pkg_ids = client.package_list()
    logging.info("Total de pacotes: %d", len(pkg_ids))

    total_resources = 0
    total_files_with_hits = 0
    total_rows_hit = 0
    hits_info: List[Dict[str, Any]] = []
    sheet_used = set()

    with pd.ExcelWriter(OUT_XLSX, engine="xlsxwriter") as xw:
        for idx, pid in enumerate(pkg_ids, 1):
            try:
                p = client.package_show(pid)
            except Exception as e:
                logging.warning("[%d/%d] Falha em package_show(%s): %s", idx, len(pkg_ids), pid, e)
                continue

            resources = p.get("resources", []) or []
            logging.info("[%d/%d] Pacote: %s | %s | %d recurso(s)", idx, len(pkg_ids), p.get("name"), p.get("title"), len(resources))

            for r in resources:
                total_resources += 1
                outs = process_resource(client, p.get("name"), r)
                for base, dff in outs:
                    total_files_with_hits += 1
                    total_rows_hit += len(dff)
                    sheet = safe_sheet_name(base, sheet_used)
                    meta_cols = ["_package_id","_resource_name","_url","_arquivo"]
                    cols = [c for c in dff.columns if c not in meta_cols] + meta_cols
                    dff[cols].to_excel(xw, sheet_name=sheet, index=False)
                    hits_info.append({
                        "sheet": sheet,
                        "arquivo": dff["_arquivo"].iloc[0],
                        "package_id": dff["_package_id"].iloc[0],
                        "resource_name": dff["_resource_name"].iloc[0],
                        "url": dff["_url"].iloc[0],
                        "linhas": len(dff)
                    })

        # resumo
        resumo = pd.DataFrame(hits_info)
        resumo.to_excel(xw, sheet_name="Resumo", index=False)

    logging.info("SCAN CONCLUÍDO.")
    logging.info("Packages: %d | Resources: %d | Arquivos com match: %d | Linhas totais: %d",
                 len(pkg_ids), total_resources, total_files_with_hits, total_rows_hit)
    print(f"Planilha gerada: {OUT_XLSX}")

if __name__ == "__main__":
    main()
