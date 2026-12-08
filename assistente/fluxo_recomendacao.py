# Fluxo completo de uma consulta: prepara histórico, PPC e LOD, roda a versão escolhida
# e acrescenta a projeção de conclusão e o indicador do ENADE.

from __future__ import annotations

from pathlib import Path

from assistente import ofertas_publicadas
from assistente.balanco import falta_categoria
from assistente.equivalencias import aplicar_equivalencias, carga_substituta
from assistente.historico import APROVACAO, aprovada, carga_contabilizada, em_andamento, historico_anterior_ao_semestre, periodo_academico
from assistente.leitura_arquivos import MAX_TEXTO_LOD_IA, extrair_historico_pdf, identificar_periodo_lod, tentar_lod, texto_lod
from assistente.limites import MAX_OFERTAS, LimiteDocumento, LodIlegivel
from assistente.llm import MODELO_OPENROUTER, candidatos_elegiveis, disponivel, montar_solicitacao, sugerir
from assistente.lod import reunir_turmas, separar_turmas
from assistente.modelos import Historico, ItemHistorico, LOD, Motivo, PPC, Resultado, Situacao
from assistente.nomes import chave, mesmo_componente
from assistente.ppc import (
    CATEGORIAS_ATIVIDADES, CATEGORIAS_OBRIGATORIAS, aplicar_transicao, catalogo, categoria, componente_confirmado, componente_no_curso, curso_afim,
    componente_por_codigo, disciplina_por_nome, nucleo_curso, outro_curso, parse_periodo, selecionar_ppc,
)
from assistente.recomendador import aplicar_diagnosticos, montar_grade, montar_recomendacao, validar_matriz_ppc
from assistente.trajetoria import calcular_enade, estimar_colacao
from assistente.validador import semestre_referencia, substituicao, validar_nomes, validar_oferta

SEM_CANDIDATOS = (
    "Nenhuma disciplina da oferta pode ser sugerida com os turnos escolhidos e o seu histórico; "
    "a IA não foi consultada e nenhum dado foi enviado."
)
TIPOS_HISTORICO = {
    "Optativa": "OPT", "Eletiva": "ELT", "Eixo comum": "LEG", "Atividade (PPC)": "AAE",
    "Estágio (PPC)": "EST", "TCC (PPC)": "TCC", "Extensão (PPC)": "EXT",
}


