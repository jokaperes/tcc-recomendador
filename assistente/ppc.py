# Leitura dos PPCs em JSON, escolha do PPC do aluno e consultas sobre disciplinas e categorias.

from __future__ import annotations

import json
import re
import time
from functools import lru_cache
from pathlib import Path

from assistente.modelos import DisciplinaPPC, PPC
from assistente.nomes import PRIMEIRAS_ORDENS, _base_e_ordem, chave, mesmo_componente, nomes_compativeis

DADOS = Path(__file__).resolve().parent.parent / "dados"

# Categorias de componentes: atividades sem turma, obrigatórias e flexíveis.
CATEGORIAS_ATIVIDADES = frozenset({"aae", "estagio", "tcc", "extensao"})
CATEGORIAS_OBRIGATORIAS = CATEGORIAS_ATIVIDADES | {"obrigatoria"}
CATEGORIAS_FLEXIVEIS = frozenset({"optativa", "eletiva", "eixo"})
_PREFIXOS_CURSO = ("bacharelado em ", "bacharel em ", "licenciatura em ", "tecnologia em ", "tecnologo em ", "graduacao em ", "curso de ")

_CACHE: list[PPC] | None = None
_CACHE_ASSINATURA: tuple[int, float] = (-1, -1.0)
_CACHE_CONFERIDO = 0.0


def _int(valor) -> int:
    try:
        return int(valor)
    except (TypeError, ValueError):
        return 0


def _dic(valor) -> dict:
    return valor if isinstance(valor, dict) else {}


# Extrai (ano, semestre) de textos como "2026-2" ou "2026/2".
def parse_periodo(texto: str | None) -> tuple[int, int] | None:
    if not texto:
        return None
    achado = re.search(r"(20\d{2})\s*[./_-]?\s*([12])", str(texto))
    if achado:
        return int(achado[1]), int(achado[2])
    achado = re.search(r"(20\d{2})", str(texto))
    return (int(achado[1]), 1) if achado else None


# Nome do curso sem grau, turno, modalidade e habilitação, para comparar cursos.
@lru_cache(maxsize=4096)
def nucleo_curso(curso: str) -> str:
    nome = re.sub(r"\s+(matutino|vespertino|noturno|diurno|integral)$", "", chave(curso))
    for prefixo in _PREFIXOS_CURSO:
        if nome.startswith(prefixo):
            nome = nome[len(prefixo):]
    nome = re.sub(r"\s*[-–]\s*(bacharelado|licenciatura|tecnologico|tecnologo)$", "", nome)
    nome = re.sub(r"\s+(bacharelado|licenciatura)$", "", nome)
    nome = re.sub(r"\s*(?:[-–,]\s*)?(?:com\s+)?habilitacao em .*$", "", nome)
    nome = nome.replace(" educacao a distancia", " ").replace(" semipresencial", " ")
    return re.sub(r"\s+", " ", re.sub(r"\bead\b", " ", nome)).strip()


# A turma é de outro curso?
def outro_curso(curso_oferta: str, curso: str) -> bool:
    return bool(curso_oferta) and nucleo_curso(curso_oferta) != nucleo_curso(curso)


@lru_cache(maxsize=1)
def _grupos_afins() -> tuple[tuple[str, ...], ...]:
    arquivo = DADOS / "cursos_afins.json"
    if not arquivo.is_file():
        return ()
    return tuple(tuple(grupo) for grupo in json.loads(arquivo.read_text(encoding="utf-8")).get("grupos", []))


# Cursos afins ao do aluno, conforme dados/cursos_afins.json.
def cursos_afins(curso: str) -> list[str]:
    nucleo = nucleo_curso(curso)
    return [outro for grupo in _grupos_afins() if nucleo in {nucleo_curso(c) for c in grupo}
            for outro in grupo if nucleo_curso(outro) != nucleo]


# O curso da turma é afim ao do aluno?
def curso_afim(curso_oferta: str, curso: str) -> bool:
    return nucleo_curso(curso_oferta) in {nucleo_curso(c) for c in cursos_afins(curso)}


