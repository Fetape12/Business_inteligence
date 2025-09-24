import xarray as xr
import pandas as pd
import numpy as np
import os
import glob
import matplotlib.pyplot as plt
import cartopy.crs as ccrs
import cartopy.feature as cfeature
from scipy.stats import pearsonr

# === 1. Carregar arquivos de precipitação ===
path_prec = r"C:\Users\FelipeTartaroPereira\Documents\LIPE\HISTORICO_PREC"
arquivos_nc = sorted(glob.glob(os.path.join(path_prec, "prate.sfc.gauss.*.nc")))
ds = xr.open_mfdataset(arquivos_nc, combine='by_coords')

# === 2. Precipitação em mm/dia ===
prate_mm_day = ds['prate'] * 86400
prate_mm_day = prate_mm_day.assign_coords(lon=(((prate_mm_day.lon + 180) % 360) - 180)).sortby('lon')

# === 3. Recorte espacial ===
chuva = prate_mm_day.sel(lat=slice(-18, -36), lon=slice(-65, -45)).rename("precip")

# === 4. Carregar índice AAO ===
aao_path = os.path.join(path_prec, "norm.daily.aao.cdas.z700.19790101_current.csv")
df_aao = pd.read_csv(aao_path)
df_aao['date'] = pd.to_datetime(df_aao[['year', 'month', 'day']])
df_aao = df_aao[['date', 'aao_index_cdas']].set_index('date')
df_aao['month'] = df_aao.index.month
df_aao = df_aao[df_aao['month'].isin([6, 7, 8])]

# === 5. Converter precipitação para DataFrame ===
chuva_df = chuva.to_dataframe().reset_index()
chuva_df['date'] = pd.to_datetime(chuva_df['time'])
chuva_df = chuva_df.drop(columns='time')
chuva_df['month'] = chuva_df['date'].dt.month
chuva_df = chuva_df[chuva_df['month'].isin([6, 7, 8])]

# === 6. Merge ===
df_merged = pd.merge(chuva_df, df_aao, left_on='date', right_index=True)

# === 7. Derivadas ===
df_merged['aao_diff'] = df_merged.groupby(['lat', 'lon'])['aao_index_cdas'].transform(lambda x: x.diff())
df_merged['precip_diff'] = df_merged.groupby(['lat', 'lon'])['precip'].transform(lambda x: x.diff())

# === 8. Discretização em tercis ===
df_merged['aao_class'] = pd.qcut(df_merged['aao_index_cdas'], q=3, labels=['baixo', 'medio', 'alto'])

# === 9. Função para estatísticas ===
def calcular_estatisticas(grupo):
    aao = grupo['aao_index_cdas']
    prec = grupo['precip']
    aao_d = grupo['aao_diff']
    prec_d = grupo['precip_diff']
    stats = {}
    if len(aao) > 10:
        r, p = pearsonr(aao, prec)
        stats['correlacao'] = r
        stats['p_value'] = p
    else:
        stats['correlacao'] = np.nan
        stats['p_value'] = np.nan
    if len(aao_d.dropna()) > 10:
        r_d, p_d = pearsonr(aao_d.dropna(), prec_d.dropna())
        stats['correlacao_derivada'] = r_d
        stats['p_value_derivada'] = p_d
    else:
        stats['correlacao_derivada'] = np.nan
        stats['p_value_derivada'] = np.nan
    return pd.Series(stats)

# === 10. Aplicar por grade ===
df_stats = df_merged.groupby(['lat', 'lon']).apply(calcular_estatisticas).reset_index()

# === 11. Correlação com defasagens ===
def correlacao_com_defasagem(df, max_lag=5):
    resultados = []
    for lag in range(max_lag + 1):
        df_lag = df.copy()
        df_lag['aao_lag'] = df_lag.groupby(['lat', 'lon'])['aao_index_cdas'].shift(lag)
        df_lag = df_lag.dropna(subset=['aao_lag', 'precip'])
        corr = df_lag.groupby(['lat', 'lon']).apply(
            lambda g: pd.Series(pearsonr(g['aao_lag'], g['precip']) if len(g) > 10 else (np.nan, np.nan),
                                index=['correlacao', 'p_value'])
        ).reset_index()
        corr['lag'] = lag
        resultados.append(corr)
    return pd.concat(resultados, ignore_index=True)

df_lags = correlacao_com_defasagem(df_merged, max_lag=5)

# === 12. Médias por classe ===
medias_precip = df_merged.groupby(['lat', 'lon', 'aao_class'])['precip'].mean().unstack().reset_index()

# === 13. Salvar CSVs ===
df_stats.to_csv(os.path.join(path_prec, "estatisticas_corr_simples_derivada.csv"), index=False)
df_lags.to_csv(os.path.join(path_prec, "estatisticas_corr_lags.csv"), index=False)
medias_precip.to_csv(os.path.join(path_prec, "medias_precip_class_aao.csv"), index=False)

# === 14. Plot dos mapas ===
def plot_map(data, title, filename):
    fig, ax = plt.subplots(figsize=(10, 6), subplot_kw={'projection': ccrs.PlateCarree()})
    data_plot = data.pivot(index='lat', columns='lon', values=filename)
    im = ax.contourf(data_plot.columns, data_plot.index, data_plot.values, 21, cmap='RdBu_r', transform=ccrs.PlateCarree())
    ax.coastlines()
    ax.add_feature(cfeature.BORDERS)
    ax.add_feature(cfeature.STATES, linewidth=0.5)
    ax.set_title(title, fontsize=11)
    plt.colorbar(im, ax=ax, orientation='vertical', label='Correlação (r)')
    plt.tight_layout()
    plt.savefig(os.path.join(path_prec, f"{filename}.png"))
    plt.close()

plot_map(df_stats, "Correlação (JJA) entre AAO e Precipitação", "correlacao")
plot_map(df_stats, "Correlação (JJA) entre ΔAAO e Precipitação", "correlacao_derivada")

print("✅ Script finalizado com sucesso. CSVs e figuras salvos.")