# Prepara as entradas: tira do histórico o semestre da LOD, escolhe o PPC, aplica transição e equivalências,
# padroniza os nomes pelas disciplinas do PPC, junta e separa turmas e gera avisos para o aluno.
def preparar_recomendacao(historico: Historico, lod: LOD, *, turnos=None, incluir_outros_cursos=None) -> tuple[Historico, PPC, LOD]:
    historico = historico.model_copy(deep=True)
    opcoes = lod.model_dump()
    if turnos is not None:
        opcoes["turnos"] = turnos
    if incluir_outros_cursos is not None:
        opcoes["incluir_outros_cursos"] = incluir_outros_cursos
    lod = LOD.model_validate(opcoes)
    historico = historico_anterior_ao_semestre(historico, lod.periodo)
    ppc = selecionar_ppc(historico.curso, historico.ano_ingresso, historico.semestre_ingresso, historico.faculdade)
    ppc, aviso_transicao = aplicar_transicao(ppc, historico.ano_ingresso, historico.semestre_ingresso)
    if aviso_transicao:
        historico.avisos.append(aviso_transicao)
        dispensados = {chave(nome) for nome in ppc.transicao.get("dispensados") or []}
        lod.ofertas = [oferta for oferta in lod.ofertas if chave(oferta.nome) not in dispensados]
    for item in historico.itens:
        componente = componente_confirmado(ppc, item.nome)
        if componente is not None:
            item.nome = componente.nome
        if item.tipo.upper() == "OPT" and item.situacao in APROVACAO and categoria(ppc, item.nome) == "eletiva":
            historico.avisos.append(
                f"{item.nome} está marcada como OPT no histórico, mas não consta como optativa no PPC selecionado. "
                "Sua carga foi considerada como eletiva; confirme eventuais atualizações do rol com a coordenação."
            )
    for oferta in lod.ofertas:
        oferta.curso = oferta.curso or lod.curso
        componente = componente_por_codigo(ppc, oferta.codigo) or componente_confirmado(ppc, oferta.nome)
        if componente is not None:
            oferta.nome = componente.nome
    de_outra_matriz = [
        oferta.nome for oferta in lod.ofertas
        if oferta.ppc and not outro_curso(oferta.curso, ppc.curso) and componente_confirmado(ppc, oferta.nome) is None
        and categoria(ppc, oferta.nome) == "eletiva" and componente_no_curso(ppc, oferta.nome, oferta.curso, oferta.ppc) is not None
    ]
    if de_outra_matriz:
        ppc = ppc.model_copy(update={"eletivas": [*ppc.eletivas, *dict.fromkeys(de_outra_matriz)]})
    lod.ofertas = [
        oferta for oferta in lod.ofertas
        if nucleo_curso(oferta.curso) == nucleo_curso(ppc.curso) or categoria(ppc, oferta.nome) not in CATEGORIAS_ATIVIDADES
    ]
    lod = reunir_turmas(lod)
    for oferta in lod.ofertas:
        if oferta.ch > 0:
            continue
        componente = componente_no_curso(ppc, oferta.nome, oferta.curso, oferta.ppc)
        if componente is not None:
            oferta.ch = componente.ch_total
        elif nucleo_curso(oferta.curso) == nucleo_curso(ppc.curso):
            oferta.ch = carga_substituta(ppc, oferta.nome)
    lod.ofertas = [turma for oferta in lod.ofertas for turma in separar_turmas(oferta)]
    if historico.ch_eletivas_projetos:
        historico.avisos.append(
            f"O histórico registra {historico.ch_eletivas_projetos} h/a de eletivas por participação em programas e projetos "
            "(Res. COUNI/UFGD 54/2013, art. 14). Essas horas foram somadas às eletivas; confirme o aproveitamento com a coordenação."
        )
    historico = aplicar_equivalencias(historico, ppc)
    outras_matrizes = [m for m in catalogo() if nucleo_curso(m.curso) == nucleo_curso(ppc.curso) and m.versao != ppc.versao]
    dispensados = {chave(nome) for nome in (ppc.transicao or {}).get("dispensados") or []}
    for item in historico.itens:
        if (item.tipo.upper() != "OBR" or item.situacao not in APROVACAO or carga_contabilizada(item) <= 0
                or chave(item.nome) in dispensados or disciplina_por_nome(ppc, item.nome) is not None
                or categoria(ppc, item.nome, item.tipo) != "eletiva"):
            continue
        matriz = next((m for m in outras_matrizes if disciplina_por_nome(m, item.nome) and categoria(m, item.nome) == "obrigatoria"), None)
        if matriz is not None:
            historico.avisos.append(
                f"{disciplina_por_nome(matriz, item.nome).nome} está marcada como OBR no histórico por ser obrigatória no PPC {matriz.versao}, mas não está no seu PPC. "
                "A carga foi contada como eletiva; peça à coordenação a correção no SIGECAD."
            )
    semestre = semestre_referencia(historico, lod)
    if semestre and ppc.integralizacao_max and semestre > ppc.integralizacao_max:
        historico.avisos.append(
            f"Pelo período de ingresso, {lod.periodo} seria o seu {semestre}º semestre, acima do prazo máximo de "
            f"{ppc.integralizacao_max} semestres do PPC. Procure a coordenação sobre a situação da sua matrícula."
        )
    return historico, ppc, lod


