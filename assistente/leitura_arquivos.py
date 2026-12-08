# Leitores locais do histórico (PDF do SIGECAD) e da LOD (XLSX, CSV, JSON ou PDF com texto),
# com limites de tamanho. A leitura com IA só é usada para uma LOD que o leitor local não leu,
# quando o aluno autoriza.

from __future__ import annotations

import csv
import json
import re
import zipfile
from contextlib import contextmanager
from datetime import datetime, time
from io import StringIO
from pathlib import Path

import pdfplumber
import pypdfium2
from openpyxl import load_workbook
from openpyxl.xml import DEFUSEDXML
from pdfminer.pdfpage import PDFPage

from assistente.llm import completar_json
from assistente.lod import DIA
from assistente.modelos import Historico, Intervalo, ItemHistorico, LOD, Oferta, Situacao
from assistente.limites import (
    LimiteDocumento, MAX_UPLOAD, MAX_PAGINAS, MAX_LINHAS, MAX_COLUNAS,
    MAX_ENTRADAS_ZIP, MAX_XLSX_EXPANDIDO, MAX_TEXTO, conferir_linha, conferir_texto,
)


def _conferir_arquivo(caminho: Path) -> None:
    if caminho.stat().st_size > MAX_UPLOAD:
        raise LimiteDocumento("Arquivo maior que 8 MB.")


# Abre o PDF recusando arquivos com mais de 80 páginas.
@contextmanager
def _abrir_pdf(caminho: Path):
    _conferir_arquivo(caminho)
    with pdfplumber.open(caminho) as pdf:
        for numero, _ in enumerate(PDFPage.create_pages(pdf.doc), 1):
            if numero > MAX_PAGINAS:
                raise LimiteDocumento("O documento excede o limite de 80 páginas.")
        yield pdf


# Abre a planilha com leitura segura de XML e limite de tamanho descompactado.
@contextmanager
def _abrir_planilha(caminho: Path):
    _conferir_arquivo(caminho)
    if not DEFUSEDXML:
        raise ValueError("A leitura segura de planilhas não está disponível no servidor.")
    with zipfile.ZipFile(caminho) as pacote:
        entradas = pacote.infolist()
        if len(entradas) > MAX_ENTRADAS_ZIP or sum(e.file_size for e in entradas) > MAX_XLSX_EXPANDIDO:
            raise LimiteDocumento("A planilha excede o limite de 32 MB descompactados ou 256 arquivos internos.")
    try:
        planilha = load_workbook(caminho, data_only=True, read_only=True, keep_links=False)
    except ValueError as exc:
        raise ValueError("A planilha contém XML inválido ou inseguro. Exporte uma nova cópia em XLSX ou CSV.") from exc
    try:
        yield planilha
    finally:
        planilha.close()


def _linhas_aba(aba, anteriores: int):
    if aba.max_column and aba.max_column > MAX_COLUNAS:
        raise LimiteDocumento("A oferta excede o limite de 64 colunas.")
    tamanho = 0
    for numero, linha in enumerate(aba.iter_rows(values_only=True), anteriores + 1):
        linha = list(linha)
        tamanho = conferir_linha(linha, numero, tamanho)
        yield linha


def _texto_paginas(pdf, *, x_tolerance_ratio: float | None = None) -> str:
    partes = []
    tamanho = 0
    for pagina in pdf.pages:
        texto = pagina.extract_text(x_tolerance_ratio=x_tolerance_ratio) or ""
        tamanho += len(texto) + 1
        if tamanho > MAX_TEXTO:
            raise LimiteDocumento("O documento excede o limite de texto extraído.")
        partes.append(texto)
        pagina.close()
    return conferir_texto("\n".join(partes))


# Padrões do texto do histórico do SIGECAD (disciplina, período, ingresso, curso, faculdade).
RE_ITEM = re.compile(
    r"(?P<codigo>\d{7,12})\s*[-–—]\s*(?P<nome>.+?)\s+"
    r"(?:(?P<faltas>\d+)\s+)?(?P<ch>\d{2,3})\s+"
    r"(?P<nota>\d+[.,]\d+)?\s*"
    r"(?P<sit>AP|APE|RP|MA|LEG|DS|DC|RF|RN)\s+"
    r"(?P<tipo>[A-Z]{2,4})",
    re.IGNORECASE,
)
RE_INICIO_ITEM = re.compile(r"^\d{7,12}\s*[-–—](?![-–—])\s*")

