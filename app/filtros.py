# Funções usadas nas páginas HTML para formatar o resultado (horários, avisos, grade da semana).

from __future__ import annotations

import re

from assistente import ofertas_publicadas
from assistente.lod import minutos
from assistente.modelos import ATIVIDADES_PPC
from assistente.ofertas_historicas import cursos_com_componente
from assistente.ppc import nucleo_curso, outro_curso

DIAS = ["segunda", "terça", "quarta", "quinta", "sexta", "sábado", "domingo"]

# Texto curto de cada motivo de bloqueio mostrado ao aluno.
MOTIVOS = {
    "ja_aprovada": "já aprovada",
    "em_andamento": "em andamento",
    "prereq_faltando": "pré-requisito",
    "sem_oferta": "sem oferta",
    "choque": "choque de horário",
    "carga": "carga horária",
    "duplicada": "disciplina repetida",
    "slot_preenchido": "categoria concluída",
    "nao_confirmada": "confirmar componente",
    "turno": "fora dos turnos disponíveis",
    "horario_nao_confirmado": "confirmar horário",
}


# Junta os horários de uma turma em texto, por exemplo "segunda 07:30-09:10 · quarta 07:30-09:10".
def horarios(itens) -> str:
    return " · ".join(f"{DIAS[h.dia]} {h.inicio}-{h.fim}" for h in itens)


# Diz se o item não depende de turma na LOD, como estágio, TCC e atividades do PPC.
def sem_turma(item) -> bool:
    return item.turma == "PPC" or (item.origem in ATIVIDADES_PPC and not item.horarios)


# Avisa quando a oferta não informa o horário da turma, ou só parte dele.
def estado_horario(item) -> str:
    if sem_turma(item):
        return ""
    if not item.horarios:
        return "Horário não informado na oferta"
    if "parte dos horários" in (item.justificativa or ""):
        return "Horário incompleto na oferta"
    return ""


# Tira da justificativa o semestre ideal da disciplina no PPC.
def semestre_ideal(item) -> str:
    achado = re.search(r"semestre ideal (\d+)º", item.justificativa or "")
    return f"{achado.group(1)}º semestre do PPC" if achado else ""


# Troca o motivo técnico de um item "a confirmar" por um texto curto para o aluno.
def rotulo_confirmacao(texto: str) -> str:
    if "sem identificação confiável" in texto:
        return "Disciplina não encontrada no seu PPC"
    if "Carga horária não confirmada" in texto:
        return "Carga horária a confirmar"
    if "turma de outro curso não comprova" in texto:
        return "Turma de outro curso com o mesmo nome: confirme se vale para você"
    return texto


# Esconde o aviso geral de itens não confirmados quando eles já aparecem listados na página.
def avisos_visiveis(resultado) -> list[str]:
    if not resultado.a_confirmar:
        return list(resultado.avisos)
    return [aviso for aviso in resultado.avisos if "não puderam ser confirmados no catálogo" not in aviso]


# Formata números com ponto de milhar, por exemplo 3.200.
def milhar(valor) -> str:
    return f"{int(valor):,}".replace(",", ".")


# Resume a carga cumprida em relação ao mínimo usado no indicador do ENADE.
def enade_resumo(enade) -> str:
    limiar = re.search(r"\((\d+(?:[.,]\d+)?)%\)", enade.detalhe or "")
    if enade.situacao not in {"percentual_atingido", "percentual_nao_atingido"} or not limiar:
        return enade.detalhe
    estado = "atingido" if enade.situacao == "percentual_atingido" else "não atingido"
    return f"{milhar(enade.ch_cumprida)} de {milhar(enade.ch_minima)} h/a · mínimo de {limiar.group(1)}% {estado}"


# Diz de quais ofertas guardadas no site saíram as turmas: a do curso do aluno e as de outros cursos.
def resumo_ofertas(resultado) -> dict:
    entradas = {ofertas_publicadas.rotulo(e)[:256]: e for e in ofertas_publicadas.catalogo()}
    guardadas = [entradas[fonte] for fonte in resultado.fontes_oferta or [] if fonte in entradas]
    propria = next((e for e in guardadas if not outro_curso(e["curso"], resultado.curso)), None)
    return {
        "propria": propria and {"periodo": propria["periodo"], "data": ofertas_publicadas.data_br(propria.get("coletada_em", ""))},
        "outros": [_nome_curto(e["curso"]) for e in guardadas if e is not propria],
    }


