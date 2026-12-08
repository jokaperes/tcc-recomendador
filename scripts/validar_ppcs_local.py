# Confere os JSON dos PPCs com os PDFs e o Markdown de origem e gera relatorios/ppcs_validacao.md.
# Precisa das pastas dados/PPCS e dados/markdown-ppcs, que não estão neste repositório.

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import unicodedata
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from assistente.ppc import parse_periodo, recarregar_catalogo, selecionar_ppc

DIRETORIO_JSON = ROOT / "dados" / "ppcs"
DIRETORIO_PPCS = ROOT.parent / "dados" / "PPCS"
DIRETORIO_MARKDOWN = ROOT.parent / "dados" / "markdown-ppcs"
RELATORIO = ROOT / "relatorios" / "ppcs_validacao.md"
INVENTARIO_CONVERSOES = DIRETORIO_MARKDOWN / "inventario-conversoes.json"


def markdowns_inventariados() -> dict[str, Path]:
    if not INVENTARIO_CONVERSOES.is_file():
        return {}
    raiz = DIRETORIO_MARKDOWN.parents[1]
    return {
        Path(entrada["pdf"]).name: raiz / entrada["markdown"]
        for entrada in json.loads(INVENTARIO_CONVERSOES.read_text(encoding="utf-8"))
        if entrada.get("status") == "ok" and entrada.get("markdown")
    }


MARKDOWNS = markdowns_inventariados()


def chave(texto: object) -> str:
    valor = unicodedata.normalize("NFKD", str(texto or ""))
    valor = valor.encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", " ", valor).strip()


def inteiro(valor: object) -> int:
    try:
        return int(valor or 0)
    except (TypeError, ValueError):
        return 0


@dataclass
class Achado:
    severidade: str
    codigo: str
    detalhe: str


@dataclass
class ResultadoArquivo:
    json: str
    origem: str = ""
    curso: str = ""
    versao: str = ""
    disciplinas: int = 0
    achados: list[Achado] = field(default_factory=list)

    def adicionar(self, severidade: str, codigo: str, detalhe: str) -> None:
        self.achados.append(Achado(severidade, codigo, detalhe))


def carga_flexivel(dados: dict) -> int:
    resumo = dados.get("resumo_carga_horaria") or {}
    regras = dados.get("regras") or {}
    total = 0
    for nome, campo in (
        ("optativas", "optativas"),
        ("eletivas", "eletivas"),
        ("eixo_universidade", "eixo_comum_universidade"),
    ):
        regra = regras.get(nome) or {}
        if isinstance(regra, dict) and "ch_exigida" in regra:
            valor = regra.get("ch_exigida")
        elif isinstance(regra, dict) and "ch_total_exigida" in regra:
            valor = regra.get("ch_total_exigida")
        else:
            valor = resumo.get(campo)
        total += inteiro(valor)
    return total


def combinacao_cargas(alvo: int, cargas: list[tuple[str, int]]) -> list[str] | None:
    estados: dict[int, list[str]] = {0: []}
    for rotulo, valor in cargas:
        if valor <= 0:
            continue
        novos = dict(estados)
        for soma, rotulos in estados.items():
            candidato = soma + valor
            if candidato <= alvo and candidato not in novos:
                novos[candidato] = [*rotulos, rotulo]
        estados = novos
    return estados.get(alvo)