# Grau do curso: bacharelado, licenciatura ou tecnologia.
def grau_curso(curso: str) -> str:
    nome = chave(curso)
    if "licenciatura" in nome:
        return "licenciatura"
    if re.search(r"\b(tecnologia|tecnologo)\b", nome):
        return "tecnologia"
    return "bacharelado" if "bacharelado" in nome else ""


# Modalidade do curso: presencial, EaD ou semipresencial.
def modalidade_curso(curso: str, unidade: str = "") -> str:
    nome = f"{chave(curso)} {chave(unidade)}"
    if "semipresencial" in nome:
        return "semipresencial"
    if "faead" in nome or "educacao a distancia" in nome or re.search(r"\bead\b", nome):
        return "ead"
    return "presencial"


def grau_ppc(ppc: PPC) -> str:
    return chave(ppc.grau) or grau_curso(ppc.curso)


def modalidade_ppc(ppc: PPC) -> str:
    return chave(ppc.modalidade) or modalidade_curso(ppc.curso, ppc.unidade)


def _disciplina(bruto: dict) -> DisciplinaPPC | None:
    if not isinstance(bruto, dict) or not bruto.get("nome"):
        return None
    dados = dict(bruto)
    prerequisito = dados.get("pre_requisitos") or []
    if isinstance(prerequisito, str):
        dados["pre_requisitos"] = [prerequisito] if prerequisito.strip() else []
    dados["ch_total"] = _int(dados.get("ch_total") or 0)
    dados["semestre_ideal"] = _int(dados.get("semestre_ideal") or 0)
    try:
        return DisciplinaPPC.model_validate(dados)
    except Exception:
        return None


