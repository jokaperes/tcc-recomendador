# Confere cada disciplina com o histórico, o PPC e a LOD (pré-requisito, carga, turno, choque de horário,
# turma de outro curso) e escolhe a turma. É a base comum de todas as versões.

from __future__ import annotations

import re

from assistente.balanco import falta_categoria, obrigatorias_pendentes
from assistente.equivalencias import regras_de_substituicao
from assistente.historico import aprovada, em_andamento
from assistente.lod import codigos_diferem, conferir_turnos, oferta_choca, reunir_turmas
from assistente.modelos import Diagnostico, DisciplinaPPC, Historico, LOD, Motivo, Oferta, PPC
from assistente.nomes import chave, mesmo_componente, nomes_compativeis
from assistente.ofertas_historicas import alta_disponibilidade
from assistente.ppc import (
    CATEGORIAS_ATIVIDADES, CATEGORIAS_FLEXIVEIS, CATEGORIAS_OBRIGATORIAS, carga_por_nome, categoria,
    componente_confirmado, componente_no_curso, curso_afim, disciplina_por_nome, outro_curso,
)

ROTULOS_FLEXIVEIS = {"optativa": "optativas", "eletiva": "eletivas", "eixo": "eixo comum"}


def _diag(motivo: Motivo, detalhe: str, faltando=()) -> Diagnostico:
    return Diagnostico(motivo=motivo, detalhe=detalhe, prereqs_faltando=list(faltando))


def _oferta_canonica(oferta: Oferta, ppc: PPC) -> Oferta:
    disciplina = componente_confirmado(ppc, oferta.nome)
    return oferta if disciplina is None else oferta.model_copy(update={"nome": disciplina.nome})


# Calcula em que semestre do curso o aluno está no período da LOD.
# Por exemplo, ingresso em 2022-1 e LOD de 2026-2 dá o 10º semestre.
def semestre_referencia(historico, lod):
    periodo = re.fullmatch(r"(20\d{2})[./_-]([12])", lod.periodo)
    if not periodo or historico.semestre_ingresso not in {1, 2}:
        return None
    semestre = (int(periodo[1]) - historico.ano_ingresso) * 2 + int(periodo[2]) - historico.semestre_ingresso + 1
    return semestre if semestre > 0 else None


# Ordena as disciplinas pela prioridade:
# 0 = atrasada, 1 = do semestre atual, 2 = de semestre seguinte, 3 = sem semestre no PPC.
def prioridade_curricular(nome, historico, ppc, lod):
    disciplina = disciplina_por_nome(ppc, nome)
    ideal = disciplina.semestre_ideal if disciplina and ppc.semestralizacao_confiavel else 0
    referencia = semestre_referencia(historico, lod)
    if not ideal:
        grupo = 3
    elif referencia is None or ideal == referencia:
        grupo = 1
    else:
        grupo = 0 if ideal < referencia else 2
    return grupo, ideal, chave(nome)


