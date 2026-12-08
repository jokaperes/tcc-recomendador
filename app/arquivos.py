# Guarda os arquivos enviados numa pasta temporária privada e apaga tudo depois da consulta.

from __future__ import annotations

import json
import multiprocessing
import multiprocessing.forkserver
import os
import re
import tempfile
import threading
import time
from pathlib import Path

from app.leitura import ler_documentos
from assistente.limites import MAX_UPLOAD, LodIlegivel

MAX_SEGUNDOS_LEITURA = 30
EXTENSOES = {".pdf", ".json", ".xlsx", ".xlsm", ".csv", ".xls"}
_vagas = threading.BoundedSemaphore(3)
_contexto = multiprocessing.get_context("forkserver")
_contexto.set_forkserver_preload(["app.leitura"])
_trava_envios = threading.Lock()
_envios_ativos: set[Path] = set()
AREA_ENVIOS = Path(tempfile.gettempdir()) / f"tcc-matricula-{os.getuid()}"
AREA_ENVIOS.mkdir(mode=0o700, exist_ok=True)
if AREA_ENVIOS.is_symlink() or AREA_ENVIOS.stat().st_uid != os.getuid():
    raise RuntimeError("A área temporária não pertence ao usuário do servidor.")
os.chmod(AREA_ENVIOS, 0o700)


def _gravar(extensao: str, bruto: bytes) -> Path:
    fd, nome = tempfile.mkstemp(suffix=extensao, prefix=f"{os.getpid()}-", dir=AREA_ENVIOS)
    caminho = Path(nome)
    with _trava_envios:
        _envios_ativos.add(caminho)
    try:
        with os.fdopen(fd, "wb") as destino:
            destino.write(bruto)
    except BaseException:
        descartar([caminho], [])
        raise
    return caminho


# Confere extensão e tamanho (até 8 MB) e grava o arquivo enviado na pasta temporária.
def salvar(upload) -> Path:
    extensao = Path(upload.filename or "arquivo.bin").suffix.lower()
    if extensao not in EXTENSOES:
        raise ValueError("Histórico: PDF do SIGECAD. LOD: XLSX, XLSM, CSV, JSON ou PDF.")
    bruto = upload.file.read(MAX_UPLOAD + 1)
    if len(bruto) > MAX_UPLOAD:
        raise ValueError("Arquivo maior que 8 MB.")
    if not bruto:
        raise ValueError("Arquivo vazio.")
    return _gravar(extensao, bruto)


# Grava a LOD lida com IA como JSON temporário, para seguir o mesmo caminho das outras.
def salvar_json(dados: dict) -> Path:
    return _gravar(".json", json.dumps(dados, ensure_ascii=False).encode("utf-8"))


# Fecha os envios e apaga os arquivos temporários da consulta.
def descartar(caminhos, uploads) -> None:
    for upload in uploads:
        upload.file.close()
    for caminho in caminhos:
        caminho.unlink(missing_ok=True)
        with _trava_envios:
            _envios_ativos.discard(caminho)


# Apaga arquivos esquecidos por processos que já terminaram, por exemplo depois de um reinício.
def limpar_abandonados() -> None:
    for arquivo in AREA_ENVIOS.iterdir():
        achado = re.fullmatch(r"(\d+)-[\w-]+\.(pdf|json|xlsx|xlsm|csv|xls)", arquivo.name)
        if not achado or arquivo.is_symlink() or not arquivo.is_file():
            continue
        try:
            metadados = arquivo.stat()
        except FileNotFoundError:
            continue
        if metadados.st_uid != os.getuid():
            continue
        with _trava_envios:
            if arquivo in _envios_ativos:
                continue
        pid = int(achado.group(1))
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            arquivo.unlink(missing_ok=True)
        except PermissionError:
            continue
        else:
            if pid == os.getpid() and time.time() - metadados.st_mtime > 60:
                arquivo.unlink(missing_ok=True)


# Inicia o processo auxiliar que lê os arquivos.
def preparar_leitor() -> None:
    multiprocessing.forkserver.ensure_running()


# Lê histórico e LOD num processo separado, com no máximo 3 leituras ao mesmo tempo
# e limite de 30 segundos. O processo é encerrado no fim, com sucesso ou com erro.
def carregar_entradas(historico, lod, *, nomes_lod=None, externas=None, usar_publicadas=False, publicadas_externas=False):
    if not _vagas.acquire(timeout=MAX_SEGUNDOS_LEITURA):
        raise ValueError("O site está com muitas consultas ao mesmo tempo. Tente novamente em alguns instantes.")
    leitura = escrita = processo = None
    try:
        leitura, escrita = _contexto.Pipe(duplex=False)
        processo = _contexto.Process(target=ler_documentos, args=(escrita, historico, lod, nomes_lod, externas, usar_publicadas, publicadas_externas), daemon=True)
        processo.start()
        escrita.close()
        if not leitura.poll(MAX_SEGUNDOS_LEITURA):
            raise ValueError("A leitura excedeu 30 segundos. Envie arquivos mais simples ou uma LOD em CSV/JSON.")
        try:
            sucesso, resultado = leitura.recv()
        except EOFError as exc:
            raise ValueError("A leitura foi interrompida por exceder os recursos disponíveis ou por arquivo inválido.") from exc
        if not sucesso and isinstance(resultado, dict):
            raise LodIlegivel(resultado["mensagem"], resultado["caminho"], resultado["texto"])
        if not sucesso:
            raise ValueError(resultado)
        return resultado
    finally:
        try:
            if escrita is not None:
                escrita.close()
            if leitura is not None:
                leitura.close()
            if processo is not None and processo.pid is not None:
                processo.join(timeout=0.2)
                if processo.is_alive():
                    processo.terminate()
                    processo.join(timeout=1)
                if processo.is_alive():
                    processo.kill()
                    processo.join(timeout=1)
                processo.close()
        finally:
            _vagas.release()
