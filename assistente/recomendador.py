# Monta o resultado: a sugestão da V1 (seleção algorítmica local), a composição da V4
# e, na V2 e na V3, a lista da IA conferida pelo validador, com alternativas e pendências.

from __future__ import annotations

from assistente.balanco import falta_categoria, obrigatorias_pendentes, resumo
from assistente.historico import aprovada
from assistente.modelos import Diagnostico, Historico, LOD, Motivo, Oferta, PPC, Recomendacao, Resultado
from assistente.nomes import chave, limpar_rotulo, mesmo_componente, nomes_compativeis
from assistente.ofertas_historicas import alta_disponibilidade, semestres_no_curso
from assistente.ppc import (
    CATEGORIAS_ATIVIDADES, CATEGORIAS_FLEXIVEIS, CATEGORIAS_OBRIGATORIAS, casa_unidade, categoria, cursos_afins,
    componente_confirmado, disciplina_por_nome, grau_curso, grau_ppc, modalidade_curso, modalidade_ppc, nucleo_curso, outro_curso,
)
from assistente.validador import (
    escolher_substituto, escolher_turma, obrigatorias_disponiveis, prioridade_curricular, substituicao, validar_oferta,
)

ORIGENS = {
    "obrigatoria": "Obrigatória", "optativa": "Optativa", "eletiva": "Eletiva", "eixo": "Eixo comum",
    "aae": "Atividade (PPC)", "estagio": "Estágio (PPC)", "tcc": "TCC (PPC)", "extensao": "Extensão (PPC)",
}
AVISO_CARGA = "Confirme a carga horária de {} antes da matrícula; a disciplina não entrou no total de horas sugeridas."


# Recusa o PPC se ele não for do mesmo curso, unidade, grau e modalidade do histórico.
def validar_matriz_ppc(historico: Historico, ppc: PPC) -> None:
    grau_historico = grau_curso(historico.curso)
    if (
        nucleo_curso(ppc.curso) != nucleo_curso(historico.curso)
        or not casa_unidade(historico.faculdade, ppc)
        or (grau_historico and grau_ppc(ppc) and grau_historico != grau_ppc(ppc))
        or modalidade_ppc(ppc) != modalidade_curso(historico.curso, historico.faculdade)
    ):
        raise ValueError("O PPC selecionado não corresponde ao curso, à unidade, ao grau ou à modalidade do histórico.")


# Texto curto que explica por que a disciplina foi sugerida.
def _justificativa(oferta: Oferta, diagnostico: Diagnostico, ppc: PPC) -> str:
    if diagnostico.motivo != Motivo.OK:
        return diagnostico.detalhe
    disciplina = disciplina_por_nome(ppc, oferta.nome)
    tipo = categoria(ppc, oferta.nome)
    if disciplina and categoria(ppc, disciplina.nome) in CATEGORIAS_OBRIGATORIAS:
        if disciplina.semestre_ideal > 0 and ppc.semestralizacao_confiavel:
            partes = [f"Pendente no PPC (semestre ideal {disciplina.semestre_ideal}º)."]
        else:
            partes = ["Pendente no PPC, sem semestre ideal publicado para este componente."]
    elif tipo in {"optativa", "eletiva"}:
        partes = [f"Ainda falta carga de {tipo}."]
    else:
        partes = [diagnostico.detalhe]
    if tipo == "aae" and not oferta.horarios:
        partes.append("Exigência do PPC, sem turma nesta oferta.")
    if tipo in CATEGORIAS_FLEXIVEIS:
        partes.append("Uma opção de composição; outras alternativas elegíveis podem substituí-la.")
    if not oferta.horarios or oferta.horarios_incompletos:
        partes.append(diagnostico.detalhe)
    return " ".join(partes)