# Lê o JSON de um PPC e monta o objeto PPC com disciplinas, optativas, eletivas e cargas exigidas.
# Também calcula a carga do semestre ideal mais pesado, usada como limite de carga.
def carregar_ppc(caminho: Path) -> PPC:
    bruto = json.loads(caminho.read_text(encoding="utf-8"))
    meta = _dic(bruto.get("_meta"))
    semestralizacao = _dic(meta.get("semestralizacao"))
    ppc_meta = bruto.get("ppc", {})
    resumo = bruto.get("resumo_carga_horaria", {})
    regras = bruto.get("regras", {})
    regra_optativas = _dic(regras.get("optativas"))
    regra_eletivas = _dic(regras.get("eletivas"))
    eixo = _dic(regras.get("eixo_universidade"))
    integralizacao = _dic(regras.get("integralizacao_semestres"))
    disciplinas = [d for d in map(_disciplina, bruto.get("disciplinas_obrigatorias", [])) if d is not None]
    unidade_carga = str(bruto.get("unidade_carga_componentes") or "horas_aula")
    totais = bruto.get("carga_horaria_total") or {}
    inicio_vigencia = ppc_meta.get("vigencia_ingresso_min")
    if not inicio_vigencia and not ppc_meta.get("aplica_a_todos_os_ingressos"):
        anos = re.findall(r"20\d{2}", str(ppc_meta.get("versao") or caminho.stem))
        if anos:
            inicio_vigencia = f"{int(anos[-1])}-1"
    cargas_opcionais = {}

    def registrar_opcional(item: dict, natureza: str) -> None:
        if any(mesmo_componente(d.nome, item["nome"]) for d in disciplinas):
            return
        disciplina = _disciplina({**item, "tipo": natureza, "natureza": natureza, "semestre_ideal": 0})
        if disciplina is not None:
            disciplinas.append(disciplina)

    def rol(campo: str, natureza: str) -> list[str]:
        nomes = []
        for item in bruto.get(campo, []):
            if not isinstance(item, dict):
                nomes.append(str(item))
                continue
            nomes.append(item["nome"])
            identificador = chave(item["nome"])
            if natureza == "OPT" or identificador not in cargas_opcionais:
                cargas_opcionais[identificador] = _int(item.get("ch_total"))
            registrar_opcional(item, natureza)
        return nomes

    optativas = rol("optativas", "OPT")
    eletivas = rol("eletivas", "ELT")
    eixo_comum = bruto.get("eixo_comum_universidade") or {}
    carga_eixo_individual = _int(eixo.get("ch_cada"))
    if isinstance(eixo_comum, dict):
        for nome in eixo_comum.get("opcoes_parciais", []):
            if isinstance(nome, str) and carga_eixo_individual > 0:
                registrar_opcional({"nome": nome, "ch_total": carga_eixo_individual}, "UNIV")
    cargas_semestre: dict[int, int] = {}
    for d in disciplinas:
        if d.semestre_ideal > 0 and "extensao" not in chave(d.nome) and (d.natureza or "").upper() != "EXT":
            cargas_semestre[d.semestre_ideal] = cargas_semestre.get(d.semestre_ideal, 0) + d.ch_total
    return PPC(
        curso=bruto.get("curso", ""),
        versao=str(ppc_meta.get("versao", "")),
        unidade=str(bruto.get("unidade", "")),
        grau=str(bruto.get("grau", "")),
        habilitacao=str(bruto.get("habilitacao", "")),
        modalidade=str(bruto.get("modalidade", "")),
        unidade_carga=unidade_carga,
        semestralizacao_confiavel=semestralizacao.get("status") != "nao_informada_pela_fonte",
        componentes_sem_semestralizacao=[str(nome) for nome in semestralizacao.get("componentes_sem_sugestao", [])],
        vigencia=str(ppc_meta.get("vigencia", "")),
        vigencia_ingresso_min=inicio_vigencia,
        vigencia_ingresso_max=ppc_meta.get("vigencia_ingresso_max"),
        disciplinas=disciplinas,
        optativas=optativas,
        eletivas=eletivas,
        cargas_opcionais=cargas_opcionais,
        ch_total=_int(
            totais.get("horas_relogio" if unidade_carga == "horas_relogio" else "horas_aula")
            or totais.get("horas_aula") or resumo.get("total")
        ),
        ch_optativas=_int(
            regra_optativas.get("ch_exigida") or regra_optativas.get("ch_total_exigida")
            or resumo.get("optativas") or resumo.get("dis_optativas")
        ),
        ch_eletivas=_int(regra_eletivas.get("ch_exigida") or resumo.get("eletivas")),
        ch_eixo=_int(eixo.get("ch_exigida") or resumo.get("eixo_comum_universidade")),
        ch_atividades=_int(
            resumo.get("atividades_complementares") or resumo.get("aae_atividades_complementares")
            or (regras.get("atividades_complementares") or {}).get("ch")
        ),
        ch_estagio=_int(
            resumo.get("estagio_supervisionado") or resumo.get("aae_estagio_obrigatorio")
            or (regras.get("estagio") or {}).get("ch")
        ),
        ch_tcc=_int(resumo.get("tcc") or resumo.get("aae_tcc") or (regras.get("tcc") or {}).get("ch")),
        ch_extensao=_int(
            resumo.get("extensao") or resumo.get("extensao_obrigatoria")
            or (regras.get("extensao") or {}).get("ch_exigida")
        ),
        integralizacao_min=_int(integralizacao.get("minimo")),
        integralizacao_max=_int(integralizacao.get("maximo")),
        equivalencias=list(bruto.get("equivalencias") or []),
        transicao=dict(ppc_meta.get("transicao") or {}),
        ch_max_semestre=max(cargas_semestre.values(), default=0),
        arquivo=str(caminho.name),
        arquivo_origem=str(meta.get("arquivo_origem") or ""),
        catalogo_ativo=bool(meta.get("catalogo_ativo", True)),
    )


# Identifica as matrizes do mesmo curso, grau e modalidade.
def grupo_ppc(ppc: PPC) -> tuple[str, str, str]:
    return f"{nucleo_curso(ppc.curso)}|{chave(ppc.habilitacao)}", grau_ppc(ppc), modalidade_ppc(ppc)


def inicio_vigencia(ppc: PPC) -> tuple[int, int]:
    return parse_periodo(ppc.vigencia_ingresso_min) or (0, 0)