RE_PERIODO = re.compile(r"^(20\d{2}\.\d)\s*$")
RE_INGRESSO = re.compile(r"Ano de Ingresso:\s*(\d{4}).*?Semestre:\s*(\d)", re.I | re.S)
RE_ELETIVAS_PROJETOS = re.compile(
    r"eletivas,?\s+em\s+decorr[êe]ncia\s+de\s+participa[çc][ãa]o\s+em\s+programas\s+e\s+projetos[^:]{0,160}:\s*(\d{1,4})\s*horas",
    re.I,
)
RE_CURSO = re.compile(r"Curso:\s*(?:[\d\-\[\]]+\s*-+\s*)?(.+)")
RE_COD_CURSO = re.compile(r"\[(\d{4})\]")
RE_FACULDADE = re.compile(r"Faculdade:\s*([A-Za-z]{3,8})")


# Extrai o texto do PDF com o pypdfium2.
def _texto_pdfium(caminho: Path) -> str:
    _conferir_arquivo(caminho)
    documento = pypdfium2.PdfDocument(caminho)
    try:
        if len(documento) > MAX_PAGINAS:
            raise LimiteDocumento("O documento excede o limite de 80 páginas.")
        partes = []
        tamanho = 0
        for indice in range(len(documento)):
            pagina = documento[indice]
            texto_pagina = pagina.get_textpage()
            texto = texto_pagina.get_text_range().replace("\r\n", "\n").replace("\r", "\n")
            texto_pagina.close()
            pagina.close()
            tamanho += len(texto) + 1
            if tamanho > MAX_TEXTO:
                raise LimiteDocumento("O documento excede o limite de texto extraído.")
            partes.append(texto)
    finally:
        documento.close()
    return conferir_texto("\n".join(partes))


# Lê o histórico. Se o primeiro leitor de PDF falhar, tenta com o pdfplumber.
def extrair_historico_pdf(caminho: Path) -> Historico:
    try:
        return historico_de_texto(_texto_pdfium(caminho))
    except LimiteDocumento:
        raise
    except Exception:
        pass
    with _abrir_pdf(caminho) as pdf:
        texto = _texto_paginas(pdf, x_tolerance_ratio=0.15)
    return historico_de_texto(texto)


# Converte o texto do histórico em curso, faculdade, ingresso e lista de disciplinas cursadas.
def historico_de_texto(texto: str) -> Historico:
    conferir_texto(texto)
    achado_curso = RE_CURSO.search(texto)
    if not achado_curso:
        raise ValueError("Não encontrei o curso no histórico acadêmico.")
    curso = re.sub(r"\s+", " ", achado_curso.group(1).split("\n")[0].strip())
    achado_cod = RE_COD_CURSO.search(texto)
    achado_fac = RE_FACULDADE.search(texto)
    if not achado_fac:
        raise ValueError("Não encontrei a faculdade no histórico acadêmico.")
    faculdade = achado_fac.group(1).upper()
    achado_ing = RE_INGRESSO.search(texto)
    if not achado_ing:
        raise ValueError("Não encontrei o ano e o semestre de ingresso no histórico acadêmico.")
    ano, semestre = int(achado_ing.group(1)), int(achado_ing.group(2))
    itens: list[ItemHistorico] = []
    periodo = ""
    pendente = ""
    erro_disciplina = "Não consegui ler integralmente uma disciplina do histórico. Exporte um novo PDF do SIGECAD; nenhum resultado parcial foi usado."
    for linha in texto.splitlines():
        linha = " ".join(linha.split())
        if not linha:
            continue
        if RE_PERIODO.match(linha):
            if pendente:
                raise ValueError(erro_disciplina)
            periodo = linha
            continue
        if RE_INICIO_ITEM.match(linha):
            if pendente:
                raise ValueError(erro_disciplina)
            pendente = linha
        elif pendente:
            pendente += " " + linha
        else:
            continue
        if len(pendente) > 1024:
            raise ValueError(erro_disciplina)
        resultado_busca = RE_ITEM.fullmatch(pendente)
        if not resultado_busca:
            continue
        nota = resultado_busca.group("nota")
        itens.append(
            ItemHistorico(
                codigo=resultado_busca.group("codigo"),
                nome=resultado_busca.group("nome").strip(" -"),
                periodo=periodo,
                ch=int(resultado_busca.group("ch")),
                nota=float(nota.replace(",", ".")) if nota else None,
                situacao=Situacao(resultado_busca.group("sit").upper()),
                tipo=resultado_busca.group("tipo").upper(),
            )
        )
        pendente = ""
    if pendente:
        raise ValueError(erro_disciplina)
    if not itens:
        raise ValueError("Não encontrei disciplinas neste histórico. Use o PDF oficial da UFGD.")
    projetos = RE_ELETIVAS_PROJETOS.search(texto)
    return Historico(
        curso=curso,
        codigo_curso=achado_cod.group(1) if achado_cod else None,
        faculdade=faculdade,
        ano_ingresso=ano,
        semestre_ingresso=semestre,
        itens=itens,
        ch_eletivas_projetos=int(projetos.group(1)) if projetos else 0,
    )