# Converte turma e diagnóstico no item mostrado na página.
def montar_recomendacao(oferta: Oferta, diagnostico: Diagnostico, ppc: PPC) -> Recomendacao:
    return Recomendacao(
        nome=limpar_rotulo(oferta.nome),
        origem="Obrigatória" if oferta.equivale_a else ORIGENS.get(categoria(ppc, oferta.nome), "Oferta"),
        ch=oferta.ch,
        turma=oferta.turma,
        curso_oferta=oferta.curso,
        fonte_oferta=oferta.fonte,
        horarios=oferta.horarios,
        diagnostico=diagnostico,
        justificativa=diagnostico.detalhe if oferta.equivale_a else _justificativa(oferta, diagnostico, ppc),
        equivale_a=list(oferta.equivale_a),
    )


# Acrescenta as alternativas: obrigatórias elegíveis que ficaram fora pelo limite de carga (V1 e V4)
# e optativas ou eletivas que podem substituir itens da sugestão.
def _com_alternativas(resultado: Resultado, historico: Historico, ppc: PPC, lod: LOD) -> Resultado:
    disponiveis = obrigatorias_disponiveis(historico, ppc, lod)
    reservadas = list(disponiveis)
    vistos = {chave(o.nome) for o in reservadas}
    presentes = set()
    for item in resultado.recomendadas:
        if (categoria(ppc, item.nome) in CATEGORIAS_OBRIGATORIAS or item.equivale_a) and chave(item.nome) not in vistos:
            reservadas.append(Oferta(nome=item.nome, turma=item.turma, ch=item.ch, horarios=item.horarios, equivale_a=item.equivale_a))
            vistos.add(chave(item.nome))
        presentes.update(chave(n) for n in (item.nome, *item.equivale_a))
    resultado.alternativas = []
    alternativas_vistas = set()
    if resultado.variante in {"v1", "v4"}:
        for oferta in disponiveis:
            identificador = chave(oferta.nome)
            if identificador in alternativas_vistas or presentes & {identificador, *(chave(n) for n in oferta.equivale_a)}:
                continue
            diagnostico = Diagnostico(motivo=Motivo.OK, detalhe="Elegível; ficou fora do exemplo pelo limite de carga do semestre.")
            item = montar_recomendacao(oferta, diagnostico, ppc)
            item.justificativa = diagnostico.detalhe
            resultado.alternativas.append(item)
            alternativas_vistas.add(identificador)
    for nome in sorted({o.nome for o in lod.ofertas if categoria(ppc, o.nome) in CATEGORIAS_FLEXIVEIS}, key=chave):
        if chave(nome) in presentes:
            continue
        oferta, diagnostico = escolher_turma(nome, historico, ppc, lod, reservadas)
        if diagnostico.motivo == Motivo.OK and chave(oferta.nome) not in alternativas_vistas:
            resultado.alternativas.append(montar_recomendacao(oferta, diagnostico, ppc))
            alternativas_vistas.add(chave(oferta.nome))
    return resultado


# Diz em que semestre a disciplina costuma ter turma, quando não é o atual.
def _previsao(nome: str, historico: Historico, lod: LOD) -> str:
    try:
        atual = int(lod.periodo.replace(".", "-").rsplit("-", 1)[1])
    except (IndexError, ValueError):
        return ""
    semestres = semestres_no_curso(nome, historico.curso)
    if semestres and atual not in semestres:
        return f"costuma ter turma no {sorted(semestres)[0]}º semestre"
    return ""


# Sugere a disciplina de outra matriz que vale pela pendente.
def _dica_substituto(nome: str, historico: Historico, ppc: PPC) -> str:
    achado = substituicao(nome, historico, ppc)
    if achado is None:
        return ""
    origem, alvos, _ = achado
    vale_por = "esta disciplina" if len(alvos) == 1 else " + ".join(a.nome for a in alvos)
    return f"ou {origem} ({sum(a.ch_total for a in alvos)} h/a), que vale por {vale_por}"