# Quando o PPC não informa o fim da vigência, ela termina antes do início da matriz seguinte.
def _completar_vigencias(ppcs: list[PPC]) -> list[PPC]:
    grupos: dict[tuple[str, str, str], list[PPC]] = {}
    for ppc in ppcs:
        grupos.setdefault(grupo_ppc(ppc), []).append(ppc)
    for lista in grupos.values():
        lista.sort(key=inicio_vigencia)
        for atual, proxima in zip(lista, lista[1:]):
            inicio = parse_periodo(proxima.vigencia_ingresso_min)
            if not atual.vigencia_ingresso_max and inicio:
                atual.vigencia_ingresso_max = f"{inicio[0] - 1}-2" if inicio[1] == 1 else f"{inicio[0]}-1"
    return ppcs


# Carrega todos os PPCs ativos de dados/ppcs e guarda em memória, relendo se os arquivos mudarem.
def catalogo() -> list[PPC]:
    global _CACHE, _CACHE_ASSINATURA, _CACHE_CONFERIDO
    if _CACHE is not None and time.monotonic() - _CACHE_CONFERIDO < 5:
        return _CACHE
    arquivos = [p for p in sorted((DADOS / "ppcs").glob("*.json")) if not p.name.startswith("_")]
    marca = (len(arquivos), max((p.stat().st_mtime for p in arquivos), default=0.0))
    if _CACHE is None or marca != _CACHE_ASSINATURA:
        carregados = []
        for caminho in arquivos:
            try:
                ppc = carregar_ppc(caminho)
            except Exception:
                continue
            if ppc.catalogo_ativo and ppc.disciplinas:
                carregados.append(ppc)
        _CACHE = _completar_vigencias(carregados)
        _CACHE_ASSINATURA = marca
    _CACHE_CONFERIDO = time.monotonic()
    return _CACHE


# Força a leitura dos PPCs de novo.
def recarregar_catalogo() -> list[PPC]:
    global _CACHE
    _CACHE = None
    return catalogo()


def _unidade_ead(unidade: str) -> bool:
    return unidade in {"ead", "faead"} or "educacao a distancia" in unidade


# A faculdade do histórico corresponde à unidade do PPC?
def casa_unidade(faculdade: str, ppc: PPC) -> bool:
    a, b = chave(faculdade), chave(ppc.unidade)
    return not faculdade or not b or a == b or _unidade_ead(a) == _unidade_ead(b)


# Pontua o quanto o curso do histórico corresponde ao curso do PPC (-1 quando não corresponde).
def pontua_curso(curso: str, ppc: PPC, faculdade: str) -> int:
    consultado, matriz = nucleo_curso(curso), nucleo_curso(ppc.curso)
    if not consultado or not matriz:
        return -1
    grau_consultado, grau_matriz = grau_curso(curso), grau_ppc(ppc)
    modalidade_consultada, modalidade_matriz = modalidade_curso(curso, faculdade), modalidade_ppc(ppc)
    if grau_consultado and grau_matriz and grau_consultado != grau_matriz:
        return -1
    if modalidade_consultada == "ead" and modalidade_matriz != "ead":
        return -1
    if modalidade_matriz == "ead" and modalidade_consultada != "ead" and faculdade and chave(faculdade) not in {"ead", "faead"}:
        return -1
    if consultado == matriz:
        base = 100
    elif consultado in matriz or matriz in consultado:
        base = 70 - abs(len(matriz) - len(consultado))
    else:
        return -1
    if grau_consultado and grau_consultado == grau_matriz:
        base += 8
    habilitacao = chave(ppc.habilitacao)
    if habilitacao and habilitacao in chave(curso):
        base += 12
    return base + (5 if casa_unidade(faculdade, ppc) else -20)


def _no_faixa(ano: int, semestre: int, ppc: PPC) -> bool:
    inicio, fim = parse_periodo(ppc.vigencia_ingresso_min), parse_periodo(ppc.vigencia_ingresso_max)
    return not (inicio and (ano, semestre) < inicio) and not (fim and (ano, semestre) > fim)


