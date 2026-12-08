# Aplicação web (FastAPI): páginas, termo de uso e rotas que recebem o histórico e a LOD
# e devolvem a recomendação.

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import threading
import time
from contextlib import asynccontextmanager, contextmanager, suppress
from pathlib import Path
from types import SimpleNamespace

import httpx
from fastapi import Depends, FastAPI, File, Form, Request, UploadFile
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.middleware.trustedhost import TrustedHostMiddleware

from app import acertos, arquivos, filtros, privacidade, seguranca
from assistente import ofertas_publicadas
from assistente.fluxo_recomendacao import acerto_matricula, executar_recomendacao, preparar_recomendacao
from assistente.leitura_arquivos import lod_via_ia
from assistente.limites import LodIlegivel
from assistente.llm import AUTORIZACAO_EXTERNA, candidatos_elegiveis
from assistente.previa import emitir_previa, verificar_previa

RAIZ = Path(__file__).resolve().parent
VARIANTES = {"v1", "v2", "v3", "v4"}
TURNOS = {"manha", "tarde", "noite"}

# Mensagem para cada erro HTTP devolvido pelo OpenRouter.
ERROS_HTTP = {
    400: "O serviço externo recusou a configuração da consulta (HTTP 400). O responsável precisa conferir o modelo e os parâmetros antes de repetir.",
    401: "A OpenRouter não aceitou a chave de acesso do servidor (HTTP 401). Avise o responsável para conferir a credencial.",
    402: "A OpenRouter informou saldo ou crédito insuficiente (HTTP 402). O responsável precisa conferir a conta antes de repetir.",
    403: "A OpenRouter recusou o acesso (HTTP 403). O responsável precisa conferir as permissões da conta e da chave. Repetir sem corrigir a configuração pode manter a recusa.",
    404: "O modelo de IA configurado não está disponível no serviço externo (HTTP 404). Avise o responsável.",
    429: "O serviço externo atingiu um limite de uso (HTTP 429). Aguarde antes de preparar uma nova consulta.",
}
EXPIRADA = "A autorização expirou. Reabra o termo."

logging.getLogger("uvicorn.access").disabled = True


# Ao iniciar, prepara o leitor de arquivos. A cada 30 segundos, limpa sessões vencidas,
# contadores de acesso e arquivos esquecidos.
@asynccontextmanager
async def _ciclo_de_vida(app):
    async def limpar():
        while True:
            for limpeza in (privacidade.limpar_expirados, seguranca.limpar_acessos, arquivos.limpar_abandonados):
                with suppress(Exception):
                    limpeza()
            await asyncio.sleep(30)

    await asyncio.to_thread(arquivos.preparar_leitor)
    tarefa = asyncio.create_task(limpar())
    try:
        yield
    finally:
        tarefa.cancel()
        with suppress(asyncio.CancelledError):
            await tarefa


# Cria o site sem as páginas automáticas de documentação da API.
app = FastAPI(title="Assistente de Matrícula · TCC", docs_url=None, redoc_url=None, openapi_url=None, lifespan=_ciclo_de_vida)
app.mount("/static", StaticFiles(directory=str(RAIZ / "static")), name="static")
templates = Jinja2Templates(directory=str(RAIZ / "templates"))
filtros.registrar(templates.env)
templates.env.globals["versao_estatica"] = hashlib.sha256(b"".join(p.read_bytes() for p in sorted((RAIZ / "static").rglob("*")) if p.is_file())).hexdigest()[:10]


# Monta a página principal com o formulário e, se houver, o resultado e a grade da semana.
def _pagina(request: Request, erro=None, resultado=None, variante="v1"):
    contexto = {
        "request": request, "erro": erro, "resultado": resultado, "variante": variante,
        "ofertas_guardadas": ofertas_publicadas.resumo_formulario(), "cursos_guardados": ofertas_publicadas.cursos_formulario(), "outros_cursos_guardados": ofertas_publicadas.outros_cursos_formulario(), **privacidade.contexto(request),
    }
    if resultado is not None:
        contexto["grade_semanal"] = filtros.grade_semanal(resultado)
    return templates.TemplateResponse(request=request, name="index.html", context=contexto)