# Acha na LOD a turma da disciplina do PPC.
def _oferta_da_lod(lod: LOD, nome: str, ppc: PPC) -> Oferta | None:
    pedido = componente_confirmado(ppc, nome)
    if pedido is None:
        return None
    for oferta in lod.ofertas:
        if not nomes_compativeis(oferta.nome, nome):
            continue
        confirmada = componente_confirmado(ppc, oferta.nome)
        if confirmada is not None and mesmo_componente(pedido.nome, confirmada.nome):
            return oferta
    return None


# V4: parte da lista da IA e completa localmente, primeiro com as obrigatórias pendentes por prioridade,
# depois com optativas e eletivas, sem passar do limite de carga.
def _recomendacoes_v4(nomes: list[str], historico: Historico, ppc: PPC, lod: LOD) -> list[Recomendacao]:
    escolhidas: list[Oferta] = []
    recomendadas: list[Recomendacao] = []
    vistos: set[str] = set()

    def incluir(nome: str) -> None:
        if chave(nome) in vistos:
            return
        oferta, diagnostico = escolher_turma(nome, historico, ppc, lod, escolhidas, ppc.ch_max_semestre or None)
        if diagnostico.motivo != Motivo.OK:
            return
        vistos.update(chave(n) for n in (oferta.nome, *oferta.equivale_a))
        escolhidas.append(oferta)
        recomendadas.append(montar_recomendacao(oferta, diagnostico, ppc))

    obrigatorias = {d.nome for d in obrigatorias_pendentes(historico, ppc) if categoria(ppc, d.nome) != "extensao"}
    obrigatorias.update(nome for nome in nomes if categoria(ppc, nome) in CATEGORIAS_OBRIGATORIAS)
    for nome in sorted(obrigatorias, key=lambda n: prioridade_curricular(n, historico, ppc, lod)):
        incluir(nome)
    for nome in nomes:
        if categoria(ppc, nome) not in CATEGORIAS_OBRIGATORIAS:
            incluir(nome)

    def prioridade(oferta: Oferta) -> tuple[int, str]:
        disciplina = disciplina_por_nome(ppc, oferta.nome)
        return (disciplina.semestre_ideal if disciplina else 50), oferta.nome

    for oferta in sorted(lod.ofertas, key=prioridade):
        if categoria(ppc, oferta.nome) in CATEGORIAS_FLEXIVEIS:
            incluir(oferta.nome)
    return recomendadas


# Item de pendência para carga de eixo comum ou de eletivas sem turma disponível.
def _pendencia_de_carga(tipo: str, falta: int, historico: Historico, ppc: PPC) -> Recomendacao:
    if tipo == "eixo":
        exemplos = [
            d.nome for d in ppc.disciplinas
            if d.tipo.upper() == "UNIV" and not d.slot_eixo_universidade and not aprovada(historico, d.nome)
        ]
        return Recomendacao(
            nome="Eixo temático comum à Universidade", origem="Eixo comum", ch=falta, turma="—",
            diagnostico=Diagnostico(motivo=Motivo.SEM_OFERTA, detalhe="Carga de eixo comum pendente e sem turma nas ofertas consultadas."),
            justificativa="Carga de eixo comum pendente no PPC.",
            exemplos=exemplos,
            dica="Procure as turmas de eixo comum oferecidas pela UFGD e confirme com a coordenação se valem para o seu PPC."
            + (" Exemplos citados no PPC (lista parcial)" if exemplos else ""),
        )
    return Recomendacao(
        nome="Disciplinas eletivas", origem="Eletivas", ch=falta, turma="—",
        diagnostico=Diagnostico(motivo=Motivo.SEM_OFERTA, detalhe="Carga de eletivas pendente e sem turma elegível nas ofertas consultadas."),
        justificativa="Carga de eletivas pendente no PPC.",
        dica="Podem ser disciplinas de outros cursos"
        + (", e optativas do seu PPC além da carga exigida de optativas também contam" if ppc.optativa_excedente_eletiva else "")
        + ". O site só sugere como eletiva turmas do seu curso"
        + (f" e de {' e '.join(cursos_afins(ppc.curso))}, com a opção de outros cursos marcada" if cursos_afins(ppc.curso) else "")
        + "; para disciplinas de outros cursos, confirme o aproveitamento com a coordenação.",
    )


