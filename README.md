# RAG_14_CFR_Part_25

RAG regulatorio para certificacao de aeronaves de categoria transporte (14 CFR Part 25):
regulamento e historico de emendas, NPRMs, Special Conditions, ELOS, Exemptions, Advisory Circulars e AIR Policies.
Fonte: FAA Dynamic Regulatory System (DRS). Dados publicos.

## Estrutura

```
src/
  ingestion/    download DRS/FAA, OCR, normalizacao
  chunking/     segmentacao por secao/paragrafo
  embeddings/   geracao/configuracao de embeddings
  vectordb/     Elasticsearch (indices, mapping, bulk)
  retrieval/    busca hibrida BM25 + semantica
  llm/          geracao de artigos (Claude API) + templates/
  api/          portal FastAPI
utils/          config (config.yaml + .env), paths, logging
tests/
scripts/        utilitarios PowerShell
data/part25/    corpus (PDFs fora do Git)
output/artigos/ artigos HTML gerados
```

## Setup

```powershell
py -3 -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
copy .env.example .env      # preencher as keys
pytest -q
python -m src.vectordb.es_client   # testa conexao Elasticsearch
```

Scripts rodam a partir da raiz: `python -m src.llm.gerar_artigo ...`

## Corpus (Camada 1)

| Tipo | Docs |
|---|---:|
| FAR Part 25 sections | 1.247 |
| NPRMs | 181 |
| Special Conditions | 943 |
| ELOS | 1.456 |
| Exemptions | 918 |
| Advisory Circulars | 411 |
| AIR Policies | 225 |

## Roadmap

- Fase 1: Elasticsearch + agentes RAG + portal
- Fase 2: TCDS + RAB, modo especifico por aeronave