# Só aceita os domínios configurados e aplica as proteções de seguranca.py.
app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost", *seguranca.HOSTS_PUBLICOS])
app.add_middleware(seguranca.LimitarCorpo)
app.add_middleware(seguranca.CabecalhosSeguros, pagina_erro=lambda request, erro: _pagina(request, erro=erro))


# Traduz erros técnicos em mensagens para o aluno.
def _erro_publico(exc: Exception) -> str:
    if isinstance(exc, httpx.HTTPStatusError):
        status = exc.response.status_code
        return ERROS_HTTP.get(status, f"O serviço externo não concluiu a consulta (HTTP {status}). Avise o responsável; o site não usa outro provedor no lugar.")
    if isinstance(exc, httpx.TimeoutException):
        return "O serviço externo demorou demais para responder, e a consulta pode ter sido feita mesmo assim. O site não tenta de novo sozinho; confira antes de autorizar outro envio."
    if isinstance(exc, httpx.RequestError):
        return "Não foi possível conectar ao serviço externo. Tente de novo em instantes."
    if isinstance(exc, json.JSONDecodeError):
        return "A resposta do serviço externo veio incompleta ou em formato inválido. Tente de novo."
    if isinstance(exc, ValueError):
        return str(exc)
    return "Não foi possível montar a recomendação. Tente de novo em instantes."


# Campos do formulário: histórico, até quatro LODs, turnos, versão e autorização da IA.
def _formulario(
    historico: UploadFile = File(...),
    lod: list[UploadFile] = File(default=[]),
    lods_externas: list[UploadFile] = File(default=[]),
    turnos: list[str] = Form(default=[]),
    incluir_outros_cursos: bool = Form(False),
    variante: str = Form("v1"),
    autorizar_transferencia: bool = Form(False),
    previa: str = Form(""),
):
    return SimpleNamespace(**locals())


# Libera a IA só enquanto o termo aceito continua válido e apaga os arquivos no fim da consulta,
# mesmo se houver erro.
@contextmanager
def _envio(request: Request, formulario, externo: bool):
    registro = privacidade.obter(request)
    caminhos = []
    ficha = AUTORIZACAO_EXTERNA.set(lambda: bool(
        externo and registro and (atual := privacidade.obter(request)) and atual.comprovante == registro.comprovante
    ))
    try:
        yield registro, caminhos
    finally:
        AUTORIZACAO_EXTERNA.reset(ficha)
        arquivos.descartar(caminhos, [formulario.historico, *formulario.lod, *formulario.lods_externas])


_lods_ia: dict[tuple[str, str], tuple[float, dict]] = {}
_trava_lods_ia = threading.Lock()


# Lê com a IA uma LOD que o leitor local não conseguiu ler (só V2 a V4, com autorização).
# Guarda o resultado por 10 minutos para não repetir a chamada.
def _leitor_ia(request: Request, variante: str):
    def ler(digest: str, texto: str) -> dict:
        registro = privacidade.obter(request)
        if not registro:
            raise ValueError(EXPIRADA)
        chave_cache = (registro.comprovante, digest)
        with _trava_lods_ia:
            agora = time.time()
            for antiga, (limite, _) in list(_lods_ia.items()):
                if limite <= agora:
                    del _lods_ia[antiga]
            if chave_cache in _lods_ia:
                return _lods_ia[chave_cache][1]
        if not privacidade.registrar_transferencia(request, variante):
            raise ValueError(EXPIRADA)
        dados = lod_via_ia(texto)
        with _trava_lods_ia:
            if len(_lods_ia) >= 64:
                del _lods_ia[min(_lods_ia, key=lambda k: _lods_ia[k][0])]
            _lods_ia[chave_cache] = (time.time() + 600, dados)
        return dados

    return ler


# Hash SHA-256 do arquivo, usado para ligar a prévia aos mesmos arquivos.
def _hash(caminho: Path) -> str:
    return hashlib.sha256(caminho.read_bytes()).hexdigest()