# V1: percorre as obrigatórias pendentes por prioridade e escolhe as turmas,
# depois completa com optativas e eletivas até o limite de carga do PPC.
def montar_grade(historico: Historico, ppc: PPC, lod: LOD, variante: str = "v1") -> Resultado:
    ch_alvo = ppc.ch_max_semestre or None
    if variante in {"v1", "v4"}:
        validar_matriz_ppc(historico, ppc)
    escolhidas: list[Oferta] = []
    recomendadas: list[Recomendacao] = []
    bloqueadas: list[Recomendacao] = []
    pendencias: list[Recomendacao] = []
    vistos: set[str] = set()
    avisos: list[str] = []

    for disciplina in sorted(obrigatorias_pendentes(historico, ppc), key=lambda d: prioridade_curricular(d.nome, historico, ppc, lod)):
        tipo = categoria(ppc, disciplina.nome)
        if chave(disciplina.nome) in vistos or tipo == "extensao":
            continue
        oferta = _oferta_da_lod(lod, disciplina.nome, ppc)
        if oferta is None and (tipo in CATEGORIAS_ATIVIDADES or (disciplina.natureza or "").upper() == "AAE"):
            oferta = Oferta(nome=disciplina.nome, turma="PPC", ch=disciplina.ch_total, ppc=ppc.versao)
        substituida = oferta is None
        if substituida:
            par = escolher_substituto(disciplina.nome, historico, ppc, lod, escolhidas, ch_alvo)
            if par is None:
                pendencias.append(Recomendacao(
                    nome=disciplina.nome,
                    origem=ORIGENS.get(tipo, "Oferta"),
                    ch=disciplina.ch_total,
                    turma="a definir" if alta_disponibilidade(disciplina.nome) else "—",
                    diagnostico=Diagnostico(motivo=Motivo.SEM_OFERTA, detalhe="Pendente no PPC e sem turma nesta LOD."),
                    justificativa="Não consta na LOD enviada; uma eventual turma em outro curso depende de confirmação.",
                    previsao=_previsao(disciplina.nome, historico, lod),
                    substituto=_dica_substituto(disciplina.nome, historico, ppc),
                ))
                vistos.add(chave(disciplina.nome))
                continue
        else:
            par = escolher_turma(oferta.nome, historico, ppc, lod, escolhidas, ch_alvo)
        oferta, diagnostico = par
        recomendacao = montar_recomendacao(oferta, diagnostico, ppc)
        vistos.add(chave(oferta.nome))
        if substituida:
            vistos.update(chave(n) for n in oferta.equivale_a)
        if diagnostico.motivo == Motivo.OK:
            escolhidas.append(oferta)
            recomendadas.append(recomendacao)
        elif diagnostico.motivo != Motivo.CARGA and not (
            substituida and any(mesmo_componente(b.nome, recomendacao.nome) for b in bloqueadas)
        ):
            bloqueadas.append(recomendacao)

    cargas_pendentes = {tipo: falta_categoria(historico, ppc, tipo) for tipo in ("optativa", "eletiva", "eixo")}
    preenchido = dict.fromkeys(cargas_pendentes, 0)
    sem_espaco: set[str] = set()

    def prioridade(oferta: Oferta) -> tuple:
        disciplina = disciplina_por_nome(ppc, oferta.nome)
        horarios = tuple(sorted((h.dia, h.inicio, h.fim) for h in oferta.horarios))
        return ((disciplina.semestre_ideal if disciplina else 50), oferta.nome, oferta.turma, horarios,
                chave(oferta.curso), oferta.codigo or "", oferta.fonte)

    for oferta in sorted(lod.ofertas, key=prioridade):
        tipo = categoria(ppc, oferta.nome)
        if chave(oferta.nome) in vistos or tipo not in cargas_pendentes or preenchido[tipo] >= cargas_pendentes[tipo]:
            continue
        if (ppc.optativa_excedente_eletiva and tipo in {"optativa", "eletiva"}
                and preenchido["optativa"] + preenchido["eletiva"] >= cargas_pendentes["optativa"]):
            continue
        if oferta.ch <= 0:
            if not outro_curso(oferta.curso, ppc.curso):
                avisos.append(f"Não foi possível confirmar a carga horária de {oferta.nome} na LOD ou no PPC selecionado.")
            continue
        diagnostico = validar_oferta(oferta, historico, ppc, lod, escolhidas, ch_alvo)
        if diagnostico.motivo != Motivo.OK:
            if diagnostico.motivo == Motivo.CARGA:
                sem_espaco.add(tipo)
            continue
        escolhidas.append(oferta)
        recomendadas.append(montar_recomendacao(oferta, diagnostico, ppc))
        vistos.add(chave(oferta.nome))
        preenchido[tipo] += oferta.ch

    for tipo in ("eixo", "eletiva"):
        falta = cargas_pendentes[tipo] - preenchido[tipo]
        if tipo == "eletiva" and ppc.optativa_excedente_eletiva:
            falta = min(falta, cargas_pendentes["optativa"] - preenchido["optativa"] - preenchido["eletiva"])
        if falta > 0 and tipo not in sem_espaco:
            pendencias.append(_pendencia_de_carga(tipo, falta, historico, ppc))

    return _com_alternativas(Resultado(
        variante=variante,
        curso=historico.curso,
        ppc_curso=ppc.curso,
        ppc_versao=ppc.versao,
        ppc_vigencia=ppc.vigencia,
        periodo_lod=lod.periodo,
        recomendadas=recomendadas,
        pendencias=pendencias,
        bloqueadas=bloqueadas[:12],
        categorias=resumo(historico, ppc),
        avisos=avisos,
        ch_sugerida=sum(recomendacao.ch for recomendacao in recomendadas),
        ch_limite=ch_alvo or 0,
    ), historico, ppc, lod)


