# Calcula quanto o aluno já cumpriu e quanto falta em cada categoria do PPC.

from __future__ import annotations

from assistente.historico import APROVACAO, aprovada, em_andamento, aprovados_por_componente, carga_contabilizada
from assistente.modelos import Historico, PPC, ResumoCategoria, Situacao
from assistente.nomes import chave
from assistente.ppc import CATEGORIAS_OBRIGATORIAS, categoria

# Nome de cada categoria mostrado na página.
ROTULOS = {
    "obrigatoria": "Obrigatórias", "optativa": "Optativas", "eletiva": "Eletivas", "eixo": "Eixo comum",
    "aae": "Atividades complementares", "estagio": "Estágio", "tcc": "TCC", "extensao": "Extensão",
}


# Soma a carga aprovada e a em andamento por categoria.
# O que passa do exigido no eixo comum ou nas optativas vira eletiva, quando o PPC permite.
def cargas_por_categoria(historico: Historico, ppc: PPC):
    cumpridas = {}
    andamento = {}
    aprovados = aprovados_por_componente(historico)
    for item in aprovados.values():
        tipo = categoria(ppc, item.nome, item.tipo)
        if tipo != "extensao":
            cumpridas[tipo] = cumpridas.get(tipo, 0) + carga_contabilizada(item)
    extensao = carga_extensao(historico, ppc)
    if extensao:
        cumpridas["extensao"] = extensao
    for tipo, limite, transborda in (
        ("eixo", ppc.ch_eixo, ppc.ch_eletivas and ppc.ch_eixo),
        ("optativa", ppc.ch_optativas, ppc.optativa_excedente_eletiva and ppc.ch_optativas),
    ):
        excedente = cumpridas.get(tipo, 0) - limite
        if transborda and excedente > 0:
            cumpridas[tipo] = limite
            cumpridas["eletiva"] = cumpridas.get("eletiva", 0) + excedente
    if historico.ch_eletivas_projetos:
        cumpridas["eletiva"] = cumpridas.get("eletiva", 0) + historico.ch_eletivas_projetos
    vistos = set(aprovados)
    for item in historico.itens:
        nome = chave(item.nome)
        if nome in vistos or item.situacao != Situacao.MA:
            continue
        vistos.add(nome)
        tipo = categoria(ppc, item.nome, item.tipo)
        andamento[tipo] = andamento.get(tipo, 0) + item.ch
    return cumpridas, andamento


# Soma todos os lançamentos de extensão aprovados.
def carga_extensao(historico: Historico, ppc: PPC) -> int:
    lancamentos = {}
    for item in historico.itens:
        if item.situacao in APROVACAO and categoria(ppc, item.nome, item.tipo) == "extensao":
            lancamentos[(chave(item.nome), item.periodo, item.ch)] = carga_contabilizada(item)
    return sum(lancamentos.values())


# Monta a tabela de categorias: exigida, cumprida, em andamento e falta.
def resumo(historico: Historico, ppc: PPC) -> list[ResumoCategoria]:
    exigidas = {
        "obrigatoria": None, "optativa": ppc.ch_optativas, "eletiva": ppc.ch_eletivas, "eixo": ppc.ch_eixo,
        "aae": ppc.ch_atividades or None, "estagio": ppc.ch_estagio or None, "tcc": ppc.ch_tcc or None,
    }
    if ppc.ch_extensao and any(categoria(ppc, d.nome) == "extensao" for d in ppc.disciplinas):
        exigidas["extensao"] = ppc.ch_extensao
    cumpridas, em_curso = cargas_por_categoria(historico, ppc)
    saida: list[ResumoCategoria] = []
    for tipo, exigida in exigidas.items():
        if exigida is None:
            exigida = sum(d.ch_total for d in ppc.disciplinas if categoria(ppc, d.nome) == tipo)
        if not exigida:
            continue
        cumprida, andamento = cumpridas.get(tipo, 0), em_curso.get(tipo, 0)
        falta = max(0, exigida - cumprida - andamento)
        pendentes = []
        if tipo == "tcc" and falta:
            pendentes = [
                d.nome.replace("Trabalho de Conclusão de Curso", "TCC") for d in ppc.disciplinas
                if categoria(ppc, d.nome) == "tcc" and not aprovada(historico, d.nome) and not em_andamento(historico, d.nome)
            ]
        saida.append(ResumoCategoria(categoria=ROTULOS[tipo], exigida=exigida, cumprida=cumprida,
                                     andamento=andamento, falta=falta, pendentes=pendentes))
    return saida


# Obrigatórias do PPC que o aluno ainda não concluiu.
def obrigatorias_pendentes(historico: Historico, ppc: PPC) -> list:
    pendentes = []
    for d in ppc.disciplinas:
        tipo = categoria(ppc, d.nome)
        if tipo not in CATEGORIAS_OBRIGATORIAS or d.slot_optativa or d.slot_eletiva or d.slot_eixo_universidade:
            continue
        if tipo == "extensao":
            if carga_extensao(historico, ppc) < (ppc.ch_extensao or d.ch_total):
                pendentes.append(d)
        elif not aprovada(historico, d.nome, aceitar_eletiva=False):
            pendentes.append(d)
    return pendentes


def _falta(historico: Historico, ppc: PPC, tipo: str) -> int:
    return next((linha.falta for linha in resumo(historico, ppc) if linha.categoria == ROTULOS.get(tipo, tipo)), 0)


# Carga que falta numa categoria (na optativa, conta também a eletiva
# quando o PPC deixa o excedente virar eletiva).
def falta_categoria(historico: Historico, ppc: PPC, tipo: str) -> int:
    if tipo == "optativa" and ppc.optativa_excedente_eletiva:
        return _falta(historico, ppc, "optativa") + _falta(historico, ppc, "eletiva")
    return _falta(historico, ppc, tipo)


# Carga que falta somando optativas, eletivas e eixo comum.
def falta_flexivel(historico: Historico, ppc: PPC) -> int:
    return sum(_falta(historico, ppc, tipo) for tipo in ("optativa", "eletiva", "eixo"))
