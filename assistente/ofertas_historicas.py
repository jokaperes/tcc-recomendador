# Usa as LODs de semestres anteriores para estimar se uma disciplina costuma ser oferecida
# no 1º ou no 2º semestre.

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

from assistente.nomes import chave
from assistente.ppc import DADOS, nucleo_curso


def _ler(arquivo: Path) -> dict:
    return json.loads(arquivo.read_text(encoding="utf-8")) if arquivo.exists() else {}


@lru_cache(maxsize=1)
def _dados() -> dict:
    return _ler(DADOS / "ofertas_historicas.json")


@lru_cache(maxsize=1)
def _indice_ppcs() -> dict:
    return {item["chave"]: item for item in _ler(DADOS / "disciplinas_compartilhadas.json").get("ranking_todos_componentes", [])}


def _registro(nome: str) -> dict:
    return _dados().get("disciplinas", {}).get(chave(nome), {})


def _semestres(periodos) -> set[int]:
    semestres = set()
    for periodo in periodos:
        try:
            semestres.add(int(periodo.rsplit("-", 1)[1]))
        except (IndexError, ValueError):
            continue
    return semestres


# Disciplina comum a muitos cursos (8 ou mais) e oferecida nos dois semestres: considera sempre disponível.
def alta_disponibilidade(nome: str) -> bool:
    periodos = list(_registro(nome).get("periodos") or [])
    compartilhada = _indice_ppcs().get(chave(nome), {})
    return (
        not compartilhada.get("componente_generico", False)
        and compartilhada.get("cursos_distintos", 0) >= 8
        and compartilhada.get("ppcs_distintos", 0) >= 8
        and len(periodos) >= 4
        and _semestres(periodos) == {1, 2}
    )


# Olha os últimos 6 períodos. True se a disciplina saiu em pelo menos 2/3 das vezes nesse semestre,
# False se quase nunca sai nele mas sai no outro, None se não dá para dizer.
def oferta_recorrente_no_semestre(nome: str, semestre: int) -> bool | None:
    if alta_disponibilidade(nome):
        return True
    periodos = set(_registro(nome).get("periodos") or [])
    recentes = list(_dados().get("meta", {}).get("periodos_observados") or [])[-6:]
    proporcoes = {}
    for parte in (1, 2):
        comparaveis = [periodo for periodo in recentes if _semestres([periodo]) == {parte}]
        proporcoes[parte] = (
            sum(periodo in periodos for periodo in comparaveis) / len(comparaveis)
            if len(comparaveis) >= 2 else None
        )
    proporcao = proporcoes.get(semestre)
    if proporcao is None:
        return None
    if proporcao >= 2 / 3:
        return True
    outra = proporcoes.get(3 - semestre)
    if proporcao <= 1 / 3 and outra is not None and outra >= 2 / 3:
        return False
    return None


# Cursos que têm a disciplina no PPC.
def cursos_com_componente(nome: str) -> list[str]:
    registro = _indice_ppcs().get(chave(nome), {})
    if registro.get("componente_generico"):
        return []
    return sorted({item["curso"] for item in registro.get("ocorrencias", []) if item.get("curso")})


# Em quais semestres (1 ou 2) a disciplina já foi oferecida para o curso.
def semestres_no_curso(nome: str, curso: str) -> set[int]:
    palavras = [p for p in chave(nucleo_curso(curso)).split() if len(p) > 2]
    if not palavras:
        return set()
    return _semestres(
        periodo for periodo, fontes in (_registro(nome).get("fontes") or {}).items()
        if any(all(p in chave(f) for p in palavras) for f in fontes)
    )
