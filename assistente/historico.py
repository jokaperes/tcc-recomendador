# Consultas sobre o histórico: o que foi aprovado, o que está em andamento e a carga que conta.

from __future__ import annotations

import re

from assistente.modelos import Historico, ItemHistorico, Situacao
from assistente.nomes import chave, mesmo_componente

# Situações que contam como disciplina concluída.
APROVACAO = {Situacao.AP, Situacao.APE, Situacao.LEG, Situacao.DS}


# Situação final da disciplina: aprovada se alguma vez foi aprovada,
# senão matriculada, senão a última situação.
def situacao_final(historico: Historico, nome: str, *, aceitar_eletiva: bool = True) -> Situacao | None:
    situacoes = [
        item.situacao for item in historico.itens
        if mesmo_componente(item.nome, nome) and (aceitar_eletiva or item.tipo.upper() != "ELT")
    ]
    if not situacoes:
        return None
    if any(situacao in APROVACAO for situacao in situacoes):
        return Situacao.AP
    return Situacao.MA if Situacao.MA in situacoes else situacoes[-1]


# A disciplina já foi concluída?
def aprovada(historico: Historico, nome: str, *, aceitar_eletiva: bool = True) -> bool:
    return situacao_final(historico, nome, aceitar_eletiva=aceitar_eletiva) == Situacao.AP


# A disciplina está sendo cursada agora (MA)?
def em_andamento(historico: Historico, nome: str) -> bool:
    return situacao_final(historico, nome) == Situacao.MA


# Uma linha aprovada por disciplina, a de maior carga.
def aprovados_por_componente(historico: Historico) -> dict[str, ItemHistorico]:
    aprovados = {}
    for item in historico.itens:
        nome = chave(item.nome)
        if item.situacao in APROVACAO and (nome not in aprovados or item.ch > aprovados[nome].ch):
            aprovados[nome] = item
    return aprovados


# Carga que conta para o curso (às vezes menor que a carga da disciplina).
def carga_contabilizada(item: ItemHistorico) -> int:
    return item.ch if item.ch_contabilizada is None else item.ch_contabilizada


# Converte "2026-2" em (2026, 2).
def periodo_academico(periodo: str) -> tuple[int, int]:
    achado = re.fullmatch(r"(20\d{2})[./_-]([12])", periodo.strip())
    if not achado:
        raise ValueError("Não foi possível identificar o semestre de uma disciplina do histórico.")
    return int(achado[1]), int(achado[2])


# Cópia do histórico só com os semestres anteriores ao período da LOD.
# Assim a avaliação técnica retira as matrículas do semestre avaliado.
def historico_anterior_ao_semestre(historico: Historico, periodo: str) -> Historico:
    alvo = periodo_academico(periodo)
    anteriores = []
    for item in historico.itens:
        semestre = periodo_academico(item.periodo)
        if item.situacao == Situacao.MA and semestre != alvo:
            raise ValueError("Há matrículas em andamento em outro semestre. Use um histórico com a matrícula atual e a LOD correspondente.")
        if semestre < alvo:
            anteriores.append(item.model_copy(deep=True))
    return historico.model_copy(update={"itens": anteriores}, deep=True)


# Nomes das disciplinas concluídas, sem repetição.
def nomes_aprovados(historico: Historico) -> list[str]:
    vistos: set[str] = set()
    saida: list[str] = []
    for item in historico.itens:
        nome = chave(item.nome)
        if nome not in vistos and aprovada(historico, item.nome):
            vistos.add(nome)
            saida.append(item.nome)
    return saida
