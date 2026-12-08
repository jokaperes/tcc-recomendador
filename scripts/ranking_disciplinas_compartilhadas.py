# Gera dados/disciplinas_compartilhadas.json: quais disciplinas aparecem em mais de um PPC.

from __future__ import annotations

import json
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from assistente.nomes import chave
from assistente.ppc import nucleo_curso

CAMPOS = {
    "disciplinas_obrigatorias": "obrigatoria",
    "optativas": "optativa",
    "eletivas": "eletiva",
    "disciplinas": "disciplina",
}
GENERICOS = (
    r"^(disciplina )?(optativa|eletiva)( [ivxlcdm]+| \d+)?$",
    r"^atividades? complementares",
    r"^atividades? de extensao",
    r"^estagio( curricular)?( supervisionado)?",
    r"^trabalho de conclusao de curso",
    r"^trabalho de graduacao",
    r"^eixo tematico de formacao comum",
    r"^extensao( |$)",
)


# Conta em quantos cursos e PPCs cada componente aparece.
def construir() -> dict:
    ppcs: dict[tuple[str, str], dict] = {}
    arquivos_lidos = 0
    arquivos_invalidos = []
    for caminho in sorted((ROOT / "dados" / "ppcs").glob("*.json")):
        try:
            dados = json.loads(caminho.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            arquivos_invalidos.append(caminho.name)
            continue
        arquivos_lidos += 1
        curso = str(dados.get("curso") or "").strip() or caminho.stem
        curso_id = nucleo_curso(curso) or chave(curso)
        ppc = dados.get("ppc")
        anos = re.findall(r"20\d{2}", caminho.stem)
        versao = str(ppc["versao"]).strip() if isinstance(ppc, dict) and ppc.get("versao") else (anos[-1] if anos else caminho.stem)
        registro = ppcs.setdefault((curso_id, versao), {
            "curso": curso,
            "curso_id": curso_id,
            "versao": versao,
            "arquivos": set(),
            "componentes": defaultdict(lambda: {"nomes": Counter(), "categorias": set()}),
        })
        registro["arquivos"].add(caminho.name)
        for campo, categoria in CAMPOS.items():
            itens = dados.get(campo) or []
            for item in itens if isinstance(itens, list) else []:
                nome = str((item.get("nome") if isinstance(item, dict) else item) or "").strip()
                if len(chave(nome)) < 3:
                    continue
                componente = registro["componentes"][chave(nome)]
                componente["nomes"][nome] += 1
                componente["categorias"].add(categoria)

    disciplinas = defaultdict(lambda: {"nomes": Counter(), "ppcs": set(), "cursos": set(), "categorias": set(), "ocorrencias": []})
    for ppc_id, ppc in ppcs.items():
        for identificador, componente in ppc["componentes"].items():
            disciplina = disciplinas[identificador]
            disciplina["nomes"].update(componente["nomes"])
            disciplina["ppcs"].add(ppc_id)
            disciplina["cursos"].add(ppc["curso_id"])
            disciplina["categorias"].update(componente["categorias"])
            disciplina["ocorrencias"].append({
                "curso": ppc["curso"],
                "versao": ppc["versao"],
                "nome_no_ppc": componente["nomes"].most_common(1)[0][0],
                "categorias": sorted(componente["categorias"]),
                "arquivos": sorted(ppc["arquivos"]),
            })

    ranking = []
    for identificador, disciplina in disciplinas.items():
        if len(disciplina["ppcs"]) <= 1:
            continue
        nome = disciplina["nomes"].most_common(1)[0][0]
        ranking.append({
            "posicao": 0,
            "nome": nome,
            "chave": identificador,
            "cursos_distintos": len(disciplina["cursos"]),
            "ppcs_distintos": len(disciplina["ppcs"]),
            "componente_generico": any(re.search(padrao, chave(nome)) for padrao in GENERICOS),
            "categorias": sorted(disciplina["categorias"]),
            "ocorrencias": sorted(disciplina["ocorrencias"], key=lambda item: (chave(item["curso"]), item["versao"])),
        })
    ranking.sort(key=lambda item: (-item["cursos_distintos"], -item["ppcs_distintos"], chave(item["nome"])))
    for posicao, item in enumerate(ranking, 1):
        item["posicao"] = posicao
    regulares = [item for item in ranking if not item["componente_generico"]]
    for posicao, item in enumerate(regulares, 1):
        item["posicao_disciplinas_regulares"] = posicao
    return {
        "meta": {
            "arquivos_lidos": arquivos_lidos,
            "arquivos_invalidos": arquivos_invalidos,
            "ppcs_distintos": len(ppcs),
            "cursos_distintos": len({ppc[0] for ppc in ppcs}),
            "componentes_unicos": len(disciplinas),
            "componentes_em_mais_de_um_ppc": len(ranking),
            "disciplinas_regulares_em_mais_de_um_ppc": len(regulares),
            "criterio": "Mesmo nome normalizado por acentos, caixa, pontuação e espaços, com consolidação de abreviações explícitas de Cálculo, Física e Libras; contagem por curso e versão de PPC distintos.",
        },
        "ranking_disciplinas_regulares": regulares,
        "ranking_todos_componentes": ranking,
    }


if __name__ == "__main__":
    indice = construir()
    (ROOT / "dados" / "disciplinas_compartilhadas.json").write_text(json.dumps(indice, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(indice["meta"], ensure_ascii=False))
