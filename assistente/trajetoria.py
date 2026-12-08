# Projeção do semestre de conclusão curricular e indicador do ENADE.

from __future__ import annotations

import json
import math
from collections import defaultdict
from statistics import median

from assistente.balanco import cargas_por_categoria, falta_categoria, falta_flexivel, obrigatorias_pendentes
from assistente.equivalencias import aplicar_equivalencias
from assistente.historico import APROVACAO, nomes_aprovados
from assistente.modelos import Colacao, Enade, Historico, ItemHistorico, LOD, PPC, Situacao
from assistente.nomes import chave, nomes_compativeis
from assistente.ofertas_historicas import oferta_recorrente_no_semestre
from assistente.ppc import CATEGORIAS_ATIVIDADES, DADOS, categoria, parse_periodo


# Carga por semestre usada na projeção: o maior valor entre a mediana do histórico,
# a carga total dividida pelo prazo mínimo e a maior disciplina do PPC.
def _carga_semestre_estimada(historico: Historico, ppc: PPC) -> int:
    cargas_por_periodo: dict[str, int] = defaultdict(int)
    vistos = set()
    for item in historico.itens:
        identificador = chave(item.nome)
        if item.situacao not in APROVACAO or item.periodo == "EQV" or identificador in vistos:
            continue
        vistos.add(identificador)
        cargas_por_periodo[item.periodo] += item.ch
    observadas = [carga for carga in cargas_por_periodo.values() if carga > 0]
    historica = int(median(observadas)) if observadas else 0
    nominal = math.ceil(ppc.ch_total / ppc.integralizacao_min) if ppc.ch_total > 0 and ppc.integralizacao_min > 0 else 0
    return max(historica, nominal, max((d.ch_total for d in ppc.disciplinas), default=0))


# Supõe aprovação nas disciplinas sugeridas para o semestre atual.
def _projetar_aprovacao(historico: Historico, ppc: PPC, plano: list[ItemHistorico]) -> Historico:
    if not plano:
        return historico
    itens = [*historico.itens, *(item.model_copy(update={"situacao": Situacao.AP}) for item in plano)]
    return aplicar_equivalencias(historico.model_copy(update={"itens": itens}), ppc)


def _sem_estimativa(detalhe: str, pendentes: list[str], semestres: int = 0) -> Colacao:
    return Colacao(periodo="", semestres_restantes=semestres, pendentes=pendentes, detalhe=detalhe)