# Regra de transição do PPC: quem ingressou até certa data é dispensado de alguns componentes
# e a carga deles vira eletiva (por exemplo, SI 2023 para ingresso até 2022-2).
def aplicar_transicao(ppc: PPC, ano_ingresso: int, semestre_ingresso: int) -> tuple[PPC, str | None]:
    regra = ppc.transicao or {}
    limite = parse_periodo(regra.get("ingresso_max"))
    if not limite or (ano_ingresso, semestre_ingresso) > limite:
        return ppc, None
    dispensados = {chave(nome) for nome in regra.get("dispensados") or []}
    ajustado = ppc.model_copy(deep=True)
    removidas = [d for d in ajustado.disciplinas if chave(d.nome) in dispensados]
    ajustado.disciplinas = [d for d in ajustado.disciplinas if chave(d.nome) not in dispensados]
    if any(categoria(ppc, d.nome) == "extensao" for d in removidas):
        ajustado.ch_extensao = 0
    carga_livre = _int(regra.get("carga_livre"))
    ajustado.ch_eletivas += carga_livre
    ajustado.optativa_excedente_eletiva = bool(regra.get("optativa_excedente_conta"))
    inicio = f"{limite[0] + 1}-1" if limite[1] == 2 else f"{limite[0]}-2"
    aviso = (
        f"Como você ingressou antes de {inicio}, está dispensado de {' e '.join(d.nome for d in removidas)} ({regra.get('fonte', 'PPC')}). "
        f"A carga total continua a mesma: as {carga_livre} h/a correspondentes aparecem como eletivas e podem ser "
        "cumpridas com eletivas, eixo comum ou optativas além do mínimo. Confirme com a coordenação."
    )
    return ajustado, aviso


# Escolhe o PPC do aluno pelo curso, pela faculdade e pelo período de ingresso.
def selecionar_ppc(curso: str, ano_ingresso: int, semestre_ingresso: int, faculdade: str) -> PPC:
    candidatos = [(pontos, ppc) for ppc in catalogo() if (pontos := pontua_curso(curso, ppc, faculdade)) >= 50]
    if not candidatos:
        rotulos = list(dict.fromkeys(f"{ppc.curso} (PPC {ppc.versao})" for ppc in catalogo()))
        raise ValueError(
            f"Ainda não há PPC estruturado para este curso e ano de ingresso ({curso}, {ano_ingresso}/{semestre_ingresso}). "
            f"PPCs carregados: {'; '.join(rotulos[:12]) or 'nenhum PPC estruturado ainda'}."
        )
    na_faixa = [par for par in candidatos if _no_faixa(ano_ingresso, semestre_ingresso, par[1])]
    if not na_faixa:
        raise ValueError("Não foi encontrado um PPC válido para o seu período de ingresso. Confirme a matriz com a coordenação.")
    na_faixa.sort(key=lambda par: (par[0], inicio_vigencia(par[1])), reverse=True)
    melhor = (na_faixa[0][0], inicio_vigencia(na_faixa[0][1]))
    empatados = [ppc for pontos, ppc in na_faixa if (pontos, inicio_vigencia(ppc)) == melhor]
    if len({(grau_ppc(ppc), chave(ppc.habilitacao)) for ppc in empatados}) > 1:
        opcoes = "; ".join(sorted({" / ".join(parte for parte in (ppc.grau, ppc.habilitacao) if parte) for ppc in empatados}))
        raise ValueError(
            f"Há mais de uma matriz curricular aplicável a {curso}: {opcoes}. "
            "Informe no histórico o grau e, quando houver, a habilitação."
        )
    return na_faixa[0][1]


_INDICES: dict[int, tuple[list[DisciplinaPPC], int, dict[str, int], dict[str, list[tuple[str | None, int]]]]] = {}


