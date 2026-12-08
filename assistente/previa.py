# Prévia da consulta com IA: o servidor assina o que vai ser enviado, e a consulta só segue
# se os arquivos, a versão e a sessão forem os mesmos da prévia, dentro de 10 minutos.

from __future__ import annotations

import hashlib
import hmac
import json
import secrets
import threading
import time

from assistente.llm import candidatos_elegiveis, montar_solicitacao
from assistente.recomendador import validar_matriz_ppc

_SEGREDO = secrets.token_bytes(32)
_consumidas: dict[str, float] = {}
_lock_previas = threading.Lock()


def _assinar(entradas, variante, comprovante, arquivos, prazo, nonce):
    conteudo = [[entrada.model_dump(mode="json") for entrada in entradas], variante, comprovante, arquivos, prazo, nonce]
    bruto = json.dumps(conteudo, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()
    return hmac.new(_SEGREDO, bruto, hashlib.sha256).hexdigest()


# Confere os dados, monta a solicitação que iria à IA (sem enviar)
# e devolve uma assinatura válida por 10 minutos.
def emitir_previa(entradas, variante, comprovante, arquivos):
    historico, ppc, lod = entradas
    if variante == "v4":
        validar_matriz_ppc(historico, ppc)
    candidatos = candidatos_elegiveis(ppc, lod, historico)
    if candidatos:
        montar_solicitacao(historico, ppc, lod, variante in {"v3", "v4"}, candidatos)
    prazo, nonce = int(time.time()) + 600, secrets.token_hex(12)
    assinatura = _assinar(entradas, variante, comprovante, arquivos, prazo, nonce)
    return {"previa": f"{prazo}.{nonce}.{assinatura}", "variante": variante, "consulta_ia": bool(candidatos)}


# Confere a assinatura e impede que a mesma prévia seja usada duas vezes.
def verificar_previa(token, entradas, variante, comprovante, arquivos):
    try:
        prazo_texto, nonce, assinatura = token.split(".")
        prazo = int(prazo_texto)
        valida = time.time() < prazo <= time.time() + 600 and hmac.compare_digest(
            assinatura, _assinar(entradas, variante, comprovante, arquivos, prazo, nonce)
        )
    except (ValueError, TypeError):
        valida = False
    if not valida:
        raise ValueError("A autorização expirou ou os dados mudaram. Inicie a consulta novamente.")
    with _lock_previas:
        for antiga, limite in list(_consumidas.items()):
            if limite <= time.time():
                del _consumidas[antiga]
        if token in _consumidas:
            raise ValueError("Este envio já foi iniciado. Inicie uma nova consulta se quiser repetir.")
        if len(_consumidas) >= 1024:
            raise ValueError("Muitas consultas em andamento. Tente novamente em instantes.")
        _consumidas[token] = prazo