def _cel(valor) -> str:
    if valor is None:
        return ""
    if isinstance(valor, (datetime, time)):
        return valor.strftime("%H:%M")
    return str(valor).strip()


def _hora(trecho) -> tuple[str, str]:
    if isinstance(trecho, (datetime, time)):
        hhmm = trecho.strftime("%H:%M")
        return hhmm, hhmm
    texto = _cel(trecho).lower().replace(" ", "")
    resultado_busca = re.fullmatch(
        r"(\d{1,2})(?:[:h](\d{2}))?(?:h?[-–—]|h)(\d{1,2})(?:[:h-](\d{2}))?h?", texto
    )
    if not resultado_busca:
        raise ValueError(f"Horário inválido na LOD: {_cel(trecho)}.")

    def peca(hora: str, minuto: str | None) -> str:
        return f"{int(hora):02d}:{int(minuto or 0):02d}"

    return peca(resultado_busca.group(1), resultado_busca.group(2)), peca(resultado_busca.group(3), resultado_busca.group(4))


def _dias(trecho) -> list[int]:
    texto = _cel(trecho).lower().replace("ç", "c")
    achados: list[int] = []
    for chave, dia in sorted(DIA.items(), key=lambda item: -len(item[0])):
        if re.search(r"\b" + re.escape(chave) + r"s?\b", texto) and dia not in achados:
            achados.append(dia)
    if not achados:
        raise ValueError(f"Dia da semana inválido na LOD: {_cel(trecho)}.")
    return achados


_SEM_ACENTO = str.maketrans("áãéíóôç", "aaeiooc")