def _indice(disciplinas: list[DisciplinaPPC]) -> tuple[dict[str, int], dict[str, list[tuple[str | None, int]]]]:
    guardado = _INDICES.get(id(disciplinas))
    if guardado is not None and guardado[0] is disciplinas and guardado[1] == len(disciplinas):
        return guardado[2], guardado[3]
    exatos, bases = _posicoes(tuple(d.nome for d in disciplinas))
    if len(_INDICES) >= 512:
        _INDICES.clear()
    _INDICES[id(disciplinas)] = (disciplinas, len(disciplinas), exatos, bases)
    return exatos, bases


@lru_cache(maxsize=256)
def _posicoes(nomes: tuple[str, ...]) -> tuple[dict[str, int], dict[str, list[tuple[str | None, int]]]]:
    exatos: dict[str, int] = {}
    bases: dict[str, list[tuple[str | None, int]]] = {}
    for posicao, nome in enumerate(nomes):
        exatos.setdefault(chave(nome), posicao)
        base, ordem = _base_e_ordem(nome)
        if base:
            bases.setdefault(base, []).append((ordem, posicao))
    return exatos, bases


# Acha a disciplina no PPC pelo nome, aceitando variação de numeração quando não há ambiguidade.
def disciplina_por_nome(ppc: PPC, nome: str) -> DisciplinaPPC | None:
    exatos, bases = _indice(ppc.disciplinas)
    posicao = exatos.get(chave(nome))
    if posicao is not None:
        return ppc.disciplinas[posicao]
    base, ordem = _base_e_ordem(nome)
    compativeis = [
        p for o, p in bases.get(base, [])
        if o == ordem or (o in PRIMEIRAS_ORDENS and ordem in PRIMEIRAS_ORDENS)
    ]
    return ppc.disciplinas[compativeis[0]] if len(compativeis) == 1 else None


def _mesmas_regras(componentes: list[DisciplinaPPC]) -> bool:
    regras = {
        (c.ch_total, tuple(sorted(chave(p) for p in c.pre_requisitos)),
         tuple(sorted(chave(p) for p in c.pre_requisitos_divergentes)))
        for c in componentes
    }
    return len(regras) == 1 and componentes[0].ch_total > 0


_origem_componentes: list[PPC] | None = None
_componentes_catalogo: dict[str, list[DisciplinaPPC]] = {}


# Confirma o componente no PPC do aluno ou no rol de optativas e eletivas. Se não achar,
# aceita como eletiva quando todos os PPCs do catálogo que têm a disciplina concordam em carga e pré-requisitos.
def componente_confirmado(ppc: PPC, nome: str) -> DisciplinaPPC | None:
    disciplina = disciplina_por_nome(ppc, nome)
    if disciplina is not None:
        return disciplina
    if any(nomes_compativeis(d.nome, nome) for d in ppc.disciplinas):
        return None
    for rol, natureza in ((ppc.optativas, "OPT"), (ppc.eletivas, "ELT")):
        correspondencias = [n for n in rol if mesmo_componente(n, nome)]
        if correspondencias:
            return DisciplinaPPC(
                nome=correspondencias[0], natureza=natureza, tipo=natureza,
                ch_total=carga_por_nome(ppc, correspondencias[0]),
            )
    global _origem_componentes, _componentes_catalogo
    ppcs = catalogo()
    if ppcs is not _origem_componentes:
        indice: dict[str, list[DisciplinaPPC]] = {}
        for outro in ppcs:
            for item in outro.disciplinas:
                if not (item.slot_optativa or item.slot_eletiva or item.slot_eixo_universidade):
                    indice.setdefault(chave(item.nome), []).append(item)
        _componentes_catalogo = indice
        _origem_componentes = ppcs
    externas = _componentes_catalogo.get(chave(nome), [])
    if not _mesmas_regras(externas):
        return None
    return externas[0].model_copy(update={"natureza": "ELT", "tipo": "ELT"})


# Acha a disciplina pelo código SIGECAD.
def componente_por_codigo(ppc: PPC, codigo: str | None) -> DisciplinaPPC | None:
    codigo = (codigo or "").lstrip("0")
    if not codigo:
        return None
    achados = [d for d in ppc.disciplinas if d.codigo and d.codigo.lstrip("0") == codigo]
    return achados[0] if len(achados) == 1 else None


