from WEOL_AUTO import detectar_codificacao, atualizar_dadger_rv_BDWEOL, copiar_dadger
from WEOL_RVX import remover_linhas_repetidas, manter_ultima_ocorrencia_mesmo_nome_y, process_file
from WEOL_PROXRV import extrair_e_atualizar_pq_bloco_9_com_patterns
import os
import shutil
import re
from datetime import datetime, timedelta
import calendar


dadger_atual = "dadger.rv4"
data_hoje = datetime.today().strftime('%Y-%m-%d')
def contar_RV_fim(data):
    # Converte a data para o formato datetime
    data = datetime.strptime(data, "%Y-%m-%d")
    dia = data.day
    ano = data.year
    mes = data.month
    # Conta as sextas-feiras no mês
    sexta_count = 0
    for dia in range(1, calendar.monthrange(ano, mes)[1] + 1):
        if calendar.weekday(ano, mes, dia) == 4:  # 4 corresponde a sexta-feira
            sexta_count += 1

    return sexta_count

####WEOL RVX######
base_dadger_path = r"C:\Users\FelipeTartaroPereira\Desktop\LIPE\WEOL_AUTO"
original_file = os.path.join(base_dadger_path, dadger_atual)
output_dir = os.path.join(base_dadger_path, "out")

os.makedirs(output_dir, exist_ok=True)

# Padrões para identificar cada submercado com qualquer tipo de fonte
patterns = {
    "SUL": re.compile(r"^(PQ\s+SUL_(EOL|PCH|PCT|UFV|EOLgd|PCHgd|PCTgd|UFVgd)\s+2\s+)(\d+)(\s+\d+)"),
    "SECO": re.compile(r"^(PQ\s+SECO_(EOL|PCH|PCT|UFV|EOLgd|PCHgd|PCTgd|UFVgd)\s+1\s+)(\d+)(\s+\d+)"),
    "NE": re.compile(r"^(PQ\s+NE_(EOL|PCH|PCT|UFV|EOLgd|PCHgd|PCTgd|UFVgd)\s+3\s+)(\d+)(\s+\d+)"),
    "N": re.compile(r"^(PQ\s+N_(EOL|PCH|PCT|UFV|EOLgd|PCHgd|PCTgd|UFVgd)\s+4\s+)(\d+)(\s+\d+)")
}
# Copiar arquivo original para pasta out
shutil.copy(original_file, os.path.join(output_dir, dadger_atual))

# Gerar novos arquivos
input_file = os.path.join(output_dir, dadger_atual)
output_file = os.path.join(output_dir, dadger_atual)
process_file(input_file, output_file)

############WEOL PROXRV############

# CRIAR PROXIMAS REVS
base_dadger_path = r"C:\Users\FelipeTartaroPereira\Desktop\LIPE\WEOL_AUTO\out"
for i in range(1,contar_RV_fim(data_hoje)+1-int(dadger_atual[-1])):
    extrair_e_atualizar_pq_bloco_9_com_patterns(base_dadger_path, nome_dadger=dadger_atual, i=i)

# Caminho do arquivo dadger.rv
caminho_out = r"C:\Users\FelipeTartaroPereira\Desktop\LIPE\WEOL_AUTO\out"
# Loop para listar todos os arquivos com caminho completo
for root, dirs, files in os.walk(caminho_out):
    for file in files:
        dadger_path = os.path.join(root, file)
        # Detectar codificação do arquivo dadger.rv
        codificacao = detectar_codificacao(dadger_path)

        # Executar a função para atualizar o arquivo dadger.rv
        atualizar_dadger_rv_BDWEOL(dadger_path, codificacao)

        destino_base = r"C:\Users\FelipeTartaroPereira\Urca Energia Participações Ltda\Urca Energia - Geral\_Preços 2025\dadger_rvx_weol"
        arquivo_dadger = dadger_path  # Atualize com o caminho real
        copiar_dadger(destino_base, arquivo_dadger)