# analise_rigg34.py

import pandas as pd
import numpy as np
import yfinance as yf
import matplotlib.pyplot as plt
import seaborn as sns
from statsmodels.tsa.api import VAR
import warnings
warnings.filterwarnings("ignore")

# === 1. Definir ativos e proxies ===
ativos = {
    'RIGG34': 'RIGG34.SA',
    'PETROLEO_BRENT': 'BZ=F',
    'PETROLEO_WTI': 'CL=F',
    'GAS_NATURAL': 'NG=F',
    'COBRE': 'HG=F',
    'OURO': 'GC=F',
    'PRATA': 'SI=F',
    'DOLAR': 'USDBRL=X',
    'DXY': 'DX-Y.NYB',
    'VIX': '^VIX',
    'S&P500': '^GSPC',
    'IBOVESPA': '^BVSP'
}

# === 2. Baixar dados do Yahoo Finance ===
print("🔄 Baixando dados do Yahoo Finance...")
dados_raw = yf.download(list(ativos.values()), start="2022-01-01", end="2025-08-01")

# Usa "Adj Close" se disponível, senão "Close"
if 'Adj Close' in dados_raw.columns.levels[0]:
    dados_yf = dados_raw['Adj Close']
else:
    dados_yf = dados_raw['Close']

dados_yf.columns = ativos.keys()

# === 3. Simular variáveis macroeconômicas (Selic, IPCA, PIB) ===
print("🧪 Simulando variáveis macroeconômicas...")
np.random.seed(42)
index = dados_yf.index

dados_yf['SELIC'] = 2 + np.cumsum(np.random.normal(0, 0.03, len(index)))      # % ao ano
dados_yf['IPCA'] = 3 + np.cumsum(np.random.normal(0, 0.02, len(index)))       # % ao ano
dados_yf['PIB_Brasil'] = 100 + np.cumsum(np.random.normal(0, 0.1, len(index))) # índice base 100

# === 4. Calcular log-retornos ===
print("📉 Calculando log-retornos...")
df = dados_yf.dropna().copy()
log_returns = np.log(df / df.shift(1)).dropna()

# === 5. Matriz de Correlação ===
print("📊 Plotando matriz de correlação...")
plt.figure(figsize=(10, 6))
sns.heatmap(log_returns.corr(), annot=True, cmap='coolwarm', fmt=".2f")
plt.title("Matriz de Correlação (Log-Retornos)")
plt.tight_layout()
plt.savefig("correlacao_rigg34.png")
plt.show()

# === 6. Ajuste do Modelo VAR ===
print("🧠 Ajustando modelo VAR...")
variaveis = ['RIGG34', 'PETROLEO', 'DOLAR', 'S&P500', 'SELIC', 'IPCA', 'PIB_Brasil']
model_data = log_returns[variaveis]
model = VAR(model_data)
results = model.fit(maxlags=5, ic='aic')

# === 7. Função Impulso-Resposta ===
print("📈 Plotando função de impulso-resposta (IRF)...")
irf = results.irf(10)
irf.plot(orth=False)
plt.tight_layout()
plt.savefig("impulso_resposta_rigg34.png")
plt.show()

# === 8. Exibir resumo do modelo ===
print("📋 Resumo do modelo VAR:")
print(results.summary())
