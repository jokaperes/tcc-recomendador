# Lê um zip com LODs de semestres anteriores (PDF, XLSX, DOCX ou imagem) e gera dados/ofertas_historicas.json,
# com os períodos em que cada disciplina foi oferecida.

from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import zipfile
from collections import Counter, defaultdict
from pathlib import Path
from xml.etree import ElementTree

import pdfplumber
from openpyxl import load_workbook


ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from assistente.nomes import chave, normalizar


ROMANOS = {"i", "ii", "iii", "iv", "v", "vi", "vii", "viii", "ix", "x"}


def _nomes_ppc() -> dict[str, dict]:
    nomes: dict[str, dict] = {}
    for caminho in sorted((ROOT / "dados" / "ppcs").glob("*.json")):
        try:
            dados = json.loads(caminho.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        componentes = []
        for campo in ("disciplinas_obrigatorias", "optativas", "eletivas", "disciplinas"):
            valor = dados.get(campo) or []
            if isinstance(valor, list):
                componentes.extend(valor)
        for disciplina in componentes:
            if isinstance(disciplina, dict):
                nome = str(disciplina.get("nome") or "").strip()
            else:
                nome = str(disciplina or "").strip()
            identificador = chave(nome)
            if len(identificador) >= 6:
                registro = nomes.setdefault(identificador, {"nome": nome, "variantes": set()})
                registro["variantes"].add(normalizar(nome))
    return nomes


def _texto_xlsx(bruto: bytes) -> str:
    planilha = load_workbook(io.BytesIO(bruto), data_only=True, read_only=True)
    linhas = []
    for aba in planilha.worksheets:
        for linha in aba.iter_rows(values_only=True):
            valores = [str(celula) for celula in linha if celula is not None]
            if valores:
                linhas.append(" ".join(valores))
    return "\n".join(linhas)


def _texto_pdf(bruto: bytes) -> str:
    with pdfplumber.open(io.BytesIO(bruto)) as pdf:
        return "\n".join(pagina.extract_text() or "" for pagina in pdf.pages)


def _texto_docx(bruto: bytes) -> str:
    with zipfile.ZipFile(io.BytesIO(bruto)) as documento:
        xml = documento.read("word/document.xml")
    raiz = ElementTree.fromstring(xml)
    linhas = []
    for paragrafo in raiz.iter("{http://schemas.openxmlformats.org/wordprocessingml/2006/main}p"):
        partes = []
        for trecho in paragrafo.iter("{http://schemas.openxmlformats.org/wordprocessingml/2006/main}t"):
            if trecho.text:
                partes.append(trecho.text)
        if partes:
            linhas.append(" ".join(partes))
    return "\n".join(linhas)


# OCR de LOD em imagem com scripts/ocr_vision.swift (só no macOS).
def _texto_imagem(bruto: bytes, extensao: str) -> str:
    helper = ROOT / "scripts" / "ocr_vision.swift"
    with tempfile.NamedTemporaryFile(suffix=extensao) as arquivo:
        arquivo.write(bruto)
        arquivo.flush()
        ambiente = dict(os.environ)
        ambiente["CLANG_MODULE_CACHE_PATH"] = "/tmp/clang-module-cache"
        ambiente["SWIFT_MODULECACHE_PATH"] = "/tmp/swift-module-cache"
        resultado = subprocess.run(
            ["swift", str(helper), arquivo.name],
            check=True,
            capture_output=True,
            text=True,
            timeout=180,
            env=ambiente,
        )
    return resultado.stdout


def _periodos(nome: str, texto: str) -> set[str]:
    amostra = nome + "\n" + texto[:8000]
    encontrados = {
        f"{ano}-{semestre}"
        for ano, semestre in re.findall(
            r"(?<!\d)(20\d{2})\s*[./_-]\s*([12])(?!\d)", amostra
        )
    }
    for semestre, ano in re.findall(
        r"(?<!\d)([12])\s*[º°oª]?\s*(?:semestre(?:\s+letivo)?(?:\s+de)?\s*)?(20\d{2})(?!\d)",
        amostra,
        re.IGNORECASE,
    ):
        encontrados.add(f"{ano}-{semestre}")
    for ano, semestre in re.findall(
        r"(?<!\d)(20\d{2})\s*(?:[-./]\s*)?([12])\s*[º°oª]?\s*semestre",
        amostra,
        re.IGNORECASE,
    ):
        encontrados.add(f"{ano}-{semestre}")
    return encontrados


def _contem(texto: str, nome: str) -> bool:
    padrao = re.compile(rf"(?<![a-z0-9]){re.escape(nome)}(?![a-z0-9])")
    ultimo = nome.rsplit(" ", 1)[-1]
    for achado in padrao.finditer(texto):
        if ultimo in ROMANOS or ultimo.isdigit():
            return True
        cauda = texto[achado.end():].lstrip().split(" ", 1)[0]
        if cauda not in ROMANOS:
            return True
    return False


EXTENSOES = {".pdf", ".xlsx", ".xlsm", ".docx", ".jpg", ".jpeg", ".png"}


def _documentos(origem: Path):
    if origem.is_dir():
        for arquivo in sorted(origem.rglob("*")):
            if arquivo.is_file() and arquivo.suffix.lower() in EXTENSOES:
                yield arquivo.relative_to(origem).as_posix(), arquivo.read_bytes()
        return
    with zipfile.ZipFile(origem) as pacote:
        for membro in pacote.infolist():
            if Path(membro.filename).suffix.lower() in EXTENSOES:
                yield membro.filename, pacote.read(membro)


# Monta o índice de períodos e arquivos de cada disciplina.
def construir(zip_path: Path) -> dict:
    nomes = _nomes_ppc()
    periodos_por_disciplina: dict[str, set[str]] = defaultdict(set)
    fontes_por_disciplina: dict[str, dict[str, set[str]]] = defaultdict(lambda: defaultdict(set))
    hashes = set()
    documentos_lidos = 0
    documentos_com_periodo = 0
    documentos_por_periodo: dict[str, set[str]] = defaultdict(set)
    formatos: Counter[str] = Counter()

    for caminho, bruto in _documentos(zip_path):
        extensao = Path(caminho).suffix.lower()
        digest = hashlib.sha256(bruto).hexdigest()
        if digest in hashes:
            continue
        hashes.add(digest)
        try:
            if extensao == ".pdf":
                texto = _texto_pdf(bruto)
            elif extensao in {".xlsx", ".xlsm"}:
                texto = _texto_xlsx(bruto)
            elif extensao == ".docx":
                texto = _texto_docx(bruto)
            else:
                texto = _texto_imagem(bruto, extensao)
        except Exception:
            continue
        documentos_lidos += 1
        formatos[extensao] += 1
        periodos = _periodos(caminho, texto)
        if len(periodos) != 1:
            continue
        documentos_com_periodo += 1
        periodo = next(iter(periodos))
        documentos_por_periodo[periodo].add(caminho)
        texto_normalizado = normalizar(texto)
        for identificador, cadastro in nomes.items():
            if not any(_contem(texto_normalizado, variante) for variante in cadastro["variantes"]):
                continue
            periodos_por_disciplina[identificador].add(periodo)
            fontes_por_disciplina[identificador][periodo].add(caminho)

    disciplinas = {}
    for identificador in sorted(periodos_por_disciplina):
        disciplinas[identificador] = {
            "nome": nomes[identificador]["nome"],
            "periodos": sorted(periodos_por_disciplina[identificador]),
            "fontes": {
                periodo: sorted(fontes)
                for periodo, fontes in sorted(fontes_por_disciplina[identificador].items())
            },
        }
    return {
        "meta": {
            "origem": zip_path.name,
            "documentos_lidos": documentos_lidos,
            "documentos_com_periodo_unico": documentos_com_periodo,
            "formatos_lidos": dict(sorted(formatos.items())),
            "periodos_observados": sorted(documentos_por_periodo, key=lambda valor: (int(valor[:4]), int(valor[-1]))),
            "documentos_por_periodo": {
                periodo: len(documentos_por_periodo[periodo])
                for periodo in sorted(documentos_por_periodo, key=lambda valor: (int(valor[:4]), int(valor[-1])))
            },
            "disciplinas_identificadas": len(disciplinas),
            "metodo": "Correspondência nominal com disciplinas dos PPCs; sem substituições inferidas.",
        },
        "disciplinas": disciplinas,
    }


# Uso: python scripts/indexar_ofertas_historicas.py arquivo.zip [--saida caminho]
def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("zip_path", type=Path)
    parser.add_argument(
        "--saida",
        type=Path,
        default=ROOT / "dados" / "ofertas_historicas.json",
    )
    args = parser.parse_args()
    indice = construir(args.zip_path)
    args.saida.write_text(
        json.dumps(indice, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(json.dumps(indice["meta"], ensure_ascii=False))


if __name__ == "__main__":
    main()
