# Equivalências entre matrizes do mesmo curso. Só usa regras documentadas no PPC, com página de origem.
# Nunca deduz equivalência pelo nome nem pela soma das cargas.

from __future__ import annotations

import re

from assistente.historico import aprovados_por_componente, carga_contabilizada
from assistente.modelos import Historico, ItemHistorico, PPC, Situacao
from assistente.nomes import chave, mesmo_componente
from assistente.ppc import catalogo, disciplina_por_nome, grupo_ppc


def _partir(texto: str) -> list[str]:
    return [p.strip() for p in re.split(r"\s*\+\s*", texto) if p.strip()]


def _outros_ppcs(ppc: PPC) -> list[PPC]:
    grupo = grupo_ppc(ppc)
    return [o for o in catalogo() if grupo_ppc(o) == grupo and (o.curso, o.versao) != (ppc.curso, ppc.versao)]


def _regras_documentadas(ppc: PPC) -> list[dict]:
    regras = [*ppc.equivalencias, *(r for outro in _outros_ppcs(ppc) for r in outro.equivalencias)]
    return [r for r in regras if isinstance(r, dict) and r.get("documentada") is True and r.get("pagina_fonte")]


def _sentidos(regra: dict) -> list[tuple[list[str], list[str]]]:
    antiga = _partir(str(regra.get("antiga") or regra.get("de") or ""))
    nova = _partir(str(regra.get("nova") or regra.get("para") or ""))
    sentidos = [(antiga, nova)] if regra.get("direcao") == "antiga_para_nova" else [(antiga, nova), (nova, antiga)]
    validos = []
    for origens, destinos in sentidos:
        o, d = {chave(n) for n in origens}, {chave(n) for n in destinos}
        if not (o & d) or (len(d) == 1 and d < o):
            validos.append((origens, destinos))
    return validos


# Disciplinas de outra matriz que podem substituir disciplinas do PPC do aluno,
# segundo a tabela de equivalência.
def regras_de_substituicao(ppc: PPC) -> list[tuple[str, list, dict]]:
    saida = []
    for regra in _regras_documentadas(ppc):
        for origens, destinos in _sentidos(regra):
            if len(origens) != 1 or disciplina_por_nome(ppc, origens[0]) is not None:
                continue
            if not any(disciplina_por_nome(outro, origens[0]) for outro in _outros_ppcs(ppc)):
                continue
            alvos = [disciplina_por_nome(ppc, n) for n in destinos]
            if alvos and all(alvos):
                saida.append((origens[0], alvos, regra))
    return saida


# Carga da disciplina de outra matriz que substitui uma do PPC do aluno.
def carga_substituta(ppc: PPC, nome: str) -> int:
    for origem, _, _ in regras_de_substituicao(ppc):
        if mesmo_componente(nome, origem):
            cargas = {d.ch_total for outro in _outros_ppcs(ppc) if (d := disciplina_por_nome(outro, origem)) is not None}
            return cargas.pop() if len(cargas) == 1 else 0
    return 0


# Avisa quando falta parte das disciplinas exigidas pela equivalência.
def _marcar_parcial(historico: Historico, aprovados: dict, fontes: dict, alvos: list, origens: list[str]) -> None:
    if len(alvos) != 1:
        return
    alvo = alvos[0]
    item = fontes.get(chave(alvo.nome))
    if item is None or item.periodo == "EQV" or carga_contabilizada(item) >= alvo.ch_total:
        return
    faltam = [n for n in origens if fontes.get(chave(n)) is None]
    item.nome = f"{item.nome} ({item.ch} h/a, matriz anterior)"
    aprovados.pop(chave(alvo.nome), None)
    historico.avisos.append(
        f"{alvo.nome} da matriz anterior ({item.ch} h/a) só equivale a {alvo.nome} ({alvo.ch_total} h/a) junto com "
        f"{' e '.join(faltam)}. A disciplina segue pendente; confirme o aproveitamento com a coordenação."
    )


# Aplica as equivalências documentadas: as disciplinas antigas aprovadas viram as novas do PPC
# (período "EQV"), desde que a carga aprovada seja suficiente.
def aplicar_equivalencias(historico: Historico, ppc: PPC) -> Historico:
    novo = historico.model_copy(deep=True)
    aprovados = aprovados_por_componente(novo)
    for regra in _regras_documentadas(ppc):
        for origens, destinos in _sentidos(regra):
            fontes = {chave(n): aprovados.get(chave(n)) for n in origens}
            alvos = [disciplina_por_nome(ppc, n) for n in destinos]
            incompleta = any(i is None for i in fontes.values())
            if alvos and all(alvos) and incompleta:
                _marcar_parcial(novo, aprovados, fontes, alvos, origens)
            if not fontes or not alvos or incompleta or any(d is None for d in alvos):
                continue
            if any(i.tipo == "EQV" and i.periodo == "EQV" for i in fontes.values()):
                continue
            mesmo_nome = [d for d in alvos if chave(d.nome) in fontes]
            if any(carga_contabilizada(fontes[chave(d.nome)]) >= d.ch_total for d in mesmo_nome):
                continue
            novos = {chave(d.nome): d for d in alvos if chave(d.nome) not in aprovados or d in mesmo_nome}
            if not novos:
                continue
            saldo = sum(carga_contabilizada(i) for i in fontes.values())
            exigida = sum(d.ch_total for d in novos.values())
            if saldo < exigida:
                novo.avisos.append("Uma equivalência documentada não foi aplicada porque a carga registrada é insuficiente. Confirme o aproveitamento.")
                continue
            for item in fontes.values():
                item.ch_contabilizada = 0
            for d in novos.values():
                item = ItemHistorico(nome=d.nome, periodo="EQV", ch=d.ch_total,
                                     ch_contabilizada=d.ch_total, situacao=Situacao.AP, tipo="EQV")
                novo.itens.append(item)
                aprovados[chave(item.nome)] = item
            if saldo > exigida:
                next(iter(fontes.values())).ch_contabilizada = saldo - exigida
    return novo