# Confere um JSON de PPC: campos, cargas, disciplinas repetidas, vigência e divergências da fonte.
def auditar_arquivo(caminho: Path, nomes_pdf: set[str]) -> ResultadoArquivo:
    resultado = ResultadoArquivo(json=caminho.name)
    try:
        dados = json.loads(caminho.read_text(encoding="utf-8"))
    except Exception as exc:
        resultado.adicionar("erro", "json_invalido", str(exc))
        return resultado

    meta = dados.get("_meta") or {}
    origem = Path(str(meta.get("arquivo_origem") or ""))
    resultado.origem = origem.name
    resultado.curso = str(dados.get("curso") or "")
    ppc = dados.get("ppc") or {}
    resultado.versao = str(ppc.get("versao") or "")

    if not origem.name or origem.name not in nomes_pdf:
        resultado.adicionar("erro", "origem_ausente", origem.name or "sem arquivo_origem")
    markdown = DIRETORIO_MARKDOWN / f"{origem.stem}.md"
    if not markdown.is_file():
        markdown = MARKDOWNS.get(origem.name, markdown)
    if not markdown.is_file() or markdown.stat().st_size == 0:
        resultado.adicionar("erro", "markdown_ausente", markdown.name)

    for campo in ("curso", "unidade", "ppc", "carga_horaria_total", "regras", "disciplinas_obrigatorias"):
        if campo not in dados:
            resultado.adicionar("erro", "campo_ausente", campo)

    if not resultado.curso.strip():
        resultado.adicionar("erro", "curso_vazio", "campo curso vazio")
    if not str(dados.get("grau") or "").strip():
        resultado.adicionar("erro", "grau_ausente", "campo grau vazio")
    if not str(dados.get("modalidade") or "").strip():
        resultado.adicionar("erro", "modalidade_ausente", "campo modalidade vazio")
    if not resultado.versao.strip():
        resultado.adicionar("erro", "versao_vazia", "campo ppc.versao vazio")
    if not ppc.get("vigencia_ingresso_min") and not ppc.get("aplica_a_todos_os_ingressos"):
        resultado.adicionar("erro", "vigencia_min_ausente", "vigencia_ingresso_min ausente")

    disciplinas = dados.get("disciplinas_obrigatorias") or []
    resultado.disciplinas = len(disciplinas)
    if len(disciplinas) < 6:
        resultado.adicionar("erro", "matriz_curta", f"somente {len(disciplinas)} componentes")

    nomes = [chave(item.get("nome")) for item in disciplinas if isinstance(item, dict)]
    conjunto = set(nomes)
    repetidos = Counter(nomes)
    for nome, quantidade in repetidos.items():
        if not nome or quantidade < 2:
            continue
        itens = [item for item in disciplinas if chave(item.get("nome")) == nome]
        if not all(
            item.get("slot_optativa")
            or item.get("slot_eletiva")
            or item.get("slot_eixo_universidade")
            for item in itens
        ):
            resultado.adicionar("erro", "disciplina_duplicada", f"{nome}: {quantidade} ocorrências")

    soma = 0
    soma_com_slots = 0
    semestralizacao = (
        meta.get("semestralizacao", {})
        if isinstance(meta.get("semestralizacao"), dict)
        else {}
    )
    matriz_sem_fluxo = semestralizacao.get("status") == "nao_informada_pela_fonte"
    sem_sugestao = {
        chave(nome) for nome in semestralizacao.get("componentes_sem_sugestao", [])
    }
    semestres_nao_justificados: list[str] = []
    for indice, item in enumerate(disciplinas):
        if not isinstance(item, dict) or not str(item.get("nome") or "").strip():
            resultado.adicionar("erro", "disciplina_invalida", f"índice {indice}")
            continue
        nome = str(item["nome"])
        ch = inteiro(item.get("ch_total"))
        semestre = inteiro(item.get("semestre_ideal"))
        slot = bool(
            item.get("slot_optativa")
            or item.get("slot_eletiva")
            or item.get("slot_eixo_universidade")
        )
        if ch <= 0 and not slot:
            resultado.adicionar("erro", "ch_invalida", f"{nome}: {item.get('ch_total')}")
        if semestre < 0 or semestre > 20:
            resultado.adicionar("erro", "semestre_invalido", f"{nome}: {semestre}")
        if semestre == 0 and not matriz_sem_fluxo and chave(nome) not in sem_sugestao:
            semestres_nao_justificados.append(nome)
        soma_com_slots += ch
        if not slot:
            soma += ch
        prerequisitos = item.get("pre_requisitos") or []
        if isinstance(prerequisitos, str):
            prerequisitos = [prerequisitos]
        for prerequisito in prerequisitos:
            if chave(prerequisito) not in conjunto:
                resultado.adicionar(
                    "erro",
                    "prerequisito_orfao",
                    f"{nome} <- {prerequisito}",
                )

    if semestres_nao_justificados:
        resultado.adicionar(
            "aviso",
            "semestre_ausente",
            f"{len(semestres_nao_justificados)} componente(s): "
            + "; ".join(semestres_nao_justificados[:6]),
        )
    if matriz_sem_fluxo:
        if not disciplinas or any(inteiro(item.get("semestre_ideal")) for item in disciplinas):
            resultado.adicionar(
                "erro",
                "declaracao_semestralizacao_incoerente",
                "_meta declara matriz sem fluxo, mas há semestres preenchidos",
            )
        else:
            resultado.adicionar(
                "aviso",
                "semestralizacao_nao_fornecida_pela_fonte",
                str(semestralizacao.get("evidencia") or "a fonte não associa componentes a semestres"),
            )

    resumo = dados.get("resumo_carga_horaria") or {}
    totais = dados.get("carga_horaria_total") or {}
    unidade_carga = str(dados.get("unidade_carga_componentes") or "horas_aula")
    campo_total = "horas_relogio" if unidade_carga == "horas_relogio" else "horas_aula"
    total = inteiro(totais.get(campo_total) or totais.get("horas_aula") or resumo.get("total"))
    if total <= 0:
        resultado.adicionar("erro", "ch_total_invalida", str(total))
    diferenca = total - soma
    flexivel = carga_flexivel(dados)
    cargas_fora_matriz = [("carga flexível", flexivel)]
    for rotulo, campo in (
        ("atividades complementares", "atividades_complementares"),
        ("estágio supervisionado", "estagio_supervisionado"),
        ("TCC", "tcc"),
        ("extensão", "extensao"),
    ):
        cargas_fora_matriz.append((rotulo, inteiro(resumo.get(campo))))
    combinacao = combinacao_cargas(diferenca, cargas_fora_matriz) if diferenca >= 0 else None
    divergencias = meta.get("divergencias_fonte") or []
    diferencas_declaradas = {
        inteiro(item.get("diferenca_horas_aula"))
        for item in divergencias
        if isinstance(item, dict) and "diferenca_horas_aula" in item
    }
    diferenca_matriz = total - soma_com_slots
    divergencia_reportada = False
    if diferenca in diferencas_declaradas or diferenca_matriz in diferencas_declaradas:
        divergencia_reportada = True
        resultado.adicionar(
            "aviso",
            "divergencia_na_fonte",
            f"diferença de {diferenca_matriz} h explicitamente documentada em _meta.divergencias_fonte",
        )
    elif total > 0 and combinacao is None and total != soma_com_slots:
        resultado.adicionar(
            "erro",
            "soma_ch_incompativel",
            f"total={total}, soma_componentes_fixos={soma}, flexível={flexivel}, diferença={diferenca}",
        )
    elif combinacao is None and total == soma_com_slots and not divergencias:
        resultado.adicionar(
            "aviso",
            "resumo_ch_divergente",
            "a soma da matriz fecha o total, mas a distribuição do resumo não fecha os slots flexíveis",
        )
    elif combinacao and diferenca != flexivel:
        resultado.adicionar(
            "aviso",
            "carga_fora_matriz",
            f"{diferenca} h não estão em componentes nominados: {', '.join(combinacao)}",
        )
    if divergencias and not divergencia_reportada and not diferencas_declaradas:
        evidencias = [
            str(item.get("evidencia") or item.get("tipo"))
            for item in divergencias
            if isinstance(item, dict)
        ]
        resultado.adicionar(
            "aviso",
            "divergencia_na_fonte",
            "; ".join(evidencias),
        )

    regras = dados.get("regras") or {}
    integralizacao = regras.get("integralizacao_semestres") or {}
    minimo = inteiro(integralizacao.get("minimo")) if isinstance(integralizacao, dict) else 0
    maximo = inteiro(integralizacao.get("maximo")) if isinstance(integralizacao, dict) else 0
    if minimo <= 0 or maximo <= 0:
        resultado.adicionar("erro", "integralizacao_ausente", f"mínimo={minimo}, máximo={maximo}")
    elif minimo > maximo:
        resultado.adicionar("erro", "integralizacao_invertida", f"mínimo={minimo}, máximo={maximo}")

    origem_normalizada = chave(origem.stem)
    curso_normalizado = chave(f"{resultado.curso} {dados.get('grau', '')}")
    for grau in ("bacharelado", "licenciatura"):
        if grau in origem_normalizada and grau not in curso_normalizado:
            resultado.adicionar("erro", "grau_ausente", f"origem indica {grau}; curso={resultado.curso}")

    return resultado