# Confere uma turma nesta ordem: repetida, outro curso, identificação e carga, categoria já completa,
# já aprovada ou em andamento, pré-requisito, semestre mínimo, presença na LOD, turno,
# choque de horário e limite de carga.
# Devolve o primeiro motivo de bloqueio, ou OK.
def validar_oferta(
    oferta: Oferta,
    historico: Historico,
    ppc: PPC,
    lod: LOD,
    escolhidas: list[Oferta],
    ch_alvo: int | None = None,
    reservadas: list[Oferta] = (),
) -> Diagnostico:
    oferta = _oferta_canonica(oferta, ppc)
    for outra in escolhidas:
        if any(mesmo_componente(oferta.nome, nome) for nome in (outra.nome, *outra.equivale_a)):
            return _diag(Motivo.DUPLICADA, "A disciplina já está nesta recomendação.")
    externa = outro_curso(oferta.curso, ppc.curso)
    if externa and not lod.incluir_outros_cursos:
        return _diag(Motivo.NAO_CONFIRMADA, "Esta turma é de outro curso. Se quiser considerá-la, selecione essa opção na consulta.")
    if oferta.ch <= 0:
        return _diag(Motivo.CARGA, "Carga horária não confirmada na LOD ou no PPC.")
    tipo = categoria(ppc, oferta.nome)
    if externa and tipo in {"optativa", "eletiva"} and not oferta.equivale_a and not curso_afim(oferta.curso, ppc.curso):
        return _diag(Motivo.NAO_CONFIRMADA, "Turma de outro curso só é sugerida para disciplina obrigatória do seu PPC.")
    if tipo in CATEGORIAS_FLEXIVEIS and not oferta.equivale_a:
        for origem, alvos, _ in regras_de_substituicao(ppc):
            if mesmo_componente(oferta.nome, origem):
                if all(aprovada(historico, alvo.nome, aceitar_eletiva=False) for alvo in alvos):
                    return _diag(Motivo.JA_APROVADA, f"Equivale a {' + '.join(alvo.nome for alvo in alvos)}, já {'aprovada' if len(alvos) == 1 else 'aprovadas'} no seu PPC.")
                return _diag(Motivo.NAO_CONFIRMADA, f"Esta turma substitui {' + '.join(alvo.nome for alvo in alvos)} no seu PPC; não conta como eletiva.")
    if tipo == "extensao":
        return _diag(Motivo.NAO_CONFIRMADA, "A extensão é cumprida ao longo do curso, em ações registradas; acompanhe a carga no progresso curricular.")
    regras = componente_confirmado(ppc, oferta.nome)
    if regras is None:
        return _diag(Motivo.NAO_CONFIRMADA, "Componente sem identificação confiável no catálogo local. Confirme com a coordenação.")
    if regras.slot_optativa or regras.slot_eletiva:
        return _diag(Motivo.NAO_CONFIRMADA, "A lista de oferta não informa qual disciplina é esta turma. Confirme com a coordenação.")
    regras_oferta = componente_no_curso(ppc, oferta.nome, oferta.curso, oferta.ppc)
    if regras_oferta is None:
        return _diag(Motivo.NAO_CONFIRMADA, "As regras desta turma não puderam ser confirmadas no PPC do curso que a oferece. Confirme com a coordenação.")
    if codigos_diferem(oferta.codigo, regras_oferta.codigo):
        return _diag(Motivo.NAO_CONFIRMADA, "O código informado na oferta não corresponde ao componente confirmado no catálogo.")
    if externa and tipo != "eletiva":
        codigo_aluno = (regras.codigo or "").lstrip("0")
        if not codigo_aluno or codigo_aluno != (regras_oferta.codigo or "").lstrip("0"):
            return _diag(Motivo.NAO_CONFIRMADA, "O nome desta turma de outro curso não comprova o aproveitamento em seu PPC. Confirme a identidade ou a equivalência; a turma não foi usada para quitar pendência.")
    if oferta.ch != regras_oferta.ch_total:
        return _diag(Motivo.CARGA, "A carga da LOD diverge da carga confirmada no curso que oferece a turma.")
    if regras.ch_total > 0 and oferta.ch != regras.ch_total:
        if externa:
            return _diag(Motivo.CARGA, f"A turma de outro curso tem {oferta.ch} h/a, enquanto seu PPC registra {regras.ch_total} h/a. Confirme a equivalência com a coordenação.")
        return _diag(Motivo.CARGA, "A carga da LOD diverge da carga confirmada no catálogo.")
    if tipo in CATEGORIAS_FLEXIVEIS:
        usadas = dict.fromkeys(CATEGORIAS_FLEXIVEIS, 0)
        for outra in escolhidas:
            tipo_outra = categoria(ppc, outra.nome)
            if tipo_outra in usadas and not outra.equivale_a:
                usadas[tipo_outra] += outra.ch
        falta = falta_categoria(historico, ppc, tipo) - usadas[tipo]
        if ppc.optativa_excedente_eletiva and tipo in {"optativa", "eletiva"}:
            conjunta = falta_categoria(historico, ppc, "optativa") - usadas["optativa"] - usadas["eletiva"]
            falta = conjunta if tipo == "optativa" else min(falta, conjunta)
        if falta <= 0:
            return _diag(Motivo.SLOT_PREENCHIDO, f"A carga necessária de {ROTULOS_FLEXIVEIS[tipo]} já foi atendida.")
    if aprovada(historico, oferta.nome, aceitar_eletiva=tipo in CATEGORIAS_FLEXIVEIS):
        return _diag(Motivo.JA_APROVADA, f"{oferta.nome} já foi aprovada.")
    if em_andamento(historico, oferta.nome):
        return _diag(Motivo.EM_ANDAMENTO, f"{oferta.nome} está em andamento neste semestre.")

    def pendentes(nomes):
        return [nome for nome in dict.fromkeys(nomes) if not aprovada(historico, nome, aceitar_eletiva=False)]

    faltando = pendentes([*regras.pre_requisitos, *regras_oferta.pre_requisitos])
    requisitos_divergentes = list(dict.fromkeys([*regras.pre_requisitos_divergentes, *regras_oferta.pre_requisitos_divergentes]))
    divergentes = pendentes(requisitos_divergentes)
    if requisitos_divergentes and (faltando or divergentes):
        return _diag(
            Motivo.NAO_CONFIRMADA,
            "O PPC apresenta pré-requisitos divergentes para este componente. "
            f"{'A tabela indica: ' + ', '.join(regras.pre_requisitos) if regras.pre_requisitos else 'A tabela não indica pré-requisito'}; "
            f"a ementa indica: {', '.join(requisitos_divergentes)}. "
            "Confirme a regra com a coordenação.",
            dict.fromkeys([*faltando, *divergentes]),
        )
    if faltando:
        return _diag(Motivo.PREREQ_FALTANDO, f"Pré-requisito pendente: {', '.join(faltando)}.", faltando)
    semestre_atual = semestre_referencia(historico, lod)
    if regras.semestre_minimo and semestre_atual is not None and semestre_atual < regras.semestre_minimo:
        return _diag(Motivo.PREREQ_FALTANDO, f"O PPC prevê {regras.nome} a partir do {regras.semestre_minimo}º semestre; este seria o seu {semestre_atual}º.")
    if (not regras.semestre_minimo and semestre_atual is not None and regras.semestre_ideal > 1
            and categoria(ppc, regras.nome) in {"tcc", "aae"} and semestre_atual < regras.semestre_ideal - 1):
        return _diag(Motivo.PREREQ_FALTANDO, f"O PPC prevê {regras.nome} para o {regras.semestre_ideal}º semestre; este seria o seu {semestre_atual}º.")
    no_lod = any(
        o.turma == oferta.turma and chave(o.curso) == chave(oferta.curso) and nomes_compativeis(o.nome, oferta.nome)
        and (confirmada := componente_confirmado(ppc, o.nome)) is not None and mesmo_componente(confirmada.nome, regras.nome)
        for o in lod.ofertas
    )
    disciplina = disciplina_por_nome(ppc, oferta.nome)
    sem_turma = tipo in CATEGORIAS_ATIVIDADES or bool(disciplina and (disciplina.natureza or "").upper() == "AAE")
    if not no_lod and not sem_turma:
        return _diag(Motivo.SEM_OFERTA, f"{oferta.nome} não aparece na LOD deste semestre.")
    restricao_turno = conferir_turnos(oferta, lod, atividade=sem_turma)
    if restricao_turno is not None:
        return restricao_turno
    for outra in [*escolhidas, *reservadas]:
        if oferta_choca(oferta, outra):
            return _diag(Motivo.CHOQUE, f"Choque de horário com {outra.nome}{f' ({outra.turma})' if outra.turma else ''}.")
    if ch_alvo is not None:
        soma = oferta.ch + sum(o.ch for o in escolhidas)
        if soma > ch_alvo:
            return _diag(Motivo.CARGA, f"A carga combinada ({soma} h/a) passa de {ch_alvo} h/a.")
    if not no_lod:
        detalhe = "Requisitos acadêmicos verificados. Atividade prevista no PPC; realização e horários dependem de confirmação."
    elif oferta.horarios_incompletos:
        detalhe = "Requisitos acadêmicos verificados, mas parte dos horários da turma não foi informada; a compatibilidade depende de confirmação."
    elif not oferta.horarios:
        detalhe = "Requisitos acadêmicos verificados. A turma consta na LOD, mas seus horários não foram informados; a compatibilidade depende de confirmação."
    else:
        detalhe = "Requisitos acadêmicos verificados, com oferta na LOD e sem choque nos horários informados."
    return _diag(Motivo.OK, detalhe)


