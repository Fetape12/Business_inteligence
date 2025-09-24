# MINI_DECOMP/otimizador.py

import cvxpy as cp

class Otimizador:
    def __init__(self, custos_termicas, limites_hidreletricas, demandas, fcfs):
        self.custos_termicas = custos_termicas
        self.limites_hidreletricas = limites_hidreletricas
        self.demandas = demandas
        self.fcfs = fcfs

    def resolver(self):
        resultados = {}

        for subs in self.demandas:
            g_termo = {k: cp.Variable(nonneg=True) for k in self.custos_termicas.get(subs, {})}
            g_hidro = {k: cp.Variable(nonneg=True) for k in self.limites_hidreletricas.get(subs, {})}
            vertimento = cp.Variable(nonneg=True)

            custo_termo = sum(self.custos_termicas[subs][k] * g_termo[k] for k in g_termo)
            penal_vert = 1000 * vertimento
            fcf_subs = self.fcfs.get(subs, 0)

            objetivo = cp.Minimize(custo_termo + penal_vert)

            energia_total = sum(g_termo.values()) + sum(g_hidro.values()) + vertimento
            restricoes = [energia_total >= self.demandas[subs]]

            for k in g_hidro:
                restricoes.append(g_hidro[k] <= self.limites_hidreletricas[subs][k])

            problema = cp.Problem(objetivo, restricoes)
            problema.solve()

            resultados[subs] = {
                'status': problema.status,
                'custo_total': problema.value,
                'vertimento': vertimento.value,
                'geracao_hidro': {k: g_hidro[k].value for k in g_hidro},
                'geracao_termo': {k: g_termo[k].value for k in g_termo}
            }

        return resultados
