# Normaliza nomes de disciplinas para comparar históricos, LODs e PPCs
# (sem acento, sem sigla no fim e com apelidos conhecidos).

from __future__ import annotations

import re
import unicodedata
from functools import lru_cache

_SIGLA_FINAL = re.compile(r"^(.*\S)\s*\(([A-ZÇ]{2,6})(?:\s+([IVX]+|\d))?\)$")
_ROMANOS = {"i", "ii", "iii", "iv", "v", "vi", "vii", "viii", "ix", "x"}
PRIMEIRAS_ORDENS = {None, "i", "1"}


def _sem_sigla_final(texto: str) -> str:
    achado = _SIGLA_FINAL.match(texto)
    if not achado:
        return texto
    base, _, ordem = achado.groups()
    if ordem and not re.search(rf"\s{ordem}$", base, re.IGNORECASE):
        return texto
    return base


# Tira o prefixo "Optativa -" do nome.
def limpar_rotulo(texto: str) -> str:
    return re.sub(r"(?i)^optativa\s*[-–—:]\s*", "", texto.strip())


# Deixa o nome em minúsculas, sem acentos, pontuação e sigla no fim.
# Por exemplo, "Cálculo I (CDI)" vira "calculo i".
@lru_cache(maxsize=8192)
def normalizar(texto: str) -> str:
    texto = _sem_sigla_final(limpar_rotulo(texto).strip()).lower()
    texto = re.sub(r"^(trabalho de conclus[aã]o de curso\s+(i|ii|iii|1|2|3))\s*\(tcc\s*\2\)$", r"\1", texto)
    texto = re.sub(r"^(trabalho de conclus[aã]o de curso)\s*\(tcc\)$", r"\1", texto)
    texto = re.sub(r"^(atividades complementares)\s*\(ac\)$", r"\1", texto)
    texto = "".join(letra for letra in unicodedata.normalize("NFD", texto) if unicodedata.category(letra) != "Mn")
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9 ]+", " ", texto)).strip()


# Nomes diferentes que representam a mesma disciplina.
ALIAS = {normalizar(de): normalizar(para) for de, para in (
    ("Tópicos em Avanços em Computação I", "Tópicos Avançados em Computação I"),
    ("Tópicos em Avanços em Computação II", "Tópicos Avançados em Computação II"),
    ("Tópicos em Avanços em Computação III", "Tópicos Avançados em Computação III"),
    ("Metodologia de Programação", "Metodologia e Programação"),
    ("Projeto de Bancos de Dados", "Projeto de Banco de Dados"),
    ("Atividade Complementar", "Atividades Complementares"),
    ("Extensão Universitária", "Atividades de Extensão"),
    ("Sistemas Operacionais", "Sistemas Operacionais I"),
    ("Cálculo I", "Cálculo Diferencial e Integral I"),
    ("Cálculo 1", "Cálculo Diferencial e Integral I"),
    ("Cálculo II", "Cálculo Diferencial e Integral II"),
    ("Cálculo 2", "Cálculo Diferencial e Integral II"),
    ("Cálculo III", "Cálculo Diferencial e Integral III"),
    ("Cálculo 3", "Cálculo Diferencial e Integral III"),
    ("Física 1", "Física I"),
    ("Física 2", "Física II"),
    ("Física 3", "Física III"),
    ("Libras", "LIBRAS - Língua Brasileira de Sinais"),
    ("Língua Brasileira de Sinais – Libras", "LIBRAS - Língua Brasileira de Sinais"),
    ("Tecnologias da Informação e Comunicação", "Eixo temático de formação comum à Universidade I"),
    ("Territórios e Fronteiras", "Eixo temático de formação comum à Universidade II"),
)}


# Chave usada para comparar disciplinas: o nome normalizado, já trocando os apelidos.
def chave(texto: str) -> str:
    nome = normalizar(texto)
    return ALIAS.get(nome, nome)


# Diz se dois nomes são a mesma disciplina.
def mesmo_componente(a: str, b: str) -> bool:
    return chave(a) == chave(b)


def _base_e_ordem(nome: str) -> tuple[str, str | None]:
    identificador = chave(nome)
    partes = identificador.split()
    if partes and (partes[-1] in _ROMANOS or (partes[-1].isdigit() and 1 <= int(partes[-1]) <= 10)):
        return " ".join(partes[:-1]), partes[-1]
    return identificador, None


# Aceita também nomes que só diferem na numeração, por exemplo "Física" e "Física I".
def nomes_compativeis(a: str, b: str) -> bool:
    if mesmo_componente(a, b):
        return True
    base_a, ordem_a = _base_e_ordem(a)
    base_b, ordem_b = _base_e_ordem(b)
    return bool(base_a) and base_a == base_b and (
        ordem_a == ordem_b or (ordem_a in PRIMEIRAS_ORDENS and ordem_b in PRIMEIRAS_ORDENS)
    )
