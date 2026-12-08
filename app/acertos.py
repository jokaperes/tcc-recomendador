# Registro anônimo de acertos de cada versão, usado na avaliação técnica.
# Só grava no servidor (STATE_DIRECTORY) e só quando o aluno marca essa opção no termo.
# Cada linha tem só um código sorteado, a versão e as contagens, em posição aleatória.

from __future__ import annotations

import os
import secrets
import threading
from pathlib import Path

_trava = threading.Lock()
_sorteio = secrets.SystemRandom()


def _arquivo() -> Path | None:
    pasta = os.environ.get("STATE_DIRECTORY", "").split(":")[0]
    return Path(pasta) / "acertos.txt" if pasta else None


# Grava ou troca a linha deste código e versão, em posição aleatória do arquivo.
def registrar(codigo: str, variante: str, composicao: int, com_alternativas: int, total: int) -> None:
    arquivo = _arquivo()
    if arquivo is None:
        return
    prefixo = f"{codigo} {variante.upper()} "
    linha = f"{prefixo}composição {composicao}/{total} · com alternativas {com_alternativas}/{total}"
    with _trava:
        linhas = [l for l in arquivo.read_text(encoding="utf-8").splitlines() if l and not l.startswith(prefixo)] if arquivo.exists() else []
        linhas.insert(_sorteio.randrange(len(linhas) + 1), linha)
        temporario = arquivo.with_name("acertos.tmp")
        temporario.write_text("\n".join(linhas) + "\n", encoding="utf-8")
        temporario.replace(arquivo)