def _chave_col(nome: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", _cel(nome).lower().translate(_SEM_ACENTO)).strip()


# Nomes de coluna aceitos na LOD para cada campo.
COLUNAS = {
    "curso": "curso",
    "disciplina": "nome", "disciplinas": "nome", "disciplinas ofertadas": "nome", "componente": "nome", "nome": "nome",
    "dia": "dia", "dias": "dia", "dia da semana": "dia",
    "horario": "horario", "horarios": "horario", "hora": "horario",
    "turma": "turma", "pratica teorica": "turma", "pratica/teorica": "turma", "t p": "turma",
    "codigo": "codigo", "cod": "codigo",
    "ppc": "ppc",
    "ch": "ch", "c h": "ch",
    "semestre": "semestre",
    "periodo": "periodo",
    "observacao": "obs", "obs": "obs",
}


# Acha as colunas de disciplina, dia e horário pelo cabeçalho.
def _mapa_cabecalho(linha: list) -> dict[str, int] | None:
    mapa: dict[str, int] = {}
    dias_horarios = []
    for i, cel in enumerate(linha):
        coluna = _chave_col(cel)
        if coluna == "dia horario":
            dias_horarios.append(i)
        campo = COLUNAS.get(coluna) or next(
            (valor for nome, valor in COLUNAS.items() if " " in nome and coluna.endswith(" " + nome)), None
        )
        if campo and campo not in mapa:
            mapa[campo] = i
    if len(dias_horarios) == 2:
        mapa.setdefault("dia", dias_horarios[0])
        mapa.setdefault("horario", dias_horarios[1])
    if "nome" in mapa and "dia" in mapa and "horario" in mapa:
        return mapa
    return None


# Sem cabeçalho reconhecível, deduz as colunas pelo conteúdo das linhas.
def _mapa_por_conteudo(linhas: list[list]) -> tuple[dict[str, int], int] | None:
    for i, linha in enumerate(linhas[:40]):
        texto = _chave_col(" ".join(_cel(c) for c in linha)).replace(" ", "")
        if not ("disciplina" in texto and "dia" in texto and "hor" in texto):
            continue
        dados = [l for l in linhas[i + 1:] if any(_cel(c) for c in l)][:60]
        if not dados:
            return None
        largura = max(len(l) for l in dados)

        def proporcao(teste):
            contagens = []
            for coluna in range(largura):
                validos = 0
                for l in dados:
                    try:
                        validos += coluna < len(l) and bool(_cel(l[coluna])) and teste(_cel(l[coluna]))
                    except ValueError:
                        pass
                contagens.append(validos / len(dados))
            return contagens

        def melhor(contagens, usados):
            livres = [(v, c) for c, v in enumerate(contagens) if c not in usados and v >= 0.5]
            return max(livres)[1] if livres else None

        mapa: dict[str, int] = {}
        for campo, teste in (
            ("horario", lambda v: bool(_hora(v))),
            ("dia", lambda v: bool(_dias(v))),
            ("turma", lambda v: bool(re.fullmatch(r"[TP]\d*", v, re.I))),
            ("ppc", lambda v: bool(re.fullmatch(r"NOVO|\d{4}", v, re.I))),
            ("nome", lambda v: len(re.findall(r"[^\W\d_]", v)) >= 6),
        ):
            coluna = melhor(proporcao(teste), set(mapa.values()))
            if coluna is not None:
                mapa[campo] = coluna
        if {"nome", "dia", "horario"} <= set(mapa):
            return mapa, i + 1
        return None
    return None


def _pegar(linha: list, mapa: dict[str, int], campo: str) -> str:
    i = mapa.get(campo)
    if i is None or i >= len(linha):
        return ""
    return _cel(linha[i])


def _carga_horaria(valor: str) -> int:
    if not valor:
        return 0
    achado = re.fullmatch(r"(\d{1,5})(?:[.,]0+)?(?:\s*(?:h|h/a|h-a|horas?(?:[- ]aula)?))?", valor, re.I)
    if not achado:
        raise ValueError("Carga horária inválida na LOD. Informe um total inteiro e não negativo por disciplina.")
    return int(achado.group(1))


def _identidade_oferta(nome: str, codigo: str) -> tuple[str, str | None]:
    prefixo = re.fullmatch(r"(\d{6,14})\s*[-–:]\s*(.+)", nome) or re.fullmatch(r"(\d{7,12})\s+([^\d\s].+)", nome)
    if prefixo:
        if codigo and codigo.lstrip("0") != prefixo[1].lstrip("0"):
            raise ValueError("Os códigos da disciplina divergem na LOD.")
        codigo = codigo or prefixo[1]
        nome = prefixo[2].strip()
    optativa = re.fullmatch(r"(?:optativa|eletiva)\s+[IVX\d]+\s*(?:[-–:]\s*(.+)|\((.+)\))", nome, re.I)
    if optativa:
        nome = (optativa[1] or optativa[2]).strip()
    return nome, codigo or None


def _codigo_partido(nome: str, codigo: str, dia: str) -> tuple[str, str, str]:
    junto = codigo.replace(" ", "")
    if not re.fullmatch(r"\d{2,14}", junto):
        return nome, codigo, dia
    novo_nome, novo_dia = nome, dia
    fim = re.fullmatch(r"(.*[^\d\s])\s*(\d{3,})", nome)
    if fim:
        novo_nome, junto = fim[1].strip(), fim[2] + junto
    inicio = re.fullmatch(r"(\d{2,})(?:\s+(\D.*))?", dia)
    if inicio:
        junto, novo_dia = junto + inicio[1], (inicio[2] or "").strip()
    if len(junto) > 14:
        return nome, codigo, dia
    return novo_nome, junto, novo_dia


# Converte as linhas de uma tabela (de qualquer formato) em turmas com horários.
def lod_de_linhas(linhas: list[list], curso: str = "", periodo: str = "") -> LOD:
    if len(linhas) > MAX_LINHAS:
        raise LimiteDocumento("A oferta excede o limite de 5.000 linhas.")
    tamanho = 0
    for numero, linha in enumerate(linhas, 1):
        tamanho = conferir_linha(linha, numero, tamanho)
    mapa = None
    inicio = 0
    for i, linha in enumerate(linhas):
        mapa = _mapa_cabecalho(linha)
        if mapa:
            inicio = i + 1
            break
    if not mapa and (por_conteudo := _mapa_por_conteudo(linhas)):
        mapa, inicio = por_conteudo
    if not mapa:
        raise ValueError("Não achei o cabeçalho da LOD. Preciso das colunas Disciplina, Dia e Horário.")
    ofertas: list[Oferta] = []
    erros_horario: list[ValueError] = []
    for linha in linhas[inicio:]:
        if not any(_cel(c) for c in linha):
            continue
        nome = _pegar(linha, mapa, "nome")
        if not nome or _chave_col(nome) in COLUNAS:
            continue
        turma = _pegar(linha, mapa, "turma")
        horario = _pegar(linha, mapa, "horario")
        nome, codigo_lido, dia = _codigo_partido(nome, _pegar(linha, mapa, "codigo"), _pegar(linha, mapa, "dia"))
        sem_horario = {"n a", "nao se aplica", "a definir", "a combinar", "sem horario fixo"}
        if _chave_col(dia) in sem_horario or _chave_col(horario) in sem_horario:
            dia = horario = ""
        incompleto = bool(dia) != bool(horario)
        if incompleto:
            dia = horario = ""
        horarios = []
        if dia and horario:
            try:
                inicio_h, fim_h = _hora(horario)
                if inicio_h >= fim_h:
                    raise ValueError(f"Horário inválido para {nome} na LOD: {horario}.")
                horarios = [Intervalo(dia=d, inicio=inicio_h, fim=fim_h) for d in _dias(dia)]
            except ValueError as exc:
                erros_horario.append(exc)
                incompleto = True
        ch = _carga_horaria(_pegar(linha, mapa, "ch"))
        nome, codigo = _identidade_oferta(nome, codigo_lido)
        carga_no_nome = re.fullmatch(r"(.+?)\s*[-–]\s*\((\d{2,3})\s*h\)(?:\s*\(reoferta\))?", nome, re.I)
        if carga_no_nome:
            nome = carga_no_nome[1].strip()
            ch = ch or int(carga_no_nome[2])
        ofertas.append(
            Oferta(
                nome=nome,
                curso=re.sub(r"^\d{3,5}[A-Z]?\s*[-–]\s*", "", _pegar(linha, mapa, "curso")) or curso,
                codigo=codigo,
                turma=turma,
                ch=ch,
                ppc=_pegar(linha, mapa, "ppc"),
                horarios=horarios,
                horarios_incompletos=incompleto,
                observacao=_pegar(linha, mapa, "obs") or None,
            )
        )
    if not ofertas:
        raise ValueError("A planilha abriu, mas não veio nenhuma disciplina.")
    if erros_horario and (len(erros_horario) > 3 or not any(o.horarios for o in ofertas)):
        raise erros_horario[0]
    return LOD(curso=curso, periodo=periodo, ofertas=ofertas)


# Lê a LOD em XLSX.
def lod_de_xlsx(caminho: Path) -> LOD:
    linhas: list[list] = []
    with _abrir_planilha(caminho) as planilha:
        for aba in planilha.worksheets:
            linhas.extend(_linhas_aba(aba, len(linhas)))
            if any(_mapa_cabecalho(r) for r in linhas):
                break
    return lod_de_linhas(linhas)


def _texto_csv(caminho: Path) -> str:
    _conferir_arquivo(caminho)
    bruto = caminho.read_bytes()
    try:
        return bruto.decode("utf-8-sig")
    except UnicodeDecodeError:
        return bruto.decode("latin-1")


# Lê a LOD em CSV, descobrindo o separador.
def lod_de_csv(caminho: Path) -> LOD:
    texto = _texto_csv(caminho)
    amostra = texto[:2048]
    try:
        separador = csv.Sniffer().sniff(amostra, delimiters=",;\t").delimiter
    except csv.Error:
        separador = ";" if amostra.count(";") > amostra.count(",") else ","
    linhas = []
    tamanho = 0
    for numero, linha in enumerate(csv.reader(StringIO(texto), delimiter=separador), 1):
        tamanho = conferir_linha(linha, numero, tamanho)
        linhas.append(linha)
    return lod_de_linhas(linhas)


# Lê a LOD em JSON no formato do próprio site.
def lod_de_json(caminho: Path) -> LOD:
    _conferir_arquivo(caminho)
    return LOD.model_validate(json.loads(caminho.read_text(encoding="utf-8")))


# Lê a LOD em PDF: primeiro pelas tabelas e, se não der, pelo texto das páginas.
def lod_de_pdf(caminho: Path) -> LOD:
    with _abrir_pdf(caminho) as pdf:
        erro_tabela = None
        for configuracao in ({}, {"text_use_text_flow": True}):
            linhas: list[list] = []
            tamanho = 0
            for pagina in pdf.pages:
                for tabela in pagina.extract_tables(configuracao) or []:
                    for linha_planilha in tabela:
                        tamanho = conferir_linha(linha_planilha, len(linhas) + 1, tamanho)
                        linhas.append([_cel(c) for c in linha_planilha])
            if not linhas:
                break
            try:
                return lod_de_linhas(linhas)
            except LimiteDocumento:
                raise
            except ValueError as exc:
                if erro_tabela is None or str(erro_tabela).startswith("Não achei o cabeçalho"):
                    erro_tabela = exc
        texto = _texto_paginas(pdf)
    try:
        return lod_de_linhas([re.split(r"\s{2,}", linha.strip()) for linha in texto.splitlines() if linha.strip()])
    except LimiteDocumento:
        raise
    except ValueError:
        if erro_tabela is not None and not str(erro_tabela).startswith("Não achei o cabeçalho"):
            raise erro_tabela
        raise


def _texto_planilha(caminho: Path) -> str:
    blocos = []
    numero = 0
    tamanho = 0
    with _abrir_planilha(caminho) as planilha:
        for aba in planilha.worksheets:
            linhas = []
            for linha_planilha in _linhas_aba(aba, numero):
                numero += 1
                celulas = [_cel(c) for c in linha_planilha]
                if any(celulas):
                    linha = "\t".join(celulas)
                    tamanho += len(linha) + 1
                    if tamanho > MAX_TEXTO:
                        raise LimiteDocumento("A planilha excede o limite de texto extraído.")
                    linhas.append(linha)
            if linhas:
                blocos.append(f"# {aba.title}\n" + "\n".join(linhas))
    return conferir_texto("\n\n".join(blocos))


# Texto bruto da LOD, usado só na leitura com IA.
def texto_lod(caminho: Path) -> str:
    _conferir_arquivo(caminho)
    extensao = caminho.suffix.lower()
    if extensao in {".xlsx", ".xlsm"}:
        return _texto_planilha(caminho)
    if extensao == ".csv":
        return conferir_texto(_texto_csv(caminho))
    if extensao == ".json":
        return conferir_texto(caminho.read_text(encoding="utf-8"))
    if extensao == ".pdf":
        with _abrir_pdf(caminho) as pdf:
            return _texto_paginas(pdf)
    return ""


# Instruções para a IA ler uma LOD. O resultado passa pelas mesmas conferências da leitura local.
INSTRUCOES_LOD = (
    "Extraia as turmas desta Lista de Oferta de Disciplinas (LOD) da UFGD. "
    'Responda só JSON: {"periodo":"AAAA-S","curso":"","ofertas":[{"nome":"","codigo":"","turma":"",'
    '"horarios":[[0,"HH:MM","HH:MM"]]}]}. '
    "Em horarios, cada item é [dia, início, fim], com dia 0=segunda, 1=terça, 2=quarta, 3=quinta, 4=sexta, 5=sábado, 6=domingo. "
    "Uma oferta por turma; aulas da mesma turma em dias diferentes entram juntas em horarios. "
    "Em grade (dias nas colunas e horas nas linhas), junte os blocos seguidos da mesma disciplina. "
    "codigo e turma só quando estiverem escritos; turma escrita junto ao nome, como (P1) ou T2, vai em turma e sai do nome; "
    "curso só se a lista disser. "
    "Ignore professores, salas, vagas e observações. "
    "Não invente disciplina, código, turma, dia ou horário; use texto vazio ou lista vazia quando a fonte não informar."
)

# No máximo 80 KB do texto da LOD vão para a IA.
MAX_TEXTO_LOD_IA = 80 * 1024


# Converte cada turma devolvida pela IA, descartando o que estiver fora do formato.
def _oferta_de_ia(item) -> Oferta | None:
    if not isinstance(item, dict):
        return None
    nome = str(item.get("nome") or "").strip()[:256]
    if not nome:
        return None
    horarios = []
    for bloco in item.get("horarios") or []:
        try:
            dia, inicio, fim = bloco
            horarios.append(Intervalo(dia=int(dia), inicio=str(inicio).strip(), fim=str(fim).strip()))
        except (TypeError, ValueError):
            continue
    codigo = re.sub(r"\D", "", str(item.get("codigo") or ""))[:14] or None
    return Oferta(nome=nome, codigo=codigo, turma=str(item.get("turma") or "").strip()[:48], horarios=horarios[:24])


# Lê com a IA uma LOD que o leitor local não leu. Só o texto da LOD é enviado, nunca o histórico.
def lod_via_ia(texto: str) -> dict:
    dados = completar_json(
        "Você extrai listas de oferta de disciplinas. Responda só JSON, sem inventar dados.",
        INSTRUCOES_LOD + "\nLista:\n" + texto,
        timeout=75.0,
        max_tokens=4096,
    )
    ofertas = [o for o in map(_oferta_de_ia, dados.get("ofertas") or []) if o is not None]
    if len(ofertas) < 2:
        raise ValueError("A IA também não encontrou turmas nesta lista de oferta.")
    periodos = periodos_em(str(dados.get("periodo") or "")[:64])
    lod = LOD(curso=str(dados.get("curso") or "").strip()[:256], periodo=next(iter(periodos)) if len(periodos) == 1 else "",
              ofertas=ofertas)
    return lod.model_dump(mode="json")


# Leitor de cada extensão de arquivo.
LEITORES = {".json": lod_de_json, ".xlsx": lod_de_xlsx, ".xlsm": lod_de_xlsx, ".csv": lod_de_csv, ".pdf": lod_de_pdf}


# Lê a LOD com o leitor da extensão.
def tentar_lod(caminho: Path) -> LOD:
    extensao = caminho.suffix.lower()
    if extensao not in LEITORES:
        raise ValueError("Salve o .xls como .xlsx e envie de novo." if extensao == ".xls" else "LOD: use .xlsx, .csv, .json ou .pdf.")
    lod = LEITORES[extensao](caminho)
    if not lod.ofertas:
        raise ValueError("Não achei o cabeçalho da LOD. Preciso das colunas Disciplina, Dia e Horário.")
    return lod


# Acha períodos como "2026-2", "2026/2" ou "2º semestre de 2026" num texto.
def periodos_em(texto: str) -> set[str]:
    periodos = {f"{ano}-{semestre}" for ano, semestre in re.findall(r"(?<!\d)(20\d{2})(?:\s*[./_-]\s*0?|\s+)([12])(?![\d:]|\s*[º°oª]?\s*ano)", texto)}
    for padrao in (r"(?<!\d)([12])\s*[º°oª]?\s*semestre\s*(?:de\s*|[./_-]\s*)?(20\d{2})(?!\d)",
                   r"semestre\s*([12])\s*(?:de\s*|[./_-]\s*)?(20\d{2})(?!\d)",
                   r"(?<![\d.:])([12])\s+(20\d{2})\s+semestre"):
        periodos.update(f"{ano}-{semestre}" for semestre, ano in re.findall(padrao, texto, re.I))
    return periodos


# Período da LOD pelo conteúdo, pelo nome do arquivo e pelas linhas de título.
# Recusa arquivo com mais de um período.
def identificar_periodo_lod(caminho: Path, periodo: str = "", nome_original: str = "") -> str:
    candidatos = periodos_em(periodo) | periodos_em(nome_original or caminho.name)
    texto = texto_lod(caminho)
    for linha in texto.splitlines():
        rotulo = _chave_col(linha)
        if any(termo in rotulo for termo in ("oferta", "lod", "ensalamento", "periodo letivo", "semestre letivo")):
            candidatos.update(periodos_em(linha))
    if len(candidatos) > 1:
        raise ValueError("A LOD indica mais de um período. Envie um arquivo referente a um único semestre.")
    return next(iter(candidatos), "")
