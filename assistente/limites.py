# Limites de tamanho para arquivos, textos e respostas, contra arquivos muito grandes ou maliciosos.

MAX_UPLOAD = 8 * 1024 * 1024
MAX_CORPO = 2 * MAX_UPLOAD + 64 * 1024
MAX_PAGINAS = 80
MAX_TEXTO = 1024 * 1024
MAX_LINHAS = 5000
MAX_COLUNAS = 64
MAX_CELULA = 2048
MAX_OFERTAS = 1000
MAX_ITENS_HISTORICO = 2000
MAX_HORARIOS = 24
MAX_ENTRADAS_ZIP = 256
MAX_XLSX_EXPANDIDO = 32 * 1024 * 1024
MAX_CONTEXTO = 96 * 1024
MAX_RESPOSTA = 16 * 1024
MAX_SUGESTOES = 40


# Erro quando um arquivo passa dos limites.
class LimiteDocumento(ValueError):
    pass


# Erro quando o leitor local não consegue ler a LOD. Guarda o texto para a leitura com IA, se autorizada.
class LodIlegivel(ValueError):
    def __init__(self, mensagem: str, caminho: str, texto: str):
        super().__init__(mensagem)
        self.caminho = caminho
        self.texto = texto


# Recusa textos com mais de 1 milhão de caracteres.
def conferir_texto(texto: str) -> str:
    if len(texto) > MAX_TEXTO:
        raise LimiteDocumento("O documento excede o limite de texto extraído (1 milhão de caracteres).")
    return texto


# Confere linhas, colunas e tamanho das células de uma planilha.
def conferir_linha(linha: list, numero: int, caracteres_anteriores: int = 0) -> int:
    if numero > MAX_LINHAS or len(linha) > MAX_COLUNAS:
        raise LimiteDocumento("A oferta excede o limite de 5.000 linhas ou 64 colunas.")
    tamanhos = [len(str(c)) for c in linha if c is not None]
    if any(tamanho > MAX_CELULA for tamanho in tamanhos):
        raise LimiteDocumento("A oferta contém uma célula com mais de 2.048 caracteres.")
    total = caracteres_anteriores + sum(tamanhos)
    if total > MAX_TEXTO:
        raise LimiteDocumento("A oferta excede o limite de texto extraído.")
    return total