# Procura na tabela de equivalência uma disciplina de outra matriz que vale
# por obrigatórias pendentes do aluno.
def substituicao(nome, historico, ppc):
    pendentes = None
    for origem, alvos, regra in regras_de_substituicao(ppc):
        if not any(mesmo_componente(nome, n) for n in (origem, *(a.nome for a in alvos))):
            continue
        if pendentes is None:
            pendentes = {chave(d.nome) for d in obrigatorias_pendentes(historico, ppc)}
        if all(chave(a.nome) in pendentes for a in alvos):
            return origem, alvos, regra
    return None


# Escolhe a turma dessa disciplina substituta, se houver, e cita a página da tabela de equivalência.
def escolher_substituto(nome, historico, ppc, lod, escolhidas, ch_alvo=None, reservadas=()):
    achado = substituicao(nome, historico, ppc)
    if achado is None:
        return None
    origem, alvos, regra = achado
    exigida = sum(a.ch_total for a in alvos)
    ofertas = [
        o for o in lod.ofertas
        if mesmo_componente(o.nome, origem) and not outro_curso(o.curso, ppc.curso) and o.ch >= exigida
    ]
    if not ofertas:
        return None
    nomes_alvos = {chave(a.nome) for a in alvos}
    prerequisitos = list(dict.fromkeys(p for a in alvos for p in a.pre_requisitos if chave(p) not in nomes_alvos))
    semestres = [a.semestre_ideal for a in alvos if a.semestre_ideal]
    nova = DisciplinaPPC(nome=origem, tipo="OBR", natureza="DIS", semestre_ideal=min(semestres) if semestres else 0,
                         ch_total=ofertas[0].ch, pre_requisitos=prerequisitos)
    ppc_aux = ppc.model_copy(update={"disciplinas": [*ppc.disciplinas, nova]})
    lod_aux = lod.model_copy(update={"ofertas": [
        o.model_copy(update={"ppc": "", "ch": nova.ch_total}) if o in ofertas else o
        for o in lod.ofertas if o in ofertas or not mesmo_componente(o.nome, origem)
    ]})
    oferta, diagnostico = escolher_turma(origem, historico, ppc_aux, lod_aux, escolhidas, ch_alvo, reservadas)
    oferta = oferta.model_copy(update={"equivale_a": [a.nome for a in alvos]})
    if diagnostico.motivo == Motivo.OK:
        diagnostico = diagnostico.model_copy(update={"detalhe": (
            f"Vale por {' + '.join(a.nome for a in alvos)} no seu PPC (tabela de equivalência, p. {regra.get('pagina_fonte')}). "
            + diagnostico.detalhe
        )})
    return oferta, diagnostico


