# settings.py
# Configurações e constantes do pipeline IPDO

# Faixa do IPDO no Excel (fixo)
START_ROW = 1132            # 1-based
END_ROW   = 1332            # 1-based (inclusive)
USECOLS   = "K:V"

# Tabelas
TARGET_SCHEMA = "urca"
TARGET_TABLE  = "ipdo_posto"

NOME_POSTO_SCHEMA = "urca"
NOME_POSTO_TABLE  = "nome_posto"  # origem de (cod_posto, nome[, nome_decomp])

# Colunas do bloco K..V (M = posição 3 => 'nome')
COLS_KV   = ["K", "L", "nome", "N", "O", "Afluência", "Defluência", "Nível", "S", "Volume", "U", "Vertimento"]
COLS_DROP = ["K", "L", "N", "O", "S", "U"]  # removidas antes de gravar

# Gera CSVs de diagnóstico
DEBUG_DUMPS = True

# Caminho do JSON de aliases (se quiser usar arquivo externo)
# Dica: você também pode usar apenas os EMBEDDED_ALIASES no pipeline/run
DEFAULT_ALIASES_PATH = "aliases_ipdo_to_db.json"
