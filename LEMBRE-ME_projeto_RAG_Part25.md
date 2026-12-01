# Rule Machine — LEMBRE-ME (documento de continuidade)
> Última atualização: 2026-06-25 — Genealogia CAM 4b→FAR fechada por fonte primária. Pronto para testes.

---

## AMBIENTE / CAMINHOS DO FABIANO (Windows)
- Projeto: `C:\DEV\Rule_Machine\` (venv `.venv`, PyCharm)
- **Tesseract OCR**: `C:\Program Files\Tesseract-OCR\tesseract.exe`
- **Poppler bin**: `C:\ProgramData\Release-26.02.0-0\poppler-26.02.0\Library\bin`
- API key DRS: variável de ambiente `DRS_API_KEY` (reiniciar PyCharm após trocar)
- Libs OCR: `pip install pdf2image pytesseract pillow pymupdf`

---

## OBJETIVO
RAG de certificação aeronáutica 14 CFR Part 25 (piloto ANAC). Base de conhecimento
estruturada em grafo: FAR (regras) + NPRM (propostas) + CAM 4b (pré-história) + relações
entre eles. Próximos: AC, Policies, SCFINAL, ELOS, acidentes.

---

## STATUS DAS CAMADAS

### ✅ FAR Part 25 — COMPLETO
- `far_sections.jsonl` — 1247 documentos (seções × emendas)
- `far_catalog.jsonl`, `far_relacoes.jsonl`, `far_part25_raw.json`
- Script: `download_part25_v2.py`

### ✅ NPRM — COMPLETO
- `nprm.jsonl` — 181 NPRMs do Part 25
- `nprm_dockets.jsonl` — 153 dockets
- Script: `test_84_21.py` (prototipou), depois script de bulk

### ✅ CAM 4b — COMPLETO E VALIDADO
**O que é:** Civil Aeronautics Manual 4b (setembro 1962) = manual de orientação da era CAR.
Contém regras + policies + interpretations. É a pré-história do Part 25.

**OCR:**
- PDF escaneado (imagem pura, 0 chars embutidos — confirmado via diagnóstico)
- Tesseract `--psm 3` (detecta colunas automaticamente) — vencedor do teste vs psm 4 e psm 6
- Scripts: `ocr_cam4b_v2.py` (--psm 3, retomável), `teste_psm.py`, `diag_pdf_camada.py`
- Fonte: `https://www.faasafety.gov/files/gslac/library/documents/2018/Oct/163828/Civil%20Aeronautics%20Manual%204b.pdf`

**Estrutura:**
- `cam4b_sections.jsonl` — **441 seções** (removidas 20 seções 4b.10-4b.19 = Part 21, fora do escopo Part 25)
- Campos: `_id`, `section`, `section_num`, `title`, `type`, `subpart`, `subpart_name`, `amendment`, `fr_citation`, `rule_text`, `has_text`, `source`, `doc_type`, `part`
- Distribuição: A(22) B(~100) C(45) D(~100) E(~85) F(~65) G(~24) | regulation=280, policy=160, interpretation=1
- Validação 4b.270 (ancestral da §25.571): texto bate palavra por palavra com o print da fonte ✅

**Arquivos em `data/car/`:** `CAM_4b.pdf`, `CAM_4b_ocr_v2.json`, `cam4b_sections.jsonl`,
`mapa_canonico_4b_para_25.json`

### ✅ CRUZAMENTO FAR↔NPRM↔CAM4b — COMPLETO
- `relacoes_far_nprm.jsonl` — 2233 arestas
  - `motivada_por`: 1031 casados | 3 ausentes
  - `no_processo`: 897 casados | 31 ausentes
  - `herda_de`: 1 override + 269 Final Rule oficial (zero inferência por título)
- Script: `build_relacoes.py` (re-executável, idempotente)

---

## MAPA CANÔNICO DE RECODIFICAÇÃO 4b→25 (CRÍTICO)