# Escolhe a turma de uma disciplina. Se houver mais de uma válida, prefere a que não bloqueia
# outras obrigatórias e depois a do próprio curso.
def escolher_turma(nome, historico, ppc, lod, escolhidas, ch_alvo=None, reservadas=()):
    pedido = componente_confirmado(ppc, nome)
    if pedido is None or not any(nomes_compativeis(o.nome, nome) for o in lod.ofertas):
        substituto = escolher_substituto(nome, historico, ppc, lod, escolhidas, ch_alvo, reservadas)
        if substituto is not None:
            return substituto
    candidatas = []
    for oferta in lod.ofertas:
        if not nomes_compativeis(oferta.nome, nome):
            continue
        confirmada = componente_confirmado(ppc, oferta.nome)
        corresponde = bool(pedido and confirmada and mesmo_componente(pedido.nome, confirmada.nome))
        if corresponde or (pedido is None and mesmo_componente(oferta.nome, nome)):
            candidatas.append(oferta)
    if not candidatas:
        turma = "a definir" if alta_disponibilidade(nome) else "PPC"
        carga = pedido.ch_total if pedido is not None else carga_por_nome(ppc, nome)
        candidatas.append(Oferta(nome=nome, turma=turma, ch=carga, ppc=ppc.versao))
    primeira = None
    validas = []
    for oferta in candidatas:
        oferta = _oferta_canonica(oferta, ppc)
        diagnostico = validar_oferta(oferta, historico, ppc, lod, escolhidas, ch_alvo, reservadas)
        if primeira is None or (primeira[1].motivo == Motivo.TURNO and diagnostico.motivo == Motivo.HORARIO_NAO_CONFIRMADO):
            primeira = (oferta, diagnostico)
        if diagnostico.motivo == Motivo.OK:
            validas.append((oferta, diagnostico))
    if len(validas) == 1:
        return validas[0]
    if validas:
        outras = {}
        for outra in lod.ofertas:
            if mesmo_componente(outra.nome, nome) or categoria(ppc, outra.nome) not in CATEGORIAS_OBRIGATORIAS:
                continue
            if validar_oferta(outra, historico, ppc, lod, escolhidas, ch_alvo).motivo == Motivo.OK:
                outras.setdefault(chave(outra.nome), []).append(outra)
        grupos = sorted(outras.values(), key=lambda opcoes: prioridade_curricular(opcoes[0].nome, historico, ppc, lod))

        def prioridade_turma(par):
            oferta = par[0]
            bloqueios = tuple(all(oferta_choca(oferta, outra) for outra in opcoes) for opcoes in grupos)
            horarios = tuple(sorted((h.dia, h.inicio, h.fim) for h in oferta.horarios))
            return (bloqueios, outro_curso(oferta.curso, ppc.curso), oferta.ppc, oferta.turma, horarios,
                    chave(oferta.curso), oferta.codigo or "", oferta.fonte)

        return min(validas, key=prioridade_turma)
    if categoria(ppc, nome) in CATEGORIAS_ATIVIDADES and all(outro_curso(o.curso, ppc.curso) for o in candidatas):
        oferta = Oferta(nome=nome, turma="PPC", ch=pedido.ch_total if pedido else 0, ppc=ppc.versao)
        diagnostico = validar_oferta(oferta, historico, ppc, lod, escolhidas, ch_alvo, reservadas)
        if diagnostico.motivo == Motivo.OK or primeira[1].motivo in {Motivo.CARGA, Motivo.NAO_CONFIRMADA}:
            return oferta, diagnostico
    return primeira


