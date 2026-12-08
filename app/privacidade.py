# Termo de uso e sessão do aceite. Tudo fica só na memória do servidor, por até 2 horas.
# Não há banco de dados, e o cookie guarda só um código aleatório.

from __future__ import annotations

import hashlib
import secrets
import threading
import time
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from pathlib import Path

from fastapi import Request
from pydantic import BaseModel, StrictBool

# Versão do termo. Quando muda, o aluno precisa aceitar de novo.
VERSAO_TERMO = "2026-11-13.1"
COOKIE_CONSENTIMENTO = "tcc_consentimento"
DURACAO_SESSAO = 2 * 60 * 60
RESPONSAVEL = "Joaquim Peres de Souza Neto"
CONTATO = "joaquim.neto057@academico.ufgd.edu.br"
_templates = Path(__file__).parent / "templates"

# Hash dos textos do termo e das páginas, mostrado no comprovante do aceite.
HASH_TERMO = hashlib.sha256(
    b"".join((_templates / nome).read_bytes() for nome in ("termo.html", "informacoes.html", "index.html"))
).hexdigest()


# O que o navegador envia ao aceitar o termo: versão, autorização obrigatória
# e a opção de registrar acertos.
class Aceite(BaseModel):
    versao: str
    tratamento_local: StrictBool
    registrar_acerto: StrictBool = False


# Comprovante de um aceite: código, validade, última autorização de envio à IA
# e código de acerto, se houver.
@dataclass(frozen=True)
class Registro:
    comprovante: str
    emitido_em: float
    expira_em: float
    transferencia_em: float | None = None
    variante_externa: str | None = None
    codigo_acerto: str | None = None
    versao: str = VERSAO_TERMO
    hash_termo: str = HASH_TERMO

    def publico(self) -> dict:
        return {
            "aceito": True,
            "registrar_acerto": self.codigo_acerto is not None,
            "ultima_transferencia": {"variante": self.variante_externa, "autorizada_em": datetime.fromtimestamp(self.transferencia_em, timezone.utc).isoformat()} if self.transferencia_em else None,
            "versao": self.versao,
            "hash_termo": self.hash_termo,
            "comprovante": self.comprovante,
            "emitido_em": datetime.fromtimestamp(self.emitido_em, timezone.utc).isoformat(),
            "expira_em": datetime.fromtimestamp(self.expira_em, timezone.utc).isoformat(),
        }


_registros: dict[str, Registro] = {}
_lock = threading.Lock()


def _chave(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _limpar(agora: float) -> None:
    for chave, registro in list(_registros.items()):
        if registro.expira_em <= agora:
            del _registros[chave]


# Apaga as sessões vencidas.
def limpar_expirados() -> None:
    with _lock:
        _limpar(time.time())


# Cria a sessão do aceite. O navegador recebe um código aleatório, e o servidor guarda só o hash dele.
def registrar(aceite: Aceite) -> tuple[str, Registro]:
    if aceite.versao != VERSAO_TERMO:
        raise ValueError("O termo foi atualizado. Recarregue a página e leia a versão atual.")
    if not aceite.tratamento_local:
        raise ValueError("Para consultar, autorize o uso dos dados.")
    agora = time.time()
    token = secrets.token_urlsafe(32)
    registro = Registro(secrets.token_hex(12), agora, agora + DURACAO_SESSAO, codigo_acerto=secrets.token_hex(4) if aceite.registrar_acerto else None)
    with _lock:
        _limpar(agora)
        if len(_registros) >= 1024:
            mais_antigo = min(_registros, key=lambda k: _registros[k].emitido_em)
            del _registros[mais_antigo]
        _registros[_chave(token)] = registro
    return token, registro


def _buscar(request: Request) -> tuple[str, Registro | None]:
    token = request.cookies.get(COOKIE_CONSENTIMENTO, "")
    if not token or len(token) > 128:
        return "", None
    _limpar(time.time())
    return _chave(token), _registros.get(_chave(token))


# Busca a sessão ativa pelo cookie.
def obter(request: Request) -> Registro | None:
    with _lock:
        return _buscar(request)[1]


# Anota a hora e a versão de cada envio autorizado à IA.
def registrar_transferencia(request: Request, variante: str) -> Registro | None:
    with _lock:
        chave, registro = _buscar(request)
        if registro:
            registro = _registros[chave] = replace(registro, transferencia_em=time.time(), variante_externa=variante)
        return registro


# Apaga a sessão quando o aluno recusa o termo ou encerra a autorização.
def revogar(request: Request) -> None:
    token = request.cookies.get(COOKIE_CONSENTIMENTO, "")
    if token:
        with _lock:
            _registros.pop(_chave(token), None)


# Aceita o pedido só se ele veio da própria página do site.
def origem_permitida(request: Request) -> bool:
    origem = request.headers.get("origin", "")
    esperada = f"{request.url.scheme}://{request.url.netloc}"
    return origem == esperada


# Dados do termo e da sessão usados nas páginas.
def contexto(request: Request) -> dict:
    registro = obter(request)
    return {
        "consentimento": registro.publico() if registro else {"aceito": False},
        "versao_termo": VERSAO_TERMO,
        "responsavel_privacidade": RESPONSAVEL,
        "contato_privacidade": CONTATO,
    }
