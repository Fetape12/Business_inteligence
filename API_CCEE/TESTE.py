import os
import re
import logging
import pathlib
import tempfile
import requests
import pandas as pd
from zipfile import ZipFile
from typing import Dict, List, Any, Optional

logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")

HOST = "https://dadosabertos.ccee.org.br"
API  = "/api/3/action"
TARGET_CEG = "PCH.PH.SC.003047-3"
OUT_XLSX   = os.path.join(os.getcwd(), f"{TARGET_CEG}_infomercado_hits.xlsx")

# -------- normalizadores / helpers --------
_CEG_TAIL_RE = re.compile(r"^(.*-)(\d+)\.(\d+)$")
def norm_ceg_for_join(value: object) -> str:
    s = str(value or "").strip().upper()
    m = _CEG_TAIL_RE.match(s)
    if m:
        head, a, b = m.group(1), m.group(2), m.group(3)
        try:
            s = f"{head}{int(a)}.{int(b)}"  # '-X.0Y' -> '-X.Y'
        except Exception:
            pass
    return s

ALIASES_CEG = [
    "CEG", "CEG DO EMPREENDIMENTO", "CEG_EMPREENDEDIMENTO", "CODCEG",
    "CODIGO CEG", "COD CEG", "COD_CEG", "CEG EMPREENDIMENTO"
]

def pick_col(df: pd.DataFrame, aliases: List[str]) -> Optional[str]:
    m = {c.lower().strip(): c for c in df.columns}
    for a in aliases:
        if a.lower() in m:
            return m[a.lower()]
    # tentativa por "contém"
    for c in df.columns:
        cl = c.lower()
        for a in aliases:
            if a.lower() in cl:
                return c
    return None

INVALID_SHEET_CHARS = r'[:\\/?*\[\]]'
def safe_sheet_name(name: str, used: set) -> str:
    base = re.sub(INVALID_SHEET_CHARS, "_", name)
    if len(base) > 31:  # Excel sheet limit
        base = base[:31]
    candidate = base or "Sheet"
    i = 1
    while candidate in used:
        suffix = f"_{i}"
        cut = 31 - len(suffix)
        candidate = (base[:cut] if cut > 0 else base[:31]) + suffix
        i += 1
    used.add(candidate)
    return candidate

# -------- CKAN client --------
class CKAN:
    def __init__(self, host: str, api: str, download_dir: Optional[str] = None):
        self.base_api = f"{host.rstrip('/')}/{api.strip('/')}/"
        self.session = requests.Session()
        self.session.headers.update({"User-Agent": "Infomercado-PCH-Extractor/1.0"})
        self.tmpdir = download_dir or os.path.join(tempfile.gettempdir(), tempfile.mkdtemp())
        pathlib.Path(self.tmpdir).mkdir(parents=True, exist_ok=True)
        logging.info("Diretório temporário: %s", self.tmpdir)

    def _action_get(self, action: str, params: Dict[str, Any] = None) -> Dict[str, Any]:
        url = self.base_api + action
        resp = self.session.get(url, params=params or {}, timeout=120)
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
        r = self.session.get(url, timeout=300)
        r.raise_for_status()
        fname = os.path.basename((url.split("?")[0] or "arquivo").strip("/")) or "arquivo.csv"
        path = os.path.join(self.tmpdir, fname)
        with open(path, "wb") as f:
            f.write(r.content)
        return path

# -------- leitura de CSV (com tentativas) --------
def read_csv_auto(path: str) -> pd.DataFrame:
    last_err = None
    for enc in ("latin1", "utf-8", "cp1252"):
        for sep in (";", ","):
            try:
                df = pd.read_csv(path, sep=sep, encoding=enc)
                if df.shape[1] > 1:
                    return df
            except Exception as e:
                last_err = e
    raise last_err if last_err else RuntimeError(f"Falha ao ler CSV: {path}")

# -------- processamento por arquivo --------
def filter_csv_by_ceg(path_csv: str, target_ceg: str) -> pd.DataFrame:
    df = read_csv_auto(path_csv)
    col_ceg = pick_col(df, ALIASES_CEG)
    if not col_ceg:
        return pd.DataFrame()
    key = df[col_ceg].map(norm_ceg_for_join)
    mask = key == norm_ceg_for_join(target_ceg)
    return df[mask].copy()