# Pega as obrigatórias pendentes, da mais prioritária para a menos,
# e guarda as que têm turma válida.
def obrigatorias_disponiveis(historico, ppc, lod):
    escolhidas = []
    pendentes = sorted(obrigatorias_pendentes(historico, ppc), key=lambda d: prioridade_curricular(d.nome, historico, ppc, lod))
    for disciplina in pendentes:
        oferta, diagnostico = escolher_turma(disciplina.nome, historico, ppc, lod, escolhidas)
        if diagnostico.motivo == Motivo.OK:
            escolhidas.append(oferta)
    return escolhidas


# Turmas que esta disciplina não pode atrapalhar: para optativa, eletiva e eixo,
# todas as obrigatórias disponíveis; para obrigatória, só as mais prioritárias.
def restricoes_prioritarias(nome, historico, ppc, lod, reservadas):
    if categoria(ppc, nome) in CATEGORIAS_FLEXIVEIS:
        return reservadas
    prioridade = prioridade_curricular(nome, historico, ppc, lod)
    return [o for o in reservadas if prioridade_curricular(o.nome, historico, ppc, lod) < prioridade]


# Confere uma lista de disciplinas (vinda da IA) na ordem de prioridade e monta a sugestão sem choques.
def validar_nomes(nomes, historico, ppc, lod):
    lod = reunir_turmas(lod)
    escolhidas = []
    resultado = []
    reservadas = obrigatorias_disponiveis(historico, ppc, lod)
    ordenados = sorted(nomes, key=lambda nome: (
        categoria(ppc, nome) in CATEGORIAS_FLEXIVEIS,
        prioridade_curricular(nome, historico, ppc, lod),
    ))
    for nome in ordenados:
        nomes_vistos = [nome, *(n for o in escolhidas for n in (o.nome, *o.equivale_a))]
        restricoes = [
            o for o in restricoes_prioritarias(nome, historico, ppc, lod, reservadas)
            if not any(mesmo_componente(n, r) for n in nomes_vistos for r in (o.nome, *o.equivale_a))
        ]
        oferta, diagnostico = escolher_turma(nome, historico, ppc, lod, escolhidas, ppc.ch_max_semestre or None, restricoes)
        resultado.append((oferta, diagnostico))
        if diagnostico.motivo == Motivo.OK:
            escolhidas.append(oferta)
    return resultado
