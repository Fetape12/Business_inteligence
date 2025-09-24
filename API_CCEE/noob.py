# ccee_pull_catalogo_fix.py
import os
import re
import json
import logging
import pathlib
import requests
import tempfile
import pandas as pd
from typing import List, Dict, Any, Optional
from zipfile import ZipFile

logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")

class Informercado:
    def __init__(self, host: str, api: str):
        self.host = host.rstrip("/")
        self.api = api.strip("/")
        self.base_api = f"{self.host}/{self.api}/"
        self.path = os.path.join(tempfile.gettempdir(), tempfile.mkdtemp())
        pathlib.Path(self.path).mkdir(parents=True, exist_ok=True)
        logging.info("Diretório para downloads: %s", self.path)
        self.session = requests.Session()
        self.session.headers.update({"User-Agent": "Informercado/1.1 (+catalogo)"})

    # ---------- CKAN helpers ----------
    def _action_get(self, action: str, params: Dict[str, Any] = None) -> Dict[str, Any]:
        url = self.base_api + action
        resp = self.session.get(url, params=params or {}, timeout=120)
        resp.raise_for_status()
        data = resp.json()
        if not data.get("success", False):
            raise RuntimeError(f"Falha em {action}: {data}")
        return data["result"]

    def listar_packages(self) -> List[str]:
        return self._action_get("package_list")

    def detalhar_pacote(self, package_id: str) -> Dict[str, Any]:
        return self._action_get("package_show", params={"id": package_id})

    # ---------- Parsing temporal ----------
    @staticmethod
    def _parse_temporal(r: Dict[str, Any]) -> Dict[str, Optional[int]]:
        text = " ".join(str(x) for x in [r.get("name",""), r.get("description",""), r.get("url","")]).lower()
        text = (text.replace("%2f", "/").replace("%2F", "/")
                    .replace("\\", "/").replace("_", " ").replace("-", " "))
        meses = {
            "janeiro":1,"fevereiro":2,"março":3,"marco":3,"abril":4,"maio":5,"junho":6,
            "julho":7,"agosto":8,"setembro":9,"outubro":10,"novembro":11,"dezembro":12
        }
        year, month = None, None

        m = re.search(r"(20\d{2})(0[1-9]|1[0-2])", text)
        if m:
            year, month = int(m.group(1)), int(m.group(2))
        else:
            m = re.search(r"(20\d{2})\s+(0?[1-9]|1[0-2])\b", text)
            if m:
                year, month = int(m.group(1)), int(m.group(2))
            else:
                m = re.search(r"\b(0?[1-9]|1[0-2])\s*/\s*(20\d{2})\b", text)
                if m:
                    month, year = int(m.group(1)), int(m.group(2))
                else:
                    for nome, num in meses.items():
                        m = re.search(rf"\b{nome}\s+(de\s+)?(20\d{{2}})\b", text)
                        if m:
                            month, year = num, int(m.group(2))
                            break

        if year is None:
            m = re.search(r"\b(20\d{2})\b", text)
            if m:
                year = int(m.group(1))

        if month and year:
            freq = "mensal"
        elif year:
            freq = "anual"
        else:
            freq = "desconhecido"
        return {"year": year, "month": month, "freq": freq}

    def _resource_row(self, p: Dict[str, Any], r: Dict[str, Any]) -> Dict[str, Any]:
        t = self._parse_temporal(r)
        return {
            "package_id": p.get("name"),
            "package_title": p.get("title"),
            "resource_id": r.get("id"),
            "resource_name": r.get("name"),
            "description": r.get("description"),
            "format": (r.get("format") or "").upper(),
            "mimetype": r.get("mimetype"),
            "url": r.get("url"),
            "created": r.get("created"),
            "last_modified": r.get("last_modified") or r.get("metadata_modified"),
            "size": r.get("size"),
            "year": t["year"],
            "month": t["month"],
            "freq": t["freq"],
        }

    # ---------- Parte A: catálogo (todos os packages) ----------
    def montar_catalogo(self) -> (pd.DataFrame, pd.DataFrame):
        ids = self.listar_packages()
        logging.info("Total de pacotes: %d", len(ids))

        pkg_rows, res_rows = [], []

        for i, pid in enumerate(ids, 1):
            try:
                p = self.detalhar_pacote(pid)
                org = p.get("organization") or {}
                tags = [t.get("name") for t in p.get("tags", []) if t.get("name")]

                # resources
                for r in p.get("resources", []):
                    res_rows.append(self._resource_row(p, r))

                pkg_rows.append({
                    "package_id": p.get("name"),
                    "package_title": p.get("title"),
                    "notes": p.get("notes"),
                    "organization": org.get("title") or org.get("name"),
                    "owner_org_id": p.get("owner_org"),
                    "metadata_created": p.get("metadata_created"),
                    "metadata_modified": p.get("metadata_modified"),
                    "num_resources": p.get("num_resources"),
                    "num_tags": p.get("num_tags"),
                    "license_title": p.get("license_title"),
                    "license_url": p.get("license_url"),
                    "isopen": p.get("isopen"),
                    "state": p.get("state"),
                    "type": p.get("type"),
                    "tags": ", ".join(tags) if tags else None,
                })

            except Exception as e:
                logging.warning("[%d/%d] Falha no pacote %s: %s", i, len(ids), pid, e)

        df_pkgs = pd.DataFrame(pkg_rows)
        df_res = pd.DataFrame(res_rows)

        # enriquecer packages com contagens por freq + anos/meses
        if not df_res.empty:
            # contagens por freq
            freq_counts = (df_res.assign(cnt=1)
                               .pivot_table(index="package_id", columns="freq", values="cnt", aggfunc="sum", fill_value=0)
                               .rename(columns={"anual":"n_anual","mensal":"n_mensal","desconhecido":"n_desconhecido"}))

            # anos distintos (sem groupby.apply para evitar FutureWarning)
            anos_series = (df_res.dropna(subset=["year"])
                                 .groupby("package_id")["year"]
                                 .agg(lambda s: sorted({int(x) for x in s}))
                           )
            anos_series.name = "anos_disponiveis"

            # meses por ano (dict {ano:[meses]})
            mpa = {}
            tmp = df_res.dropna(subset=["year"])
            for pid, g in tmp.groupby("package_id"):
                d = {}
                gg = g.dropna(subset=["month"])
                for y, gy in gg.groupby("year"):
                    d[int(y)] = sorted({int(m) for m in gy["month"]})
                mpa[pid] = d if d else None
            meses_ano_series = pd.Series(mpa, name="meses_por_ano")

            # merge
            df_pkgs = df_pkgs.merge(freq_counts, left_on="package_id", right_index=True, how="left")
            df_pkgs = df_pkgs.merge(anos_series, left_on="package_id", right_index=True, how="left")
            df_pkgs = df_pkgs.merge(meses_ano_series, left_on="package_id", right_index=True, how="left")

            # flags e formatos amigáveis
            for c in ["n_anual","n_mensal","n_desconhecido"]:
                df_pkgs[c] = df_pkgs[c].fillna(0).astype(int)
            df_pkgs["has_anual"] = df_pkgs["n_anual"] > 0
            df_pkgs["has_mensal"] = df_pkgs["n_mensal"] > 0
            df_pkgs["anos_disponiveis"] = df_pkgs["anos_disponiveis"].apply(
                lambda x: ", ".join(map(str, x)) if isinstance(x, list) else None
            )
            df_pkgs["meses_por_ano"] = df_pkgs["meses_por_ano"].apply(
                lambda d: json.dumps(d, ensure_ascii=False) if isinstance(d, dict) else None
            )

        # ordenações
        if not df_pkgs.empty:
            df_pkgs = df_pkgs.sort_values(["package_id"]).reset_index(drop=True)
        if not df_res.empty:
            df_res = df_res.sort_values(["package_id","year","month","resource_name"], na_position="last").reset_index(drop=True)

        return df_pkgs, df_res

    def salvar_catalogo_excel(self, path_xlsx: str):
        df_pkgs, df_res = self.montar_catalogo()
        with pd.ExcelWriter(path_xlsx, engine="xlsxwriter") as xw:
            df_pkgs.to_excel(xw, sheet_name="packages", index=False)
            df_res.to_excel(xw, sheet_name="resources", index=False)
        logging.info("Catálogo criado: %s", path_xlsx)
        logging.info("packages: %d linhas | resources: %d linhas", len(df_pkgs), len(df_res))

    # ---------- Parte B: puxada de dados de um package ----------
    def recursos_do_pacote(self, package_id: str) -> pd.DataFrame:
        p = self.detalhar_pacote(package_id)
        rows = [self._resource_row(p, r) for r in p.get("resources", [])]
        df = pd.DataFrame(rows)
        if not df.empty:
            df = df.sort_values(["year","month","resource_name"], na_position="last").reset_index(drop=True)
        return df

    @staticmethod
    def _sort_key(df: pd.DataFrame) -> pd.Series:
        lm = pd.to_datetime(df.get("last_modified"), errors="coerce", utc=True)
        cr = pd.to_datetime(df.get("created"), errors="coerce", utc=True)
        return lm.combine_first(cr)

    def recursos_filtrados(
        self,
        package_id: str,
        year: Optional[int] = None,
        month: Optional[int] = None,
        freq: Optional[str] = None,
        formatos: Optional[List[str]] = None
    ) -> pd.DataFrame:
        df = self.recursos_do_pacote(package_id)
        if df.empty:
            return df

        if formatos:
            fmts = [f.upper() for f in formatos]
            df = df[df["format"].isin(fmts)]
        if freq:
            df = df[df["freq"] == freq]
        if year is not None:
            df = df[df["year"] == year]
        if month is not None:
            df = df[df["month"] == month]

        # ordenar por recência (corrigido)
        df = df.assign(_sort_key=self._sort_key(df)).sort_values("_sort_key", ascending=False).drop(columns="_sort_key")
        return df

    def download_arquivo(self, url: str) -> str:
        resp = self.session.get(url, timeout=180)
        resp.raise_for_status()
        fname = os.path.basename((url.split("?")[0] or "arquivo").strip("/")) or "arquivo"
        file_path = os.path.join(self.path, fname)
        with open(file_path, "wb") as f:
            f.write(resp.content)
        logging.info("Arquivo salvo em: %s", file_path)
        return file_path

    @staticmethod
    def _read_csv_auto(path: str, encodings=("latin1","utf-8","cp1252")) -> pd.DataFrame:
        last_err = None
        for enc in encodings:
            for sep in (";", ","):
                try:
                    return pd.read_csv(path, sep=sep, encoding=enc)
                except Exception as e:
                    last_err = e
        raise last_err if last_err else RuntimeError("Falha ao ler CSV.")

    def _read_any(self, path: str, fmt_hint: Optional[str] = None) -> pd.DataFrame:
        lower = path.lower()
        fmt_hint = (fmt_hint or "").upper()

        if lower.endswith(".zip"):
            with ZipFile(path) as z:
                # prioriza csv, depois xlsx/xls
                names = z.namelist()
                pick = None
                for ext in (".csv",".xlsx",".xls"):
                    pick = next((n for n in names if n.lower().endswith(ext)), None) or pick
                if pick is None:
                    raise RuntimeError("ZIP sem CSV/XLSX/XLS legível.")
                out_file = os.path.join(self.path, os.path.basename(pick))
                with z.open(pick) as src, open(out_file, "wb") as dst:
                    dst.write(src.read())
                # recursivamente lê o extraído
                return self._read_any(out_file)

        if lower.endswith(".xlsx") or fmt_hint in {"XLSX","XLS"} or lower.endswith(".xls"):
            return pd.read_excel(path)

        # default CSV
        return self._read_csv_auto(path)

    def baixar_e_ler(
        self,
        package_id: str,
        year: Optional[int] = None,
        month: Optional[int] = None,
        freq: Optional[str] = None,
        formatos: Optional[List[str]] = None
    ) -> pd.DataFrame:
        df_rec = self.recursos_filtrados(package_id, year=year, month=month, freq=freq, formatos=formatos or ["CSV"])
        if df_rec.empty:
            raise ValueError(
                f"Nenhum resource encontrado para {package_id} com filtros: "
                f"year={year}, month={month}, freq={freq}, formatos={formatos or ['CSV']}"
            )
        r0 = df_rec.iloc[0].to_dict()
        logging.info("Baixando resource: %s | URL: %s", r0.get("resource_name"), r0["url"])
        file_path = self.download_arquivo(r0["url"])
        return self._read_any(file_path, fmt_hint=r0.get("format"))

if __name__ == "__main__":
    informercado = Informercado("https://dadosabertos.ccee.org.br", "/api/3/action")

    # ===== Parte A — gerar catálogo completo =====
    saida_catalogo = os.path.join(os.getcwd(), "catalogo_ccee.xlsx")
    informercado.salvar_catalogo_excel(saida_catalogo)
    print(f"Catálogo salvo em: {saida_catalogo}")

    # ===== Parte B — puxar dados de um package específico =====
    pkg = "acl_eol"  # troque pelo id desejado

    # Exemplo: anual 2025
    try:
        df_2025 = informercado.baixar_e_ler(pkg, year=2025, freq="anual")
        print("linhas anual 2025:", len(df_2025))
    except Exception as e:
        logging.warning("Não achou anual 2025: %s", e)

    # Exemplo: mensal ago/2025
    # try:
    #     df_m08 = informercado.baixar_e_ler(pkg, year=2025, month=8, freq="mensal")
    #     print("linhas mensal 2025-08:", len(df_m08))
    # except Exception as e:
    #     logging.warning("Não achou mensal 2025-08: %s", e)