**Fonte:** Final Rule FR Doc. 64-13261 (publicada 12/28/64, N.E. Halaby, Administrador FAA).
É a DISTRIBUTION TABLE da recodificação oficial de Part 4b para Part 25.
Arquivo: `data/car/mapa_canonico_4b_para_25.json` (461 entradas)

**Lição aprendida:** o NPRM 64-28 (maio/1964) usa numeração PROVISÓRIA (ex: 4b.270→25.341).
A Final Rule (dez/1964) tem os números DEFINITIVOS (4b.270→25.571). São documentos
diferentes com numerações diferentes. Sempre usar a Final Rule para matches.

**Resultado do mapeamento (300 seções de regulation):**
- FINAL_RULE_OFICIAL: 269 (confiança máxima, zero inferência)
- NOT_A_RULE: 30 (confirmados pela Final Rule)
- OVERRIDE_MANUAL: 1 (4b.270→25.571, validado pelo Fabiano)

**Typo na tabela da Final Rule:** linha "4b.113 25.331" é typo de "4b.213 25.331" — corrigido no mapa.
**4b.10-4b.19:** transferidas para Part 21 (não Part 25) — removidas da base.
**4b.187:** não consta na Final Rule — marcada NOT_A_RULE.

**Genealogia da §25.571 confirmada:**
- `4b.270` (Amendment 4b-12, 1962) → `25.571@Initial` (1965, NPRM 64-28)
- Aresta no grafo: `25.571@Initial → herda_de → CAM4b:4b.270 [override_manual]`
- O fail-safe NÃO nasceu no Part 25 — já estava no CAR 4b, motivado pelo Comet (1953-54)

---

## CORREÇÕES DE DOMÍNIO DO FABIANO (permanentes)
1. **Fail-safe vem do CAR 4** (1938-45), motivado pelo Comet (1953-54). §25.571 HERDOU.
2. **Damage-tolerance nasce na USAF (~1970-71)**, acidente F-104. Civil adotou via Lusaka (1977). Amdt 25-45 RATIFICA.
3. **LOV nasce na Amdt 25-132 (2011)**, não na 25-148.
4. **Sem camada de acidentes, o agente inventa o "porquê histórico"** — diferença entre RAG confiável e "parece bom mas inventa".

---

## DESCOBERTA-CHAVE: API OFICIAL DO DRS
- **Seções FAR**: `GET /api/browse/documents/amendmentList` — público, sem auth
- **NPRMs**: `POST /api/browse/doctype/NPRM/documents/metadatas` — requer JWT guest (~12h de validade)
  - Header: `jwt: <token>`, `user: G`, `if-modified-since: 0`
  - Payload: todos os filtros explícitos (mesmo que null)
  - Paginação: `page` e `size` no payload (~22 páginas para 181 NPRMs do Part 25)
- JWT obtido via DevTools em `https://drs.faa.gov/browse/NPRM/doctypeDetails`
- Endpoint `/metadatas/filtered` dá 0 resultados — usar `/metadatas`

---

## ARQUIVOS DO PROJETO

