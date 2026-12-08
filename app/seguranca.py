# Proteções do site: limite de envios por minuto, tamanho máximo do envio, cabeçalhos de segurança
# e exigência do termo aceito antes de receber arquivos.

from __future__ import annotations

import os
import threading
import time
from collections import defaultdict, deque

from fastapi import HTTPException, Request
from fastapi.responses import JSONResponse, RedirectResponse
from starlette.middleware.base import BaseHTTPMiddleware

from app import privacidade
from assistente.limites import MAX_CORPO

HOSTS_PUBLICOS = [h.strip() for h in os.getenv("TCC_ALLOWED_HOSTS", "").split(",") if h.strip()]
POST_POR_MINUTO = 120
ROTAS_COM_ARQUIVOS = {"/recomendar", "/consulta/preparar"}
ROTAS_LIMITADAS = {"/recomendar", "/consulta/preparar", "/privacidade/consentimento"}
CABECALHOS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Cache-Control": "no-store",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
    "Cross-Origin-Opener-Policy": "same-origin",
    "Content-Security-Policy": (
        "default-src 'self'; base-uri 'none'; connect-src 'self'; font-src 'self'; "
        "form-action 'self'; frame-ancestors 'none'; img-src 'self' data:; "
        "script-src 'self'; style-src 'self'"
    ),
}

_acessos: dict[str, deque[float]] = defaultdict(deque)
_trava_acessos = threading.Lock()


# Esquece os acessos com mais de um minuto.
def limpar_acessos() -> None:
    limite = time.monotonic() - 60
    with _trava_acessos:
        for ip, fila in list(_acessos.items()):
            while fila and fila[0] < limite:
                fila.popleft()
            if not fila:
                del _acessos[ip]


# Aceita até 120 envios por minuto de cada IP.
def _dentro_do_limite(request: Request) -> bool:
    limpar_acessos()
    ip = request.client.host if request.client else "0.0.0.0"
    with _trava_acessos:
        if ip not in _acessos and len(_acessos) >= 1024:
            return False
        fila = _acessos[ip]
        if len(fila) >= POST_POR_MINUTO:
            return False
        fila.append(time.monotonic())
        return True


# Recusa envios maiores que o limite antes de ler o corpo inteiro
# (4 KB no termo e cerca de 16 MB nas consultas).
class LimitarCorpo:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["method"] != "POST":
            return await self.app(scope, receive, send)
        limite = 4096 if scope["path"].startswith("/privacidade/") else MAX_CORPO
        try:
            tamanho = int(dict(scope["headers"]).get(b"content-length", b"0"))
            if tamanho < 0:
                raise ValueError
        except ValueError:
            return await JSONResponse({"erro": "Tamanho de envio inválido."}, status_code=400)(scope, receive, send)
        if tamanho > limite:
            return await JSONResponse({"erro": "O envio passa do tamanho máximo permitido."}, status_code=413)(scope, receive, send)
        recebido = 0

        async def receber():
            nonlocal recebido
            mensagem = await receive()
            if mensagem["type"] == "http.request":
                recebido += len(mensagem.get("body", b""))
                if recebido > limite:
                    raise HTTPException(status_code=413, detail="O envio passa do tamanho máximo permitido.")
            return mensagem

        await self.app(scope, receber, send)


# Redireciona para HTTPS, exige o termo aceito nas rotas com arquivos,
# aplica o limite de envios e acrescenta os cabeçalhos de segurança.
class CabecalhosSeguros(BaseHTTPMiddleware):
    def __init__(self, app, pagina_erro):
        super().__init__(app)
        self.pagina_erro = pagina_erro

    async def dispatch(self, request: Request, call_next):
        caminho = request.url.path
        post = request.method == "POST"
        if request.url.scheme == "http" and request.url.hostname in HOSTS_PUBLICOS:
            return RedirectResponse(str(request.url.replace(scheme="https")), status_code=308)
        if post and caminho in ROTAS_COM_ARQUIVOS and (not privacidade.origem_permitida(request) or not privacidade.obter(request)):
            if caminho == "/consulta/preparar":
                resposta = JSONResponse({"erro": "Leia e aceite o termo antes de enviar arquivos."}, status_code=403)
            else:
                resposta = self.pagina_erro(request, "Não há autorização ativa. Leia e aceite o termo antes de enviar arquivos.")
                resposta.status_code = 403
        elif post and caminho == "/privacidade/consentimento" and not privacidade.origem_permitida(request):
            resposta = JSONResponse({"erro": "Pedido recusado porque não veio desta página. Recarregue o site e tente de novo."}, status_code=403)
        elif post and caminho in ROTAS_LIMITADAS and not _dentro_do_limite(request):
            resposta = JSONResponse({"erro": "Muitas consultas em pouco tempo. Espere um minuto e tente de novo."}, status_code=429)
        else:
            resposta = await call_next(request)
        resposta.headers.update(CABECALHOS)
        if caminho.startswith("/static/") and resposta.status_code == 200:
            resposta.headers["Cache-Control"] = "public, max-age=31536000, immutable"
        if request.url.scheme == "https":
            resposta.headers["Strict-Transport-Security"] = "max-age=31536000"
        return resposta
