import pyarrow.parquet as pq
import pandas as pd
from pathlib import Path

PARQUET = r"C:\Users\FelipeTartaroPereira\Downloads\BD_GeraçãoObs_VentoNacele.parquet"
CSV_OUT = r"C:\Users\FelipeTartaroPereira\Downloads\BD_GeracaoObs_VentoNacele.csv"
XLSX_OUT = r"C:\Users\FelipeTartaroPereira\Downloads\BD_GeracaoObs_VentoNacele.xlsx"

def to_csv_streaming(parquet_path: str, csv_out: str, split_by_subparque: bool = False):
    pf = pq.ParquetFile(parquet_path)
    Path(csv_out).unlink(missing_ok=True)
    wrote_header = False
    total = 0

    for rg in range(pf.num_row_groups):
        tbl = pf.read_row_group(rg)  # lê só um RG (pedaço)
        df = tbl.to_pandas()

        # Normaliza a data/hora (coluna existe no seu esquema)
        if "Data/Hora" in df.columns:
            df["Data/Hora"] = pd.to_datetime(df["Data/Hora"], dayfirst=True, errors="coerce")

        if split_by_subparque and "Subparque" in df.columns:
            # grava um CSV por subparque (útil se o arquivo for muito grande pro Excel)
            for sp, chunk in df.groupby("Subparque"):
                out_path = Path(csv_out).with_name(
                    Path(csv_out).stem + f"__{sp}.csv"
                )
                header = not out_path.exists()
                chunk.to_csv(out_path, index=False, mode="a", header=header)
        else:
            # grava em um CSV único (acrescentando por RG)
            df.to_csv(csv_out, index=False, mode="a", header=(not wrote_header))
            wrote_header = True

        total += len(df)
        print(f"RG {rg+1}/{pf.num_row_groups}: +{len(df)} linhas (acum {total})")

    return total

if __name__ == "__main__":
    total_rows = to_csv_streaming(PARQUET, CSV_OUT, split_by_subparque=False)
    print(f"\nCSV gerado: {CSV_OUT} | Total de linhas: {total_rows}")

    # Se couber no Excel (<= 1.048.576 linhas), converte para xlsx
    if total_rows <= 1_048_576:
        df_all = pd.read_csv(CSV_OUT)
        # Dica: renomeia colunas para algo sem espaços, se quiser
        # df_all = df_all.rename(columns={"Potência [MW]": "Potencia_MW",
        #                                 "Velocidade Média do Vento [m/s]": "Vento_ms"})
        df_all.to_excel(XLSX_OUT, index=False)
        print(f"XLSX gerado: {XLSX_OUT}")
    else:
        print("Arquivo muito grande para uma única planilha do Excel. Use o CSV ou ative split_by_subparque=True.")