**`C:\DEV\Rule_Machine\data\part25\`:**
far_sections.jsonl, far_catalog.jsonl, far_relacoes.jsonl, far_part25_raw.json,
nprm.jsonl, nprm_dockets.jsonl, nprm_raw.json, relacoes_far_nprm.jsonl, relacoes_relatorio.json

**`C:\DEV\Rule_Machine\data\car\`:**
CAM_4b.pdf, CAM_4b_ocr_v2.json, cam4b_sections.jsonl, mapa_canonico_4b_para_25.json

**Scripts na raiz:**
download_part25_v2.py, build_relacoes.py, ocr_cam4b_v2.py, teste_psm.py, diag_pdf_camada.py

---

## PRÓXIMOS PASSOS (em ordem)

### IMEDIATO
1. **Rodar `build_relacoes.py`** com os arquivos atualizados (cam4b_sections.jsonl v2 + mapa_canonico)
   para gerar o `relacoes_far_nprm.jsonl` definitivo com as arestas `herda_de` corretas.

2. **Testar a base** — planilha `teste_base_rag.xlsx` já pronta (10 perguntas).
   Fabiano vai pedir um requisito a um amigo (segunda opinião externa) antes de avaliar.
   Foco: validar se a genealogia (CAM4b→FAR) e o processo (FAR↔NPRM) respondem corretamente.

### SEQUÊNCIA PÓS-TESTE
3. **Advisory Circulars (AC)** — o elo "regra → como cumprir". Mesmo fluxo de captura via DRS.
4. **Policies / SCFINAL / SCPROPOSED** — orientações e special conditions.
5. **ELOS, Exemption, TCDS** — completar o escopo regulatório.
6. **Camada de investigação/acidentes** (NTSB/USAF/ARAC) — Comet, Aloha, F-104, Lusaka.
   MAIOR VALOR: sem ela o agente inventa o "porquê histórico".
7. **Rotina de atualização incremental** (append-only, sync_state.json).
8. **Indexação Elastic + agente**.

### DECISÕES JÁ TOMADAS (não reverter)
- CAM é regulação morta → captura única, fora da rotina mensal
- Atualização: append-only, comparar _id, só-novos
- Dois índices: documentos (por doctype) + relações (grafo transversal)
- Genealogia por fonte primária (Final Rule) — zero inferência por título
- 4b.10-4b.19 fora do escopo (Part 21)

---

## LIÇÃO METODOLÓGICA REGISTRADA
Quando existe tabela oficial de correspondência (como a DISTRIBUTION TABLE da Final Rule),
consultá-la PRIMEIRO — antes de qualquer matching por título ou inferência.
O NPRM 64-28 e a Final Rule 64-13261 são documentos diferentes com numerações diferentes.
A Final Rule tem os números definitivos. O NPRM tem a numeração provisória de 1964.

---

## ARQUITETURA DE CONTEÚDO (visão completa)

Estrutura do DRS/FAA mapeada por camada semântica:

### Camada 1 — Regra (o que É obrigatório)
| Doctype | Status | Descrição |
|---------|--------|-----------|
| Part 25 (FAR) | ✅ capturado | Regras vigentes + histórico de emendas |
| NPRM | ✅ capturado | Propostas que motivaram cada emenda |
| CAR 4b (CAM 4b) | ✅ capturado | Pré-história (ancestral do Part 25) |
| Exemptions | ❌ pendente | Dispensas individuais de requisitos |
| Special Conditions (SC) | ❌ pendente | Requisitos adicionais para tecnologias novas |
| Equivalent Levels of Safety (ELOS) | ❌ pendente | Cumprimento alternativo equivalente |

### Camada 2 — Meio de Cumprimento (MoC — COMO cumprir)
| Doctype | Status | Descrição |
|---------|--------|-----------|
| Advisory Circulars (AC) | ❌ próximo | Métodos aceitos pela FAA para cumprir cada seção |

### Camada 3 — Material orientativo diverso
| Doctype | Status | Descrição |
|---------|--------|-----------|
| Policies | ❌ pendente | Orientações internas da FAA |

### Camada 4 — Dados de certificação (amarrar com frota brasileira)
| Doctype | Status | Descrição |
|---------|--------|-----------|
| TCDS | ❌ pendente (pra depois) | Type Certificate Data Sheets — modelos aprovados |

### Relações entre camadas (grafo)
```
CAR 4b ──herda_de──▶ Part 25 @Initial
NPRM   ──motivou──▶ Part 25 @AmendX
SC     ──complementa──▶ Part 25 (tecnologia nova)
ELOS   ──equivale_a──▶ Part 25 §XX.XXX
AC     ──orienta──▶ Part 25 §XX.XXX (MoC)
Policy ──orienta──▶ Part 25 §XX.XXX
TCDS   ──certifica_com──▶ Part 25 + SC + ELOS aplicáveis
```

### Prioridade de captura (decidido)
1. ✅ Part 25 + NPRM + CAR 4b (feito)
2. 🔜 Advisory Circulars (próximo — MoC é o elo mais importante)
3. Special Conditions + ELOS (Camada 1 que falta — alta relevância)
4. Exemptions + Policies
5. TCDS (pra depois, quando for amarrar com frota ANAC)

### Decisão de armazenamento
- Volume atual (~41 MB texto): JSONL local — adequado, sem mudança
- Com ACs estimados (~70 MB adicionais): ainda JSONL local
- Migração para índice (Elasticsearch/OpenSearch): só quando for indexar embeddings para RAG
- Schema consistente entre todos os doctypes: garantido desde agora
  (_id, section, title, rule_text, source, doc_type, part)

---

## ESTRUTURA DE PASTAS (pós-limpeza, jan/2026)

```
C:\DEV\Rule_Machine\
├── .venv\                          # ambiente virtual (NÃO listar com tree /F)
├── .idea\                          # config PyCharm
├── data\
│   ├── part25\                     # far_sections, nprm, relações
│   └── car\                        # cam4b_sections, mapa_canonico
│
├── [RAIZ — scripts de produção]
│   ├── build_relacoes.py           # gera grafo FAR↔NPRM↔CAM
│   ├── capture_part25.py           # captura seções Part 25
│   ├── capture_cam4b.py            # captura CAR 4b
│   ├── download_part25_v2.py       # download de seções
│   └── ocr_cam4b_v2.py             # OCR do CAM 4b
│
├── [RAIZ — dados consolidados]
│   ├── far_sections.jsonl (1247)
│   ├── nprm.jsonl (181)
│   ├── nprm_dockets.jsonl
│   ├── cam4b_sections.jsonl (441)
│   ├── relacoes_far_nprm.jsonl (2249)
│   ├── mapa_canonico_4b_para_25.json
│   └── CAM_4b_ocr_v2.json
│
├── [RAIZ — projeto]
│   ├── requirements.txt
│   ├── README.md
│   └── LEMBRE-ME_projeto_RAG_Part25.md
│
├── docs\
│   ├── artigos\                    # artigo_25143/25571/25629.html, apresentação
│   ├── htmls_secoes\               # ~700 HTMLs brutos 25_*.html
│   ├── pdfs\                       # CAM_4b.pdf, CAR_4b_1953.pdf, etc.
│   ├── xlsx\                       # teste_base_rag.xlsx, revisao_herda_*.xlsx
│   ├── ORGANIZACAO.md
│   ├── ESTRATEGIA_FONTES_PART25.md
│   └── GUIA_DOWNLOAD_FAR25.md
│
└── _temp\                          # scripts obsoletos, JSONs de exploração, logs
                                    # (revisar e limpar quando quiser)
