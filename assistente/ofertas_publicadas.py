# Ofertas guardadas no site (LODs publicadas a partir das fontes do curso),
# usadas quando o aluno não envia a LOD.

from __future__ import annotations

import hashlib
import json
from pathlib import Path

from assistente.ppc import grau_curso, nucleo_curso, parse_periodo

PASTA = Path(__file__).resolve().parent.parent / "dados" / "ofertas_publicadas"
CATALOGO = PASTA / "catalogo.json"
PREFIXO_ROTULO = "Oferta guardada no site"


# Lista as ofertas guardadas.
def catalogo() -> list[dict]:
    if not CATALOGO.is_file():
        return []
    return list(json.loads(CATALOGO.read_text(encoding="utf-8")).get("ofertas", []))


# Hash do catálogo, para a prévia da IA perceber se as ofertas mudaram.
def assinatura() -> str:
    return hashlib.sha256(CATALOGO.read_bytes()).hexdigest() if CATALOGO.is_file() else ""


def _mesmo_curso(entrada: dict, curso: str, codigo: str | None) -> bool:
    if entrada.get("codigo_curso") and codigo:
        return entrada["codigo_curso"] == codigo
    if nucleo_curso(entrada["curso"]) != nucleo_curso(curso):
        return False
    grau_a, grau_b = grau_curso(entrada["curso"]), grau_curso(curso)
    return not grau_a or not grau_b or grau_a == grau_b


# Oferta mais recente guardada para o curso do aluno.
def do_curso(curso: str, codigo: str | None = None) -> dict | None:
    candidatas = [e for e in catalogo() if not e.get("so_outros_cursos") and _mesmo_curso(e, curso, codigo)]
    return max(candidatas, key=lambda e: parse_periodo(e["periodo"]) or (0, 0), default=None)


# Ofertas de outros cursos no mesmo período.
def de_outros_cursos(curso: str, codigo: str | None, periodo: str) -> list[dict]:
    return [e for e in catalogo() if e["periodo"] == periodo and not _mesmo_curso(e, curso, codigo)]


# Arquivo da oferta, conferido pelo hash do catálogo.
def caminho(entrada: dict) -> Path:
    arquivo = (PASTA / entrada["arquivo"]).resolve()
    if arquivo.parent != PASTA.resolve() or not arquivo.is_file():
        raise ValueError("A oferta guardada no site está indisponível. Envie a lista de oferta do semestre.")
    if hashlib.sha256(arquivo.read_bytes()).hexdigest() != entrada.get("sha256"):
        raise ValueError("A oferta guardada no site não confere com o catálogo. Envie a lista de oferta do semestre.")
    return arquivo


# "2026-11-27" vira "27/11/2026".
def data_br(iso: str) -> str:
    partes = (iso or "").split("-")
    return "/".join(reversed(partes)) if len(partes) == 3 else ""


# Texto que identifica a oferta guardada no resultado.
def rotulo(entrada: dict) -> str:
    data = data_br(entrada.get("coletada_em", ""))
    return f"{PREFIXO_ROTULO}: {entrada['curso']} {entrada['periodo']}" + (f", atualizada em {data}" if data else "")


def _ofertas_recentes(incluir_parciais: bool = False) -> list[dict]:
    recentes: dict[str, dict] = {}
    for entrada in catalogo():
        if entrada.get("so_outros_cursos") and not incluir_parciais:
            continue
        chave = entrada.get("codigo_curso") or nucleo_curso(entrada["curso"])
        atual = recentes.get(chave)
        if atual is None or (parse_periodo(entrada["periodo"]) or (0, 0)) > (parse_periodo(atual["periodo"]) or (0, 0)):
            recentes[chave] = entrada
    return list(recentes.values())


def _lista_nomes(nomes: list[str], conjuncao: str = "e", ordenar: bool = True) -> str:
    nomes = sorted(set(nomes)) if ordenar else list(dict.fromkeys(nomes))
    return nomes[0] if len(nomes) == 1 else ", ".join(nomes[:-1]) + f" {conjuncao} " + nomes[-1]


# Textos do formulário sobre as ofertas que o site já tem.
def resumo_formulario() -> str:
    por_periodo: dict[str, list[str]] = {}
    for entrada in _ofertas_recentes():
        por_periodo.setdefault(entrada["periodo"], []).append(entrada.get("sigla") or entrada["curso"])
    return "; ".join(f"{_lista_nomes(siglas)} ({periodo})" for periodo, siglas in sorted(por_periodo.items(), reverse=True))


# Siglas dos cursos com oferta guardada, por exemplo "EC ou SI".
def cursos_formulario() -> str:
    siglas = [entrada.get("sigla") or entrada["curso"] for entrada in _ofertas_recentes()]
    return _lista_nomes(siglas, "ou") if siglas else ""


# Ofertas de outros cursos disponíveis, por período.
def outros_cursos_formulario() -> str:
    por_periodo: dict[str, list[dict]] = {}
    for entrada in _ofertas_recentes(incluir_parciais=True):
        por_periodo.setdefault(entrada["periodo"], []).append(entrada)
    partes = []
    for periodo, entradas in sorted(por_periodo.items(), reverse=True):
        entradas.sort(key=lambda e: (bool(e.get("so_outros_cursos")), e["curso"]))
        nomes = [e["curso"] if e.get("so_outros_cursos") else e.get("sigla") or e["curso"] for e in entradas]
        partes.append(f"{_lista_nomes(nomes, ordenar=False)} ({periodo})")
    return "; ".join(partes)