# Confere o formulário, grava os arquivos, lê histórico e LOD e prepara as entradas da recomendação.
# Se uma LOD não for legível localmente, tenta a leitura com IA quando autorizada.
def _preparar_uploads(formulario, caminhos, ler_com_ia=None):
    historico, turnos, outros = formulario.historico, formulario.turnos, formulario.incluir_outros_cursos
    if Path(historico.filename or "").suffix.lower() != ".pdf":
        raise ValueError("O histórico acadêmico precisa ser o PDF emitido pelo SIGECAD.")
    if not turnos or not set(turnos) <= TURNOS or len(set(turnos)) != len(turnos):
        raise ValueError("Selecione os turnos disponíveis: manhã, tarde ou noite, sem repetição.")
    principais = [u for u in formulario.lod if u.filename]
    adicionais = [u for u in formulario.lods_externas if u.filename]
    if adicionais and not outros:
        raise ValueError("Selecione a opção de considerar ofertas de outros cursos.")
    if len(principais) + len(adicionais) > 4:
        raise ValueError("Envie até quatro listas de oferta.")
    if not principais and not ofertas_publicadas.catalogo():
        raise ValueError("Envie de uma a quatro listas de oferta.")
    externas = [False] * len(principais) + [True] * len(adicionais)
    caminho_historico = arquivos.salvar(historico)
    caminhos.append(caminho_historico)
    ofertas = []
    for upload in principais + adicionais:
        ofertas.append(arquivos.salvar(upload))
        caminhos.append(ofertas[-1])
    nomes = [u.filename for u in principais + adicionais]
    assinatura = [
        historico.filename, _hash(caminho_historico),
        [[nome, _hash(caminho), externa] for caminho, nome, externa in zip(ofertas, nomes, externas)],
        ofertas_publicadas.assinatura(),
    ]
    lidas_com_ia = set()
    while True:
        try:
            h, l = arquivos.carregar_entradas(
                caminho_historico, ofertas, nomes_lod=nomes, externas=externas,
                usar_publicadas=all(externas), publicadas_externas=outros,
            )
            break
        except LodIlegivel as exc:
            indice = next((i for i, c in enumerate(ofertas) if str(c) == exc.caminho), None)
            if indice is None or indice in lidas_com_ia:
                raise ValueError(str(exc)) from exc
            if ler_com_ia is None:
                raise ValueError(f"{exc} Na V2, V3 ou V4, com sua autorização, o site tenta ler esta lista com a IA.") from exc
            try:
                dados = ler_com_ia(assinatura[2][indice][1], exc.texto)
            except (ValueError, RuntimeError, httpx.HTTPError) as falha:
                raise ValueError(f"{exc} A leitura com a IA também falhou: {_erro_publico(falha)}") from falha
            convertida = arquivos.salvar_json(dados)
            caminhos.append(convertida)
            ofertas[indice] = convertida
            nomes[indice] = f"{nomes[indice]} (lida com IA; confira os horários)"
            lidas_com_ia.add(indice)
    entradas = preparar_recomendacao(h, l, turnos=turnos, incluir_outros_cursos=outros)
    return h, l, entradas, assinatura


# Página inicial.
@app.api_route("/", methods=["GET", "HEAD"], response_class=HTMLResponse)
async def inicio(request: Request):
    return _pagina(request)


# Página de informações sobre o site.
@app.get("/informacoes", response_class=HTMLResponse)
async def informacoes(request: Request):
    return templates.TemplateResponse(request=request, name="informacoes.html", context={"request": request, **privacidade.contexto(request)})


# Endereços antigos voltam para a página inicial.
@app.get("/avaliacao")
@app.get("/recomendar")
async def voltar_ao_inicio():
    return RedirectResponse("/", status_code=303)


# Informa se há termo aceito neste navegador.
@app.get("/privacidade/estado")
async def estado_privacidade(request: Request):
    return {**privacidade.contexto(request)["consentimento"], "versao": privacidade.VERSAO_TERMO}


