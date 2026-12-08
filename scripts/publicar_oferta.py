# Publica uma LOD no site: lê o arquivo com os leitores do site, grava em dados/ofertas_publicadas
# e atualiza o catálogo.

from __future__ import annotations

import argparse
import datetime
import hashlib
import json
import re
import sys
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ))

from assistente.leitura_arquivos import identificar_periodo_lod, tentar_lod
from assistente.nomes import chave
from assistente.ofertas_publicadas import CATALOGO, PASTA
from assistente.ppc import nucleo_curso


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Guarda no site a oferta de um curso, lida localmente, para dispensar o envio da LOD.",
        epilog='Exemplo: .venv/bin/python scripts/publicar_oferta.py ARQUIVO --curso "Engenharia de Computação" '
               '--sigla EC --codigo 0712 --coletada 2026-09-10 --fonte "Coordenação de EC"',
    )
    parser.add_argument("arquivo", type=Path)
    parser.add_argument("--curso", required=True, help="Nome do curso, como no histórico")
    parser.add_argument("--sigla", required=True, help="Sigla curta exibida no formulário, por exemplo EC")
    parser.add_argument("--codigo", default="", help="Código do curso no SIGECAD, por exemplo 0712")
    parser.add_argument("--coletada", required=True, help="Data em que a oferta foi obtida (AAAA-MM-DD)")
    parser.add_argument("--fonte", required=True, help="Origem do arquivo, por exemplo Coordenação de EC")
    parser.add_argument("--periodo", default="", help="Semestre (AAAA-N), se o arquivo não o informar")
    parser.add_argument("--original", type=Path, help="Arquivo de origem, quando o publicado é uma transcrição dele")
    parser.add_argument("--so-outros-cursos", action="store_true",
                        help="Oferta parcial: só entra para quem marca outros cursos, nunca como a LOD de um curso")
    args = parser.parse_args()

    datetime.date.fromisoformat(args.coletada)
    lod = tentar_lod(args.arquivo)
    periodo = identificar_periodo_lod(args.arquivo, args.periodo or lod.periodo, args.arquivo.name)
    if not re.fullmatch(r"20\d{2}-[12]", periodo or ""):
        print("Não identifiquei o semestre. Use --periodo AAAA-N.", file=sys.stderr)
        return 1
    for oferta in lod.ofertas:
        if not oferta.curso or nucleo_curso(oferta.curso) == nucleo_curso(args.curso):
            oferta.curso = args.curso
        oferta.fonte = ""
        oferta.observacao = None
    dados = lod.model_dump(mode="json", exclude={"turnos", "incluir_outros_cursos", "fontes"})
    dados.update(curso=args.curso, periodo=periodo)

    PASTA.mkdir(parents=True, exist_ok=True)
    identificador = f"{re.sub(r'[^a-z0-9]+', '-', chave(args.sigla)).strip('-')}-{periodo}"
    destino = PASTA / f"{identificador}.json"
    conteudo = json.dumps(dados, ensure_ascii=False, indent=1).encode("utf-8")
    destino.write_bytes(conteudo)

    entradas = json.loads(CATALOGO.read_text(encoding="utf-8")).get("ofertas", []) if CATALOGO.is_file() else []
    entradas = [e for e in entradas if e.get("id") != identificador]
    entradas.append({
        "id": identificador,
        "curso": args.curso,
        "sigla": args.sigla,
        "codigo_curso": args.codigo or None,
        "periodo": periodo,
        "arquivo": destino.name,
        "sha256": hashlib.sha256(conteudo).hexdigest(),
        "fonte": args.fonte,
        "arquivo_original": (args.original or args.arquivo).name,
        "sha256_original": hashlib.sha256((args.original or args.arquivo).read_bytes()).hexdigest(),
        "coletada_em": args.coletada,
        "publicada_em": datetime.date.today().isoformat(),
        "turmas": len(lod.ofertas),
        **({"so_outros_cursos": True} if args.so_outros_cursos else {}),
    })
    entradas.sort(key=lambda e: (e["sigla"], e["periodo"]))
    CATALOGO.write_text(json.dumps({"ofertas": entradas}, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")

    sem_horario = [o for o in lod.ofertas if not o.horarios]
    print(f"{args.sigla} {periodo}: {len(lod.ofertas)} turmas, {len(sem_horario)} sem horário -> {destino.relative_to(RAIZ)}")
    dias = ["seg", "ter", "qua", "qui", "sex", "sáb", "dom"]
    for oferta in lod.ofertas:
        horarios = ", ".join(f"{dias[h.dia]} {h.inicio}-{h.fim}" for h in oferta.horarios) or "sem horário"
        print(f"  {oferta.codigo or '-':>12}  {oferta.nome[:60]:60}  {oferta.turma or '-':>4}  {horarios}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