# Procura vigências invertidas no catálogo.
def faixas_invalidas() -> list[Achado]:
    achados: list[Achado] = []
    for ppc in recarregar_catalogo():
        inicio = parse_periodo(ppc.vigencia_ingresso_min)
        fim = parse_periodo(ppc.vigencia_ingresso_max)
        if inicio and fim and inicio > fim:
            achados.append(
                Achado(
                    "erro",
                    "faixa_vigencia_invertida",
                    f"{ppc.arquivo}: {ppc.vigencia_ingresso_min}..{ppc.vigencia_ingresso_max}",
                )
            )
        if not inicio:
            continue
        escolhido = selecionar_ppc(ppc.curso, inicio[0], inicio[1], ppc.unidade)
        if escolhido.arquivo != ppc.arquivo:
            achados.append(
                Achado(
                    "erro",
                    "selecao_ambigua",
                    f"{ppc.arquivo} seleciona {escolhido.arquivo} no início da própria vigência",
                )
            )
    return achados


def contar(severidade: str, resultados: list[ResultadoArquivo], globais: list[Achado]) -> int:
    return sum(a.severidade == severidade for a in [*globais, *(a for r in resultados for a in r.achados)])


# Escreve o relatório em Markdown.
def gerar_relatorio(resultados: list[ResultadoArquivo], globais: list[Achado], cobertura: dict) -> None:
    linhas = [
        "# Validação local dos PPCs",
        "",
        f"- JSONs: {len(resultados)}",
        f"- Registros ativos no catálogo: {cobertura['catalogo_ativos']}",
        f"- PDFs coletados: {cobertura['pdfs']}",
        f"- Conteúdos PDF únicos: {cobertura['pdfs_unicos']}",
        f"- Matrizes adicionais em documentos com múltiplos percursos: {cobertura['matrizes_adicionais']}",
        f"- Disciplinas: {sum(r.disciplinas for r in resultados)}",
        f"- Erros: {contar('erro', resultados, globais)}",
        f"- Avisos: {contar('aviso', resultados, globais)}",
        "",
    ]
    if globais:
        linhas.extend(["## Achados globais", ""])
        for achado in globais:
            linhas.append(f"- **{achado.severidade.upper()} · {achado.codigo}:** {achado.detalhe}")
        linhas.append("")
    linhas.extend(["## Arquivos", ""])
    for resultado in resultados:
        if not resultado.achados:
            continue
        linhas.append(f"### {resultado.json}")
        linhas.append("")
        for achado in resultado.achados:
            linhas.append(f"- **{achado.severidade.upper()} · {achado.codigo}:** {achado.detalhe}")
        linhas.append("")
    RELATORIO.parent.mkdir(parents=True, exist_ok=True)
    RELATORIO.write_text("\n".join(linhas), encoding="utf-8")