# Roda a versão escolhida. A V1 é só local. A V2 a V4 mandam à IA só os candidatos já filtrados
# localmente e conferem a resposta. Sem candidato elegível, a IA não é chamada.
def executar_recomendacao(
    historico: Historico,
    lod: LOD,
    variante: str = "v1",
    *,
    preparadas: tuple[Historico, PPC, LOD] | None = None,
    candidatos: dict[str, str] | None = None,
) -> Resultado:
    entradas = preparadas if preparadas is not None else preparar_recomendacao(historico, lod)
    historico, ppc, lod = (entrada.model_copy(deep=True) for entrada in entradas)
    if variante in {"v1", "v4"}:
        validar_matriz_ppc(historico, ppc)
    if variante == "v1":
        resultado = montar_grade(historico, ppc, lod)
    else:
        if not disponivel():
            raise ValueError("Configure o OpenRouter para comparar V2, V3 e V4. Uma execução de V1 não substitui essas versões na avaliação.")
        if candidatos is None:
            candidatos = candidatos_elegiveis(ppc, lod, historico)
        if candidatos:
            estruturado = variante in {"v3", "v4"}
            solicitacao = montar_solicitacao(historico, ppc, lod, estruturado, candidatos)
            nomes, provedor = sugerir(solicitacao, candidatos, estruturado)
            resultado = aplicar_diagnosticos(nomes, validar_nomes(nomes, historico, ppc, lod), historico, ppc, lod, variante)
            resultado.modelo, resultado.provedor = MODELO_OPENROUTER, provedor
        else:
            resultado = aplicar_diagnosticos([], [], historico, ppc, lod, variante)
            resultado.avisos.append(SEM_CANDIDATOS)
    _anotar_trajetoria(resultado, historico, ppc, lod)
    return resultado


# Completa o resultado com avisos, itens a confirmar, projeção de conclusão e ENADE.
def _anotar_trajetoria(resultado: Resultado, historico: Historico, ppc: PPC, lod: LOD) -> None:
    resultado.turnos = list(lod.turnos)
    resultado.fontes_oferta = list(lod.fontes)
    resultado.incluir_outros_cursos = lod.incluir_outros_cursos
    resultado.avisos.extend(historico.avisos)
    vistos = set()
    sugeridas = [nome for item in resultado.recomendadas for nome in (item.nome, *item.equivale_a)]
    flexiveis_completas = {tipo for tipo in ("optativa", "eletiva", "eixo") if falta_categoria(historico, ppc, tipo) <= 0}
    if ppc.optativa_excedente_eletiva and "eletiva" not in flexiveis_completas:
        flexiveis_completas.discard("optativa")
    for oferta in lod.ofertas:
        if outro_curso(oferta.curso, ppc.curso) and not lod.incluir_outros_cursos:
            continue
        if categoria(ppc, oferta.nome) in flexiveis_completas or any(mesmo_componente(oferta.nome, nome) for nome in sugeridas):
            continue
        if categoria(ppc, oferta.nome) == "extensao" or substituicao(oferta.nome, historico, ppc) is not None:
            continue
        diagnostico = validar_oferta(oferta, historico, ppc, lod, [])
        identificador = (oferta.nome, oferta.curso)
        if aprovada(historico, oferta.nome) or em_andamento(historico, oferta.nome):
            continue
        if outro_curso(oferta.curso, ppc.curso) and ("sem identificação confiável" in diagnostico.detalhe or (
                categoria(ppc, oferta.nome) not in CATEGORIAS_OBRIGATORIAS and not curso_afim(oferta.curso, ppc.curso))):
            continue
        if diagnostico.motivo in {Motivo.NAO_CONFIRMADA, Motivo.CARGA} and identificador not in vistos:
            item = montar_recomendacao(oferta, diagnostico, ppc)
            item.origem = "Aproveitamento a confirmar"
            resultado.a_confirmar.append(item)
            vistos.add(identificador)
    if not lod.incluir_outros_cursos and any(outro_curso(o.curso, ppc.curso) for o in lod.ofertas):
        resultado.avisos.append("Há turmas de outros cursos nos arquivos, desconsideradas porque essa opção não foi marcada.")
    nao_confirmadas = {o.nome for o in lod.ofertas if not outro_curso(o.curso, ppc.curso) and componente_confirmado(ppc, o.nome) is None}
    if nao_confirmadas:
        resultado.avisos.append(
            f"{len(nao_confirmadas)} componente(s) da oferta não puderam ser confirmados no catálogo e não foram sugeridos. Confira com a coordenação."
        )
    plano = [
        ItemHistorico(nome=r.nome, periodo=lod.periodo, ch=r.ch, situacao=Situacao.MA, tipo=TIPOS_HISTORICO.get(r.origem, "OBR"))
        for r in resultado.recomendadas
    ]
    resultado.colacao = estimar_colacao(historico, ppc, lod, plano)
    periodo_colacao = parse_periodo(resultado.colacao.periodo or "")
    if periodo_colacao and ppc.integralizacao_max and historico.semestre_ingresso in {1, 2}:
        ano, parte = periodo_colacao
        ordem = (ano - historico.ano_ingresso) * 2 + parte - historico.semestre_ingresso + 1
        if ordem > ppc.integralizacao_max:
            resultado.avisos.append(
                f"A conclusão estimada ({resultado.colacao.periodo.replace('.', '-')}) seria o seu {ordem}º semestre, "
                f"depois do prazo máximo de {ppc.integralizacao_max} semestres do PPC. Converse com a coordenação sobre a prorrogação do prazo."
            )
    if len(lod.turnos) < 3:
        resultado.colacao.detalhe += " A projeção depende de futuras ofertas compatíveis com seus turnos; esses horários futuros não estão confirmados."
    resultado.enade = calcular_enade(historico, ppc)