# Registra o aceite do termo e cria o cookie da sessão.
@app.post("/privacidade/consentimento")
async def aceitar_privacidade(request: Request, aceite: privacidade.Aceite):
    try:
        token, registro = privacidade.registrar(aceite)
    except ValueError as exc:
        return JSONResponse({"erro": str(exc)}, status_code=400)
    privacidade.revogar(request)
    resposta = JSONResponse(registro.publico())
    resposta.set_cookie(
        privacidade.COOKIE_CONSENTIMENTO, token,
        max_age=privacidade.DURACAO_SESSAO, httponly=True,
        secure=request.url.scheme == "https", samesite="strict", path="/",
    )
    return resposta


# Cancela o aceite e apaga o cookie.
@app.post("/privacidade/revogar")
async def revogar_privacidade(request: Request):
    if not privacidade.origem_permitida(request):
        return JSONResponse({"erro": "Pedido recusado porque não veio desta página. Recarregue o site e tente de novo."}, status_code=403)
    privacidade.revogar(request)
    resposta = JSONResponse({"aceito": False, "versao": privacidade.VERSAO_TERMO})
    resposta.delete_cookie(privacidade.COOKIE_CONSENTIMENTO, path="/", httponly=True, samesite="strict")
    return resposta


# Mostra o comprovante do aceite ativo.
@app.get("/privacidade/comprovante")
async def comprovante_privacidade(request: Request):
    registro = privacidade.obter(request)
    if not registro:
        return JSONResponse({"erro": "Não há autorização ativa neste navegador."}, status_code=404)
    return JSONResponse(registro.publico())


# V2 a V4: lê os arquivos e prepara a prévia do que será enviado à IA, antes do envio.
@app.post("/consulta/preparar")
def preparar_consulta(request: Request, formulario=Depends(_formulario)):
    variante = formulario.variante
    autorizado = formulario.autorizar_transferencia
    with _envio(request, formulario, autorizado) as (registro, caminhos):
        try:
            if variante not in VARIANTES - {"v1"}:
                raise ValueError("Escolha V2, V3 ou V4 para preparar o envio.")
            if not registro:
                raise ValueError("A sessão expirou. Reabra o termo.")
            _, _, entradas, assinatura = _preparar_uploads(formulario, caminhos, _leitor_ia(request, variante) if autorizado else None)
            return JSONResponse(emitir_previa(entradas, variante, registro.comprovante, assinatura))
        except Exception as exc:
            return JSONResponse({"erro": _erro_publico(exc)}, status_code=400)


# Gera a recomendação da versão escolhida. Na V2 a V4, confere se a prévia é dos mesmos arquivos
# e só chama a IA se houver candidatos. Se o aluno marcou a opção, registra os acertos.
@app.post("/recomendar", response_class=HTMLResponse)
def recomendar(request: Request, formulario=Depends(_formulario)):
    variante = (formulario.variante or "v1").lower()
    externo = variante != "v1"
    with _envio(request, formulario, externo and formulario.autorizar_transferencia) as (registro, caminhos):
        try:
            if variante not in VARIANTES:
                raise ValueError("Variante inválida.")
            if not registro or (externo and (not formulario.autorizar_transferencia or not formulario.previa)):
                resposta = _pagina(request, erro="Autorize o envio no botão da consulta ou selecione V1.")
                resposta.status_code = 403
                return resposta
            h, l, entradas, assinatura = _preparar_uploads(formulario, caminhos, _leitor_ia(request, variante) if externo else None)
            candidatos = None
            if externo:
                verificar_previa(formulario.previa, entradas, variante, registro.comprovante, assinatura)
                candidatos = candidatos_elegiveis(entradas[1], entradas[2], entradas[0])
                if candidatos and not privacidade.registrar_transferencia(request, variante):
                    raise ValueError(EXPIRADA)
            resultado = executar_recomendacao(h, l, variante, preparadas=entradas, candidatos=candidatos)
            if not privacidade.obter(request):
                raise ValueError("A sessão expirou durante a consulta. Os arquivos temporários foram descartados.")
            if registro.codigo_acerto and (acerto := acerto_matricula(h, entradas[1], resultado)):
                with suppress(Exception):
                    acertos.registrar(registro.codigo_acerto, variante, *acerto)
            return _pagina(request, resultado=resultado, variante=variante)
        except Exception as exc:
            return _pagina(request, erro=_erro_publico(exc), variante=variante)