# Simula os próximos semestres até cumprir tudo, respeitando pré-requisitos, carga por semestre
# e o semestre em que cada disciplina costuma ser oferecida. É estimativa de conclusão curricular, não de colação.
def estimar_colacao(historico: Historico, ppc: PPC, lod: LOD, plano_atual: list[ItemHistorico] | None = None) -> Colacao:
    plano_atual = plano_atual or []
    projetado = _projetar_aprovacao(historico, ppc, plano_atual)
    pendentes = list(obrigatorias_pendentes(projetado, ppc))

    def nominada(tipo: str) -> int:
        return sum(d.ch_total for d in pendentes if categoria(ppc, d.nome) == tipo)

    diferenca_carga = falta_categoria(projetado, ppc, "obrigatoria") - nominada("obrigatoria")
    if diferenca_carga > 72:
        return _sem_estimativa(
            "O saldo de horas obrigatórias não corresponde às disciplinas pendentes identificadas. Confira o aproveitamento das disciplinas antes de estimar a conclusão.",
            [d.nome for d in pendentes],
        )
    carga_flexivel = falta_flexivel(projetado, ppc) + max(0, diferenca_carga)
    nomes_extensao = [d.nome for d in pendentes if categoria(ppc, d.nome) == "extensao"]
    pendentes = [d for d in pendentes if categoria(ppc, d.nome) != "extensao"]
    for tipo in ("aae", "estagio", "tcc", "extensao"):
        carga_flexivel += max(0, falta_categoria(projetado, ppc, tipo) - nominada(tipo))
    nomes = [d.nome for d in pendentes] + nomes_extensao
    base = parse_periodo(lod.periodo)
    if not base:
        raise ValueError("O período da oferta não foi informado corretamente.")
    ano, semestre = base
    periodo_plano = max((p for p in (parse_periodo(item.periodo) for item in plano_atual) if p), default=None)
    if not pendentes and carga_flexivel <= 0:
        if periodo_plano:
            periodo = "{}.{}".format(*max(base, periodo_plano))
            return Colacao(periodo=periodo, semestres_restantes=1, pendentes=[],
                           detalhe=f"Projeção: conclusão do curso ao fim de {periodo}.")
        return Colacao(periodo=f"{ano}.{semestre}", semestres_restantes=0, pendentes=[],
                       detalhe="Todos os componentes e a carga horária previstos no PPC estão cumpridos.")
    usar_lod_no_primeiro = True
    simulados = 0
    if periodo_plano and periodo_plano >= base:
        ano, semestre = (periodo_plano[0], 2) if periodo_plano[1] == 1 else (periodo_plano[0] + 1, 1)
        simulados = 1
        usar_lod_no_primeiro = False
    aprovadas = {chave(nome) for nome in nomes_aprovados(projetado)}
    restantes = list(pendentes)
    carga_semestre = _carga_semestre_estimada(historico, ppc)
    if carga_semestre <= 0:
        return _sem_estimativa("Não foi possível estimar a carga horária por semestre com os dados disponíveis.", nomes)
    limite = ppc.integralizacao_max
    if limite <= 0:
        return _sem_estimativa("O PPC não informa o prazo máximo para concluir o curso. Não foi feita uma projeção.", nomes)
    while simulados < limite and (restantes or carga_flexivel > 0):
        usar_lod = usar_lod_no_primeiro and simulados == 0
        simulados += 1
        escolhidas = []
        carga = 0
        for d in restantes:
            if carga + d.ch_total > carga_semestre or any(chave(p) not in aprovadas for p in d.pre_requisitos):
                continue
            regular = categoria(ppc, d.nome) not in CATEGORIAS_ATIVIDADES
            if usar_lod and regular and not any(nomes_compativeis(o.nome, d.nome) for o in lod.ofertas):
                continue
            if not usar_lod and d.semestre_ideal and regular:
                recorrente = oferta_recorrente_no_semestre(d.nome, semestre)
                if recorrente is False or (recorrente is None and d.semestre_ideal % 2 != semestre % 2):
                    continue
            escolhidas.append(d)
            carga += d.ch_total
        if carga_flexivel > 0 and carga < carga_semestre:
            carga_flexivel -= min(carga_flexivel, carga_semestre - carga)
        feitas = {chave(d.nome) for d in escolhidas}
        aprovadas |= feitas
        restantes = [d for d in restantes if chave(d.nome) not in feitas]
        if restantes or carga_flexivel > 0:
            ano, semestre = (ano, 2) if semestre == 1 else (ano + 1, 1)
    confiavel = ppc.semestralizacao_confiavel
    if restantes or carga_flexivel > 0:
        return _sem_estimativa(
            "Não foi possível estimar a conclusão com os dados disponíveis."
            + ("" if confiavel else " A fonte não informa a semestralização; a estimativa usa apenas carga e pré-requisitos."),
            nomes, simulados,
        )
    plural = "" if simulados == 1 else "s"
    return Colacao(
        periodo=f"{ano}.{semestre}",
        semestres_restantes=simulados,
        pendentes=nomes,
        detalhe=(
            f"Projeção: conclusão do curso em {ano}.{semestre} ({simulados} semestre{plural} letivo{plural} estimado{plural})."
            + ("" if confiavel else " A fonte não informa a semestralização; esta é uma estimativa por carga e pré-requisitos, não pelo fluxo ideal do curso.")
            + (f" Inclui {diferenca_carga} h/a de diferença de carga em obrigatórias já cursadas em matriz anterior; confirme com a coordenação."
               if diferenca_carga > 0 else "")
        ),
    )


# Percentual da carga total já cumprida, comparado com o mínimo do ENADE em regras_externas.json.
# É só um indicador: a participação segue o regulamento de cada edição.
def calcular_enade(historico: Historico, ppc: PPC) -> Enade:
    cumprida = sum(cargas_por_categoria(historico, ppc)[0].values())
    minima = ppc.ch_total or 0
    percentual = 100.0 * cumprida / minima if minima else 0.0
    arquivo = DADOS / "regras_externas.json"
    regras = json.loads(arquivo.read_text(encoding="utf-8")).get("enade", {}) if arquivo.exists() else {}
    regra = "concluinte_tecnologico" if "tecnolog" in chave(ppc.curso) else "concluinte_bacharelado_licenciatura"
    limiar = regras.get(regra, {}).get("percentual_minimo")
    if limiar is None:
        return Enade(percentual=round(percentual, 1), ch_cumprida=cumprida, ch_minima=minima, situacao="indefinido",
                     detalhe="A regra de percentual do ENADE não está cadastrada.")
    limiar = int(limiar)
    if minima <= 0:
        return Enade(percentual=0, ch_cumprida=cumprida, ch_minima=0, situacao="indefinido",
                     detalhe="Este PPC não informa a carga horária mínima. Sem essa carga, o indicador do ENADE não é calculado.")
    atingido = percentual >= limiar
    return Enade(
        percentual=round(percentual, 1),
        ch_cumprida=cumprida,
        ch_minima=minima,
        situacao="percentual_atingido" if atingido else "percentual_nao_atingido",
        detalhe=(
            f"{cumprida} de {minima} h/a registradas como cumpridas. "
            f"O percentual mínimo cadastrado para concluinte do ENADE ({limiar}%) {'já' if atingido else 'ainda não'} foi atingido."
        ),
    )