# Roda a conferência. Com --rigoroso, termina com erro se houver erros.
def main() -> None:
    analisador = argparse.ArgumentParser()
    analisador.add_argument("--rigoroso", action="store_true")
    argumentos = analisador.parse_args()
    pdfs = list(DIRETORIO_PPCS.rglob("*.pdf"))
    caminhos_json = sorted(DIRETORIO_JSON.glob("*.json"))
    resultados = [auditar_arquivo(path, {p.name for p in pdfs}) for path in caminhos_json]
    globais = faixas_invalidas()
    hashes: dict[str, list[str]] = {}
    hash_por_nome: dict[str, str] = {}
    for pdf in pdfs:
        digest = hashlib.sha256(pdf.read_bytes()).hexdigest()
        hashes.setdefault(digest, []).append(str(pdf))
        hash_por_nome[pdf.name] = digest
    origens = {resultado.origem for resultado in resultados if resultado.origem}
    fontes_sem_json = sorted(pdf.name for pdf in pdfs if pdf.name not in origens)
    if fontes_sem_json:
        globais.append(
            Achado("erro", "fonte_sem_json", "; ".join(fontes_sem_json))
        )
    catalogo_ativos = 0
    fontes_ativas = set()
    for caminho, resultado in zip(caminhos_json, resultados):
        dados = json.loads(caminho.read_text(encoding="utf-8"))
        meta = dados.get("_meta") or {}
        if meta.get("catalogo_ativo", True):
            catalogo_ativos += 1
            fontes_ativas.add(hash_por_nome.get(resultado.origem, resultado.origem))
    cobertura = {
        "pdfs": len(pdfs),
        "pdfs_unicos": len(hashes),
        "catalogo_ativos": catalogo_ativos,
        "matrizes_adicionais": max(0, catalogo_ativos - len(fontes_ativas)),
    }
    gerar_relatorio(resultados, globais, cobertura)
    erros = contar("erro", resultados, globais)
    print(f"{len(resultados)} JSONs, {erros} erros, {contar('aviso', resultados, globais)} avisos")
    print(RELATORIO)
    if argumentos.rigoroso and erros:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