# Monta o resultado da versão. Na V4, usa a composição local. Na V2 e na V3, mostra a lista da IA
# já conferida e só aponta as obrigatórias que a IA deixou de fora, sem completá-las.
def aplicar_diagnosticos(
    nomes: list[str],
    pares: list[tuple[Oferta, Diagnostico]],
    historico: Historico,
    ppc: PPC,
    lod: LOD,
    variante: str,
) -> Resultado:
    base = montar_grade(historico, ppc, lod, variante)
    if variante == "v4":
        recomendadas = _recomendacoes_v4(nomes, historico, ppc, lod)
        ocupadas = {chave(item.nome) for item in (*recomendadas, *base.pendencias)}
        bloqueadas = [item for item in base.bloqueadas if chave(item.nome) not in ocupadas]
        base.omissoes = []
    else:
        recomendadas = []
        bloqueadas = []
        for oferta, diagnostico in pares:
            recomendacao = montar_recomendacao(oferta, diagnostico, ppc)
            if diagnostico.motivo == Motivo.OK:
                recomendadas.append(recomendacao)
            elif not any(mesmo_componente(oferta.nome, item.nome) for item in base.pendencias):
                bloqueadas.append(recomendacao)
        presentes = {chave(item.nome) for item in recomendadas}
        for item in base.recomendadas:
            if (categoria(ppc, item.nome) in CATEGORIAS_OBRIGATORIAS or item.equivale_a) and chave(item.nome) not in presentes:
                base.omissoes.append(item.model_copy(update={
                    "justificativa": "Componente obrigatório elegível e compatível com a prioridade curricular, mas não incluído na lista da IA. Analise esta pendência antes de decidir a matrícula."
                }))
    base.recomendadas = recomendadas
    base.bloqueadas = bloqueadas
    base.avisos = [AVISO_CARGA.format(item.nome) for item in recomendadas if item.ch <= 0]
    base.ch_sugerida = sum(item.ch for item in recomendadas)
    return _com_alternativas(base, historico, ppc, lod)
