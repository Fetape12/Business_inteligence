# MINI_DECOMP/modelo.py

from collections import defaultdict

class DecompModelo:
    def __init__(self, dados_usinas, earm, eafts):
        self.usinas_hid = dados_usinas['hidreletricas']
        self.usinas_term = dados_usinas['termicas']
        self.geracao_gs = dados_usinas['geracao_gs']
        self.earm = earm
        self.eafts = eafts

    def montar_parametros_otimizacao(self):
        """
        Define custos e limites por subsistema.
        """
        custo_term = defaultdict(dict)
        limites_hid = defaultdict(dict)

        for us in self.usinas_term:
            subs = us.get('subsistema', 1)  # Supondo 1 se não especificado
            custo_term[subs][us['codigo']] = 200.0

        for us in self.usinas_hid:
            subs = us.get('subsistema', 1)
            limites_hid[subs][us['codigo']] = 1000.0

        return custo_term, limites_hid
