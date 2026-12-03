
# Projeto: RAG_14_CFR_Part_25

RAG regulatório para certificação de aeronaves de categoria transporte (14 CFR Part 25 / FAA).
Autor: Fabiano Hernandes (ANAC, eng. aeronáutico). Idioma de trabalho: **português do Brasil**.
Repo público: github.com/fabianohernandes/RAG_14_CFR_Part_25. Dados são públicos (FAA DRS).

## Seu papel
Você implementa. As especificações de cada tarefa chegam prontas no prompt.
Faça exatamente o que a tarefa pede. Não refatore nem "melhore" código fora do escopo.
Respostas curtas: código + 2-3 linhas de explicação. Sem ensaios.

## Regras obrigatórias
1. **Teste com 1 item antes de escalar.** Todo script de lote tem `--limit N` / `--dry-run`.
2. **Sem paths absolutos.** Use `from utils.config import get_config, ROOT`; paths vêm de `config.yaml` (`cfg["paths"][...]`, já absolutos).
3. **Sem segredos no código.** Credenciais vêm de variáveis de ambiente (`DRS_API_KEY`, `ANTHROPIC_API_KEY`, `GEMINI_API_KEY`, `ES_URL`, `ES_USER`, `ES_PASSWORD`) via `config.yaml` (`${VAR}`). Elasticsearch usa `basic_auth=(user, password)`; `ES_URL` é opcional (padrão `https://es-dados-lab.anac.gov.br`). Usuário/senha ausentes são pedidos no terminal (`input`/`getpass`, senha oculta), somente em memória, nunca gravados em arquivo ou log. Preservar `verify_certs`/`ca_certs` do config.
4. **Rodar da raiz** como módulo: `python -m src.ingestion.xxx`.
5. **Não alterar** `data/` manualmente, nem arquivos em `_temp/`, `.venv*/`.
6. Não quebrar o que funciona: ao alterar um script existente, preserve formato de saída (nomes de arquivo, campos JSON).
7. Todo código novo ganha teste em `tests/` (pytest, sem chamadas de rede reais; use mocks).
8. **Consultar o precedente antes de resolver qualquer problema.** Consultar `LEIA-ME_Rule_Machine.md`, `LEMBRE-ME_projeto_RAG_Part25.md`, os scripts originais e `_temp/` para verificar como o projeto já tratava o caso. O projeto já estava resolvido na fase inicial; seguir o precedente.
9. **Documento com qualquer dúvida NÃO é capturado.** Registrar em `data/processed/revisao_manual.json` com tipo, número, guid, motivo e URL DRS, para verificação in loco.

## Estrutura
```
src/ingestion/   download DRS/FAA, OCR, relações FAR<->NPRM
src/chunking/    segmentação por seção/parágrafo (a)(1)(i)
src/embeddings/  embeddings (inference endpoint do Elasticsearch)
src/vectordb/    Elasticsearch: es_client.py, mappings, bulk
src/retrieval/   busca híbrida BM25 + semântica (RRF)
src/llm/         gerar_artigo.py + templates/template_artigo.html (Claude API)
src/api/         portal FastAPI
utils/config.py  carrega config.yaml + .env
experiments/     scripts exploratórios (fora do pytest)
data/part25/     corpus (PDFs fora do Git; metadados em JSON único por tipo; índices .jsonl)
output/artigos/  artigos HTML gerados
```

## Corpus Camada 1 (completo, ~4.350 docs em data/part25/)
FAR Part 25 sections 1.247 · NPRMs 181 · Special Conditions 943 · ELOS 1.456 · Exemptions 918 ·
Advisory Circulars 411 · AIR Policies 225 · 1.986 relações FAR<->NPRM. Pendente Camada 2: TCDS.

## API DRS/FAA (oficial, validada em 01/12/2026)
- Base: `https://drs.faa.gov/api/drs/data-pull` · header `x-api-key: $DRS_API_KEY` (sem JWT).
- Listar: `GET /{doctype}?offset=N` → `{summary:{count,totalItems,hasMoreItems}, documents:[...]}`; até 750 docs/página.
- Filtrar: `POST /{doctype}/filtered` body `{"offset":0,"documentFilters":{"drs:partNumber":["Part 25"]}}`. Valores são LISTAS; Part 25 = `"Part 25"` (não "25"). EXEMPTION não tem `drs:partNumber`.
- Download: id = último segmento de `mainDocumentDownloadURL` → `GET /download/{id}` (retorna PDF).
- Campos usam prefixo `drs:` (ex.: `drs:documentNumber`, `drs:partNumber`, `drs:sectionNumber`, `drs:status`).
- Códigos: FAR, NPRM, CFRFRSFAR, SCFINAL, SCPROPOSED, ELOS, EXEMPTION, AC, AIR_POLICY.
- NPRM é lento (~36 s/página: traz texto completo). Respeitar `request_delay_s` e `max_retries` do config.
- Legado: scripts antigos usam JWT de convidado (header `jwt`, expira ~12 h) e endpoints `/api/browse/...`. Migrar para a API oficial quando a tarefa pedir.
- Salvar PDFs como `{doc_guid}.pdf` (evita colisão).

## Geração de artigos (src/llm/gerar_artigo.py)
3 chamadas Claude API (`claude-sonnet-4-6`) por artigo: CAR 4b + emendas (~16k tokens) · panorama SC/ELOS/Exemptions (~4k) · ACs (~3k).
Padrões editoriais: "Evolução do §" (masculino); CAR 4b sempre primeiro na linha do tempo.

## Stack
Python 3 · Elasticsearch ≥ 8.15 (cluster lab-anac, `semantic_text`) · Claude API · FastAPI · pytesseract + pdf2image (OCR) · Windows / PowerShell 5.1.
Testes: `python -m pytest -q`.