def process_resource_csv_or_zip(client: CKAN, url: str, package_id: str, resource_name: str, target_ceg: str):
    """
    Baixa o recurso (CSV ou ZIP de CSV), retorna lista de tuplas:
    (sheet_name_base, dataframe_filtrado, fonte_arquivo)
    Apaga os arquivos locais após processar.
    """
    outputs = []
    local = client.download(url)
    try:
        if local.lower().endswith(".zip"):
            with ZipFile(local) as z:
                csv_names = [n for n in z.namelist() if n.lower().endswith(".csv")]
                if not csv_names:
                    return outputs  # nada a fazer
                for name in csv_names:
                    extracted = os.path.join(client.tmpdir, os.path.basename(name))
                    # extrai
                    with z.open(name) as src, open(extracted, "wb") as dst:
                        dst.write(src.read())
                    try:
                        dff = filter_csv_by_ceg(extracted, target_ceg)
                        if not dff.empty:
                            base = os.path.splitext(os.path.basename(name))[0]
                            # meta úteis
                            dff["_package_id"] = package_id
                            dff["_resource_name"] = resource_name
                            dff["_url"] = url
                            dff["_arquivo"] = os.path.basename(name)
                            outputs.append((base, dff, extracted))
                    finally:
                        # apagar CSV extraído
                        try: os.remove(extracted)
                        except Exception: pass
        elif local.lower().endswith(".csv"):
            dff = filter_csv_by_ceg(local, target_ceg)
            if not dff.empty:
                base = os.path.splitext(os.path.basename(local))[0]
                dff["_package_id"] = package_id
                dff["_resource_name"] = resource_name
                dff["_url"] = url
                dff["_arquivo"] = os.path.basename(local)
                outputs.append((base, dff, local))
        # outros formatos são ignorados neste pipeline (foco em CSV/ZIP)
        return outputs
    finally:
        # apaga o arquivo original (CSV ou ZIP)
        try: os.remove(local)
        except Exception: pass

# -------- pipeline principal --------
def main():
    client = CKAN(HOST, API)
    target = TARGET_CEG

    pkg_ids = client.package_list()
    logging.info("Pacotes encontrados: %d", len(pkg_ids))

    hits: List[tuple] = []
    total_resources = 0

    for i, pid in enumerate(pkg_ids, 1):
        try:
            p = client.package_show(pid)
        except Exception as e:
            logging.warning("[%d/%d] Falha em package_show(%s): %s", i, len(pkg_ids), pid, e)
            continue

        for r in p.get("resources", []):
            fmt = (r.get("format") or "").upper()
            if fmt not in {"CSV", "ZIP"}:
                continue  # foco no pipeline solicitado
            total_resources += 1
            url = r.get("url")
            res_name = r.get("name") or ""
            try:
                outs = process_resource_csv_or_zip(client, url, p.get("name"), res_name, target)
                hits.extend(outs)
                if outs:
                    logging.info("Match em %s | %s", p.get("name"), res_name)
            except Exception as e:
                logging.warning("Recurso com erro (%s): %s", url, e)

    if not hits:
        logging.warning("Nenhuma linha com CEG %s encontrada em CSV/ZIP.", target)

    # escrever Excel: uma aba por arquivo fonte
    used = set()
    resumo_rows = []
    with pd.ExcelWriter(OUT_XLSX, engine="xlsxwriter") as xw:
        for base, dff, fonte_path in hits:
            sheet = safe_sheet_name(base, used)
            resumo_rows.append({
                "sheet": sheet,
                "arquivo": dff["_arquivo"].iloc[0],
                "package_id": dff["_package_id"].iloc[0],
                "resource_name": dff["_resource_name"].iloc[0],
                "url": dff["_url"].iloc[0],
                "linhas": len(dff)
            })
            # ordenar colunas: meta ao final
            meta_cols = ["_package_id","_resource_name","_url","_arquivo"]
            cols = [c for c in dff.columns if c not in meta_cols] + meta_cols
            dff[cols].to_excel(xw, sheet_name=sheet, index=False)

        pd.DataFrame(resumo_rows).to_excel(xw, sheet_name="Resumo", index=False)

    logging.info("Feito! Recursos CSV/ZIP varridos: %d | arquivos com match: %d", total_resources, len(resumo_rows))
    print(f"Planilha gerada: {OUT_XLSX}")

if __name__ == "__main__":
    main()