```

CONVENÇÃO: `.gitignore` deve conter `.venv/`, `__pycache__/`, `*.pyc`, `_temp/`

---

## SPECIAL CONDITIONS (SC) — captura iniciada (jun/2026)

### Índice base: COMPLETO ✅
- `sc_index.jsonl` — 943 SCs do Part 25 (942 Current + 1 Historical)
- Fonte: planilha `Special_Conditions__Final_.xlsx` exportada do DRS
  (Regulation Related Documents → Special Conditions → filtro Part 25)
- Schema: _id, sc_number, doc_type=SC, part=25, title, status, make, model,
  applicant, docket, effective_date, fr_pub_date, refs (cfr_section/subpart/ab/car/
  exemption/sfar), uuid, url, rule_text

### LIÇÃO CRÍTICA — UUIDs estavam nos hyperlinks
- A coluna "SC Number" tem os links do documento como HYPERLINKS (não como texto)
- pandas.read_excel() descarta hyperlinks → ler com openpyxl OU direto do XML
  (xl/worksheets/_rels/sheet1.xml.rels mapeia rId→URL; sheet1.xml mapeia célula→rId)
- URL: https://drs.faa.gov/browse/excelExternalWindow/{DOC_ID}.0001

### TRÊS formatos de DOC_ID coexistem (importante para o downloader)
- 841 × UUID hex 32 chars (SCs antigos, formato Lotus Notes): ex C0CFC5E2...FE91
- 96  × FR-SCFINAL-AAAA-NNNNN (SCs 2021+, via Federal Register): ex FR-SCFINAL-2022-00129-0000000000
- 6   × DRSDOCID + timestamp: ex DRSDOCID101683621920250625210905
- Regex genérico: excelExternalWindow/(.+?)\.(\d+)$ → captura os três

### Perfil dos SCs Part 25 (revelador do propósito da camada)
- Tecnologias que o Part 25 base não cobria: HIRF (186), lithium battery (78),
  electronic (118), composite (7), crew rest (19)
- Fabricantes: Boeing (210), Airbus (104), Bombardier (70), Embraer (68) → frota BR
- Referências cruzadas na planilha vêm quase VAZIAS (só 3% têm CFR Section)
  → a amarração SC→§25.XXX precisa ser EXTRAÍDA DO TEXTO, não dos metadados

### PRÓXIMO: baixar o texto dos 943
- [PENDENTE] Entender endpoint que excelExternalWindow/{DOC_ID} resolve para texto/PDF
- [PENDENTE] Baixar, extrair rule_text, e dele extrair refs a §25.XXX (regex Sec. 25.NNN)
- [PENDENTE] Preencher campo rule_text e refs no sc_index.jsonl
- Testar com 25-01-01-SC primeiro (UUID C0CFC5E2181E905A86256BC90057FE91)

---

## SPECIAL CONDITIONS (SC) — COMPLETO ✅ (jun/2026)

### Resultado final
- `data/part25/sc_sections.jsonl` — 943 SCs capturados
- `data/part25/sc_raw.json` — backup bruto
- Script: `capture_sc.py` (raiz do projeto)

### Números
- 943 capturados / 0 descartados
- 936 com rule_text (sc_info_text prioritário, fallback supplementary)
- 259 com ref §25.XXX extraídas do texto (regex `Sec\.\s*25\.(\d+\w*)`)
- 943 com download_url (disponível mas não necessário — texto já vem nos metadados)

### Top fabricantes (relevância frota brasileira)
Boeing: 211 | Airbus: 105 | Bombardier: 71 | **Embraer: 69** | Gulfstream: 50
Dassault: 47 | Cessna: 38 | Learjet: 35

### Campos de texto (três camadas)
- `rule_text` ← `drs:scfinalSCInfoText` (texto normativo das SCs) | fallback: supplementary
- `summary`   ← `drs:scfinalSummary` (resumo)
- `supplementary` ← `drs:scfinalSupplementaryInfo` (background/contexto)

### Lições aprendidas
- Filtro correto: `drs:partNumber: ["Part 25"]` (NÃO `drs:cfrPartReference`)
- Campos com prefixo `drs:scfinal*` (diferente do FAR que usa `drs:far*`)
- refs §25.XXX nos metadados quase vazias (só 6/943) → extrair do texto via regex
- Total DRS SCFINAL: 1.474 (943 são Part 25)

### Schema do documento
```
_id, sc_number, doc_type=SC, part=25, title, status,
make, model, applicant, docket, product_type,
effective_date, issue_date, publish_date, comments_close,
ref_part, ref_subpart, ref_cfr_section, ref_cfr_25,
ref_car, ref_ab, ref_exemption, ref_sfar,
summary, supplementary, rule_text, action, citation, has_text,
doc_guid, document_url, download_url, filename,
has_attachments, attachments_url, modified_date
```

### PRÓXIMO: ELOS (drs:ELOS)
- Mesmo padrão: POST /api/drs/data-pull/ELOS/filtered
- Filtro provável: drs:partNumber ou similar (confirmar com teste sem filtro)
- Depois: EXEMPTION → fecha Camada 1 completamente