# Compara a sugestão com as disciplinas em que o aluno está matriculado (MA), para o registro de acertos.
def acerto_matricula(historico: Historico, ppc: PPC, resultado: Resultado) -> tuple[int, int, int] | None:
    matriculadas = list(dict.fromkeys((componente_confirmado(ppc, item.nome) or item).nome for item in historico.itens if item.situacao == Situacao.MA))
    if not matriculadas:
        return None
    composicao = [nome for item in resultado.recomendadas for nome in (item.nome, *item.equivale_a)]
    alternativas = [nome for item in resultado.alternativas for nome in (item.nome, *item.equivale_a)]

    def acertos(nomes):
        return sum(1 for alvo in matriculadas if any(mesmo_componente(alvo, nome) for nome in nomes))

    return acertos(composicao), acertos(composicao + alternativas), len(matriculadas)


# Lê o histórico e as LODs enviadas (ou a oferta guardada no site), confere se são do mesmo semestre
# e junta tudo numa LOD só. Se uma LOD não for legível, guarda o texto para a leitura com IA.
def carregar_entradas(hist_path: Path, lod_paths: list[Path], *, nomes_lod=None, externas=None,
                      usar_publicadas: bool = False, publicadas_externas: bool = False) -> tuple[Historico, LOD]:
    if hist_path.suffix.lower() != ".pdf":
        raise ValueError("O histórico acadêmico precisa ser o PDF emitido pelo SIGECAD.")
    historico = extrair_historico_pdf(hist_path)
    caminhos = list(lod_paths)
    nomes = list(nomes_lod or [p.name for p in caminhos])
    origens_externas = list(externas or [False] * len(caminhos))
    if len(nomes) != len(caminhos) or len(origens_externas) != len(caminhos):
        raise ValueError("As informações dos arquivos de oferta estão incompletas.")
    if len(caminhos) > 4:
        raise ValueError("Envie até quatro listas de oferta.")
    usou_guardada = False
    if all(origens_externas):
        if not usar_publicadas:
            raise ValueError("Envie de uma a quatro listas de oferta.")
        guardada = ofertas_publicadas.do_curso(historico.curso, historico.codigo_curso)
        if guardada is None:
            raise ValueError("O site ainda não tem a lista de oferta do seu curso. Envie a lista de oferta do semestre.")
        ultimo = max((p for p in (parse_periodo(item.periodo) for item in historico.itens) if p), default=None)
        if ultimo and (parse_periodo(guardada["periodo"]) or (0, 0)) < ultimo:
            raise ValueError(
                f"A lista de oferta do seu curso guardada no site é de {guardada['periodo']}, anterior ao seu histórico. "
                "Envie a lista de oferta do semestre atual.")
        usou_guardada = True
        caminhos.insert(0, ofertas_publicadas.caminho(guardada))
        nomes.insert(0, ofertas_publicadas.rotulo(guardada))
        origens_externas.insert(0, False)
    ofertas, periodos, fontes = [], set(), []
    matriculas = {periodo_academico(item.periodo) for item in historico.itens if item.situacao == Situacao.MA}

    def conferir_periodo(periodo: str) -> None:
        if not periodo:
            return
        if periodos and periodo not in periodos:
            raise ValueError("As listas de oferta são de semestres diferentes. Use arquivos do mesmo semestre.")
        if matriculas and periodo_academico(periodo) not in matriculas:
            ano, semestre = max(matriculas)
            raise ValueError(f"Esta lista de oferta é de {periodo}, mas o histórico tem matrícula em andamento em {ano}-{semestre}. "
                             "Envie a lista de oferta desse semestre.")

    def adicionar(caminho: Path, nome: str, externa: bool, curso_padrao: str = "", guardada: bool = False) -> None:
        try:
            parcial = tentar_lod(caminho)
        except LimiteDocumento:
            raise
        except ValueError as exc:
            if guardada:
                raise
            try:
                texto = texto_lod(caminho).strip()
            except ValueError:
                texto = ""
            if len(texto) < 40 or len(texto.encode("utf-8")) > MAX_TEXTO_LOD_IA:
                raise
            conferir_periodo(identificar_periodo_lod(caminho, "", nome))
            raise LodIlegivel(str(exc), str(caminho), texto) from exc
        periodo = identificar_periodo_lod(caminho, parcial.periodo, nome)
        if not periodo:
            raise ValueError("Não consegui identificar o semestre da oferta. Inclua o período no nome do arquivo, por exemplo LOD_2026-2.pdf.")
        conferir_periodo(periodo)
        periodos.add(periodo)
        fonte = (nome if guardada else Path(nome).name)[:256]
        fontes.append(fonte)
        for oferta in parcial.ofertas:
            origem = oferta.curso or parcial.curso or curso_padrao
            if externa and not origem:
                raise ValueError("Uma oferta adicional não identifica o curso de origem. Envie uma LOD com essa informação.")
            oferta.curso = origem or historico.curso
            oferta.fonte = fonte
            ofertas.append(oferta)
            if len(ofertas) > MAX_OFERTAS:
                raise LimiteDocumento("As ofertas combinadas excedem o limite de 1.000 registros.")

    for indice, (caminho, nome, externa) in enumerate(zip(caminhos, nomes, origens_externas)):
        adicionar(caminho, nome, externa, guardada=usou_guardada and indice == 0)
    if len(periodos) != 1:
        raise ValueError("As listas de oferta são de semestres diferentes. Use arquivos do mesmo semestre.")
    if publicadas_externas:
        cobertos = {nucleo_curso(oferta.curso) for oferta in ofertas}
        for guardada in ofertas_publicadas.de_outros_cursos(historico.curso, historico.codigo_curso, next(iter(periodos))):
            if nucleo_curso(guardada["curso"]) in cobertos or len(fontes) >= 4:
                continue
            adicionar(ofertas_publicadas.caminho(guardada), ofertas_publicadas.rotulo(guardada), True, guardada["curso"], guardada=True)
            cobertos.add(nucleo_curso(guardada["curso"]))
    return historico, LOD(curso=historico.curso, periodo=periodos.pop(), ofertas=ofertas, fontes=fontes)
