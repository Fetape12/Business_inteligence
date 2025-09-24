import os
import requests
from tqdm import tqdm

# Parâmetros
anos = range(2025, 2026)
base_url = "https://downloads.psl.noaa.gov/Datasets/ncep.reanalysis/Dailies/surface_gauss"
save_dir = r"C:\Users\FelipeTartaroPereira\Documents\LIPE\HISTORICO_PREC"

# Garante que o diretório existe
os.makedirs(save_dir, exist_ok=True)

# Loop sobre os anos
for ano in tqdm(anos, desc="Baixando arquivos"):
    filename = f"prate.sfc.gauss.{ano}.nc"
    file_url = f"{base_url}/{filename}"
    save_path = os.path.join(save_dir, filename)

    # Pula se já existe
    if os.path.exists(save_path):
        print(f"Arquivo {filename} já existe. Pulando...")
        continue

    try:
        print(f"Baixando {filename}...")
        response = requests.get(file_url, stream=True, timeout=60)
        response.raise_for_status()

        with open(save_path, "wb") as f:
            for chunk in response.iter_content(chunk_size=8192):
                if chunk:
                    f.write(chunk)

        print(f"✔️ Salvo em: {save_path}")
    except Exception as e:
        print(f"❌ Erro ao baixar {filename}: {e}")