# Carga da disciplina no PPC ou no rol de optativas e eletivas.
def carga_por_nome(ppc: PPC, nome: str) -> int:
    disciplina = disciplina_por_nome(ppc, nome)
    if disciplina and disciplina.ch_total > 0:
        return disciplina.ch_total
    return ppc.cargas_opcionais.get(chave(nome), 0)


# Confirma o componente na matriz do curso que oferece a turma
# (turma de outro curso ou de outra matriz).
def componente_no_curso(ppc: PPC, nome: str, curso_oferta: str = "", versao_oferta: str = "") -> DisciplinaPPC | None:
    if not outro_curso(curso_oferta, ppc.curso) and not versao_oferta:
        return componente_confirmado(ppc, nome)
    matrizes = [m for m in catalogo() if nucleo_curso(m.curso) == nucleo_curso(curso_oferta or ppc.curso)]
    versao = chave(versao_oferta)
    extremo = {"novo": max, "nova": max, "antigo": min, "antiga": min}.get(versao)
    if extremo and matrizes:
        inicio = extremo(inicio_vigencia(m) for m in matrizes)
        matrizes = [m for m in matrizes if inicio_vigencia(m) == inicio]
    elif versao and not extremo:
        anos = re.findall(r"20\d{2}", versao)
        if not anos:
            return None
        matrizes = [m for m in matrizes if re.findall(r"20\d{2}", m.versao)[:1] == anos[:1]]
    encontrados = []
    for matriz in matrizes:
        if not (disciplina_por_nome(matriz, nome) or no_rol_optativa(matriz, nome) or no_rol_eletiva(matriz, nome)):
            continue
        componente = componente_confirmado(matriz, nome)
        if componente is not None:
            encontrados.append(componente)
    if not _mesmas_regras(encontrados):
        return None
    codigos = {c.codigo.lstrip("0") for c in encontrados if c.codigo}
    if len(codigos) == 1:
        return next(c for c in encontrados if c.codigo)
    return encontrados[0]


# Está no rol de optativas do PPC?
def no_rol_optativa(ppc: PPC, nome: str) -> bool:
    return any(mesmo_componente(nome, optativa) for optativa in ppc.optativas)


# Está no rol de eletivas do PPC?
def no_rol_eletiva(ppc: PPC, nome: str) -> bool:
    return any(mesmo_componente(nome, eletiva) for eletiva in ppc.eletivas)


# Categoria do componente: obrigatória, optativa, eletiva, eixo, estágio, TCC, extensão ou atividade complementar.
# Se o histórico lançou como eletiva (ELT), conta como eletiva. Senão, quem decide é o PPC do aluno.
def categoria(ppc: PPC, nome: str, tipo_historico: str = "") -> str:
    tipo = tipo_historico.upper()
    if tipo == "ELT":
        return "eletiva"
    disciplina = disciplina_por_nome(ppc, nome)
    if disciplina:
        natureza = (disciplina.natureza or "").upper()
        if disciplina.slot_optativa or natureza == "OPT":
            return "optativa"
        if disciplina.slot_eletiva or natureza == "ELT":
            return "eletiva"
        if disciplina.slot_eixo_universidade or natureza == "UNIV":
            return "eixo"
        identificador = chave(disciplina.nome)
        if natureza == "EST" or "estagio" in identificador or "pratica juridica" in identificador:
            return "estagio"
        if natureza == "TCC" or any(t in identificador for t in ("trabalho de conclusao", "trabalho de graduacao", "monografia")):
            return "tcc"
        if natureza == "EXT" or "extensao" in identificador:
            return "extensao"
        if natureza == "AAE" or ("atividade" in identificador and ("complement" in identificador or "aprofundamento" in identificador)):
            return "aae"
        return "obrigatoria"
    if no_rol_optativa(ppc, nome):
        return "optativa"
    if no_rol_eletiva(ppc, nome):
        return "eletiva"
    return {"EST": "estagio", "TCC": "tcc", "EXT": "extensao", "AAE": "aae", "LEG": "aae"}.get(tipo, "eletiva")
