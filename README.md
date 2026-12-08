# Assistente de Matrícula: recomendação de disciplinas na UFGD

Código da aplicação web desenvolvida no Trabalho de Conclusão de Curso de Engenharia de Computação da UFGD (FACET), versão defendida em 25/11/2026.

- Autor: Joaquim Peres de Souza Neto
- Orientador: Prof. Rodrigo Porfírio da Silva Sacchi
- Site: https://recomendador.jokaperes.com/

O estudante envia o histórico do SIGECAD (PDF) e, se quiser, a lista de oferta de disciplinas (LOD) do semestre. O site identifica o PPC do aluno, confere pré-requisitos, cargas, turnos e choques de horário e sugere disciplinas para a matrícula.

São quatro versões:

- **V1**: seleção algorítmica local, sem IA.
- **V2**: IA com instruções mínimas.
- **V3**: IA com instruções estruturadas.
- **V4**: IA com instruções estruturadas e composição local da grade.

Nas versões com IA, o modelo só escolhe entre disciplinas já filtradas localmente, e a resposta passa de novo pelas conferências locais.

## Estrutura

- `app/`: site em FastAPI (rotas, termo de uso, segurança, páginas e JavaScript).
- `assistente/`: leitura dos arquivos, PPCs, validação, recomendação e chamada à IA.
- `dados/`: PPCs estruturados em JSON, ofertas guardadas, cursos afins e índices de ofertas anteriores.
- `scripts/`: ferramentas usadas para preparar os dados (publicar ofertas, indexar LODs antigas, conferir PPCs).

Os PDFs originais dos PPCs e as versões em Markdown usadas na conferência não estão neste repositório.

## Como rodar

Com Python 3.13:

```
python -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Depois, abra http://127.0.0.1:8000. A V1 funciona sem configuração.

Para as versões V2 a V4, defina as variáveis de ambiente antes de iniciar (veja `.env.example`):

- `OPENROUTER_API_KEY`: chave do OpenRouter.
- `OPENROUTER_MODEL`: precisa ser `deepseek/deepseek-v4.1-flash-1017`.
- `TCC_ALLOWED_HOSTS`: domínios públicos aceitos, separados por vírgula (localmente pode ficar vazio).

O código não lê o arquivo `.env` sozinho. Nas versões V2 a V4, um resumo acadêmico do histórico é enviado ao OpenRouter depois da autorização do estudante.
