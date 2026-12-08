# Leitura dos arquivos enviados num processo separado, com limite de CPU e de memória.

from __future__ import annotations

import logging
import os
import resource
import json
import sys

from pydantic import ValidationError

from assistente.fluxo_recomendacao import carregar_entradas
from assistente.limites import LodIlegivel
from assistente.ppc import catalogo

catalogo()


# Roda no processo filho: lê histórico e LOD sem acesso à chave da IA
# e devolve o resultado, ou uma mensagem de erro em português, pelo canal.
def ler_documentos(canal, historico, lod, nomes_lod, externas, usar_publicadas, publicadas_externas):
    try:
        logging.disable(logging.CRITICAL)
        os.environ["OPENROUTER_API_KEY"] = ""
        resource.setrlimit(resource.RLIMIT_CPU, (25, 26))
        if sys.platform.startswith("linux"):
            resource.setrlimit(resource.RLIMIT_AS, (512 * 1024 * 1024,) * 2)
        canal.send((True, carregar_entradas(historico, lod, nomes_lod=nomes_lod, externas=externas,
                                            usar_publicadas=usar_publicadas, publicadas_externas=publicadas_externas)))
    except LodIlegivel as exc:
        canal.send((False, {"mensagem": str(exc)[:500], "caminho": exc.caminho, "texto": exc.texto}))
    except json.JSONDecodeError:
        canal.send((False, "Não foi possível ler a lista de oferta em JSON. O conteúdo está incompleto ou em formato inválido."))
    except UnicodeError:
        canal.send((False, "Não foi possível ler o texto do arquivo. Salve a lista de oferta em UTF-8 ou envie em XLSX ou PDF."))
    except ValidationError:
        canal.send((False, "Os arquivos têm campos em formato inesperado. Confira o histórico e as colunas de disciplina, carga e horário da lista de oferta."))
    except ValueError as exc:
        canal.send((False, str(exc)[:500]))
    except Exception:
        canal.send((False, "Não foi possível ler os arquivos. Confira o PDF e a LOD enviados."))
    finally:
        canal.close()