# Nome curto do curso, por exemplo "Eng. de Computação".
def curso_curto(curso: str) -> str:
    return _nome_curto(nome_curso(curso))


def _nome_curto(curso: str) -> str:
    nome = re.sub(r"^(Bacharelado|Bacharel|Licenciatura|Tecnologia|Tecnólogo|Graduação) em ", "", curso.strip(), flags=re.I)
    nome = re.sub(r"\s*(?:[-–,]\s*)?(?:com\s+)?Habilitação em .*$", "", nome, flags=re.I)
    nome = re.sub(r"\s*[-–]?\s*\b(Bacharelado|Licenciatura|Tecnológico)$", "", nome, flags=re.I)
    return nome.replace("Engenharia", "Eng.")


# Lista até quatro outros cursos que também têm a disciplina no PPC.
def outros_cursos(nome: str, curso: str, limite: int = 4) -> str:
    vistos, nomes = {nucleo_curso(curso)}, []
    for item in cursos_com_componente(nome):
        nucleo, curto = nucleo_curso(item), _nome_curto(item)
        if nucleo not in vistos and curto not in nomes:
            vistos.add(nucleo)
            nomes.append(curto)
    nomes.sort(key=str.casefold)
    if len(nomes) > limite:
        return ", ".join(nomes[:limite]) + " e outros"
    return ", ".join(nomes)


# Monta a grade da semana com as disciplinas sugeridas, em tabela e por dia.
def grade_semanal(resultado) -> dict:
    aulas = [(h.dia, minutos(h.inicio), minutos(h.fim), d) for d in resultado.recomendadas for h in d.horarios]
    dias = [dia.capitalize() for dia in DIAS[:max([5, *(aula[0] + 1 for aula in aulas)])]]
    limites = sorted({limite for aula in aulas for limite in aula[1:3]})
    linhas = [
        {
            "inicio": f"{inicio // 60:02d}:{inicio % 60:02d}",
            "fim": f"{fim // 60:02d}:{fim % 60:02d}",
            "celulas": [[d for dia, comeco, termino, d in aulas if dia == coluna and comeco < fim and termino > inicio]
                        for coluna in range(len(dias))],
        }
        for inicio, fim in zip(limites, limites[1:])
    ]
    por_dia = [(dia, sorted(((minutos(h.inicio), h.inicio, h.fim, d) for d in resultado.recomendadas for h in d.horarios if h.dia == coluna), key=lambda aula: aula[0]))
               for coluna, dia in enumerate(dias)]
    sem_horario = [d for d in resultado.recomendadas if not d.horarios and not sem_turma(d)]
    return {"dias": dias, "linhas": linhas, "por_dia": [(dia, aulas) for dia, aulas in por_dia if aulas], "sem_horario": sem_horario}


# Passa nome de curso em maiúsculas para a forma normal, por exemplo "Engenharia de Computação".
def nome_curso(nome: str) -> str:
    if nome != nome.upper():
        return nome
    palavras = nome.lower().split(" ")
    return " ".join(p if i and p in {"a", "o", "e", "de", "da", "do", "das", "dos", "em"} else p[:1].upper() + p[1:] for i, p in enumerate(palavras))


# Disponibiliza essas funções como filtros nas páginas.
def registrar(ambiente) -> None:
    ambiente.filters.update({
        "horarios": horarios,
        "milhar": milhar,
        "enade_resumo": enade_resumo,
        "estado_horario": estado_horario,
        "semestre_ideal": semestre_ideal,
        "rotulo_confirmacao": rotulo_confirmacao,
        "avisos_visiveis": avisos_visiveis,
        "motivo": lambda valor: MOTIVOS.get(valor, valor),
        "resumo_ofertas": resumo_ofertas,
        "curso_curto": curso_curto,
        "outros_cursos": outros_cursos,
        "nome_curso": nome_curso,
    })
    ambiente.tests.update({"sem_turma": sem_turma, "outro_curso": outro_curso})
