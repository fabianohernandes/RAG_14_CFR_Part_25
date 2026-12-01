# LEIA-ME — Projeto Rule Machine
### RAG para Certificação Aeronáutica — 14 CFR Part 25

> Documento de continuidade. Se o chat reiniciar, leia isto para retomar exatamente de onde paramos.
> Última atualização: julho/2026

---

## O QUE É O PROJETO

Sistema RAG (Retrieval-Augmented Generation) para certificação aeronáutica, hospedado em `C:\DEV\Rule_Machine\` (venv Python).

**Objetivo:** uma IA que entende a evolução regulatória completa e consegue responder em dois modos:

- **Modo "requisito"** → evolução histórica, motivadores, padrões de SC/ELOS/Exemptions/ACs/Policies para aquele §
- **Modo "aeronave"** → filtra pelo modelo, traz SCs e ELOS específicos da certificação daquela aeronave

Projeto piloto para a **ANAC** (Brazil). Idioma de trabalho: português.

---

## ROADMAP GERAL

### FASE 1 — RAG Regulatório (em execução)
Captura, indexação e busca semântica sobre o corpus regulatório completo Part 25.
Entrega: portal de consulta regulatória com agentes de busca.

### FASE 2 — Vinculação a Modelos
Amarração TCDS → base de certificação por aeronave/variante.
Integração com RAB (Registro Aeronáutico Brasileiro) e dados operacionais ANAC.
Entrega: modo "aeronave" completo — dado um modelo, retorna toda a base de certificação.

---

## ESTRUTURA DE DADOS — ESTADO ATUAL

```
C:\DEV\Rule_Machine\
│
├── data\part25\                              ← PASTA PRINCIPAL
│   ├── far_part25_raw.json                   ✅ 1.250 seções×emendas (bruto DRS)
│   ├── far_sections.jsonl                    ✅ 1.247 seções processadas
│   ├── far_catalog.jsonl                     ✅ catálogo de seções
│   ├── far_relacoes.jsonl                    ✅ relações FAR↔seções
│   ├── nprm.jsonl                            ✅ 181 NPRMs com texto
│   ├── nprm_raw.json                         ✅ backup bruto NPRMs
│   ├── nprm_dockets.jsonl                    ✅ dockets dos NPRMs
│   ├── nprm_relacoes.jsonl                   ✅ relações NPRM internas
│   ├── relacoes_far_nprm.jsonl               ✅ 1.986 arestas FAR↔NPRM
│   ├── relacoes_relatorio.json               ✅ relatório do cruzamento
│   ├── sc_raw.json                           ✅ 943 SCs (bruto)
│   ├── sc_index.jsonl                        ✅ 943 SCs com texto
│   ├── sc_sections.jsonl                     ✅ SCs por seção
│   ├── elos_raw\                             ✅ 1.456 PDFs (ELOS)
│   ├── elos_metadata.json                    ✅ metadados de 1.456 ELOS
│   ├── elos_index.jsonl                      ✅ 1.456 ELOS com conteudo_elos
│   ├── exemptions_raw\                       ✅ ~918 PDFs/HTMLs (Exemptions)
│   ├── exemptions_metadata.json              ✅ metadados de 918 Exemptions
│   ├── exemptions_index.jsonl                ✅ 918 Exemptions com conteudo_exemption
│   ├── ac_raw\                               ✅ 411 PDFs (ACs)
│   ├── ac_raw.json                           ✅ metadados brutos ACs
│   ├── ac_metadata.json                      ✅ metadados de 411 ACs
│   ├── ac_index.jsonl                        ✅ 411 ACs com conteudo_ac
│   ├── policies_raw\                         ✅ 225 PDFs (Policies)
│   ├── policies_raw.json                     ✅ metadados brutos Policies
│   ├── policies_metadata.json                ✅ metadados de 225 Policies
│   └── policies_index.jsonl                  ✅ 225 Policies com conteudo_policy
│
├── download_part25_v2.py                     ✅ Script seções FAR
├── capture_sc.py                             ✅ Script download SCs
├── download_elos.py                          ✅ Script download ELOS
├── fix_exemptions_ocr.py                     ✅ Script OCR Exemptions escaneadas
├── download_exemptions.py                    ✅ Script download Exemptions
├── download_ac.py                            ✅ Script download ACs
├── fix_ac_download.py                        ✅ Script correção ACs (bug GUID)
├── download_policies.py                      ✅ Script download Policies
├── fix_policies_meta.py                      ✅ Script correção Policies (campos + OCR)
├── build_relacoes.py                         ✅ Script cruzamento FAR↔NPRM
└── LEIA-ME_Rule_Machine.md                   ✅ Este arquivo
```

---

## CAMADA 1 — CORPUS REGULATÓRIO ✅ COMPLETO

| Doctype | Status | Qtd | Arquivo principal | Observações |
|---|---|---|---|---|
| FAR Part 25 (seções×emendas) | ✅ | 1.247 | `far_sections.jsonl` | Inclui CAR 4b ancestral |
| NPRMs | ✅ | 181 | `nprm.jsonl` | Com texto completo |
| Cruzamento FAR↔NPRM | ✅ | 1.986 arestas | `relacoes_far_nprm.jsonl` | |
| Special Conditions | ✅ | 943 | `sc_index.jsonl` | Texto nos metadados da API |
| ELOS | ✅ | 1.456 | `elos_index.jsonl` | PDFs extraídos com pdfplumber |
| Exemptions | ✅ | 918 | `exemptions_index.jsonl` | PDF + HTML + OCR |
| Advisory Circulars | ✅ | 411 | `ac_index.jsonl` | Inclui Current e Historical |
| AIR Policies | ✅ | 225 | `policies_index.jsonl` | OCR nos escaneados (~20) |

**Total corpus:** ~4.350 documentos indexados com texto extraído.

---

## CAMADA 2 — AERONAVE ESPECÍFICA ❌ PENDENTE

| Doctype | Status | Observações |
|---|---|---|
| TCDS (Type Certificate Data Sheets) | ❌ Pendente | Fecha a amarração aeronave → base de certificação |
| RAB (Registro Aeronáutico Brasileiro) | ❌ Fase 2 | Dados operacionais ANAC |

---

## PRÓXIMOS PASSOS IMEDIATOS

### 1. Elastic — Indexação e Busca Semântica
- Criar índices no Elasticsearch para cada doctype
- Embeddings semânticos (modelo a definir — provavelmente multilingual)
- Campos de filtro: `cfr_section`, `status`, `make`, `model_series`, `issue_date`
- Estratégia de chunking para documentos longos (ACs chegam a 300k chars)

### 2. Agentes RAG
- **Agente "requisito":** dado um §25.XXX, retorna evolução histórica + SCs + ELOS + Exemptions + ACs + Policies
- **Agente "aeronave":** dado um make/model, retorna base de certificação (requer TCDS)
- Orquestração: LangChain ou LlamaIndex (a definir)

### 3. Portal
- Interface web para consulta regulatória
- Artigos §25.571 e §25.143 como protótipos de saída editorial
- Modo "requisito" vs. modo "aeronave" na UI

### 4. TCDS (Fase 1 — Camada 2)
- Doctype no DRS: verificar via DevTools
- Amarração: TC Number → SCs + ELOS → variantes do modelo
- Fecha o modo "aeronave"

---

## API DRS/FAA — PADRÕES CONSOLIDADOS

### Autenticação
| Método | Uso | Validade |
|---|---|---|
| `x-api-key` | API oficial (`/api/drs/data-pull`) | 12 meses (expira 06/2027) |
| JWT guest | Endpoints de browser (`/api/browse/`) | ~12h (renovar no DevTools) |

**API Key:** <variavel de ambiente DRS_API_KEY>
Setar: `$env:DRS_API_KEY = "<variavel de ambiente DRS_API_KEY>"`

### Endpoints por doctype

| Doctype | Endpoint listagem (API oficial) | Endpoint conteúdo |
|---|---|---|
| FAR | `GET /api/browse/doctype/FAR/documents` (público) | — |
| NPRM | `POST /api/browse/doctype/NPRM/documents/metadatas` (JWT) | via doc_id |
| SC | `POST /api/drs/data-pull/SCFINAL/filtered` | metadados embutidos |
| ELOS | `GET /api/browse/documents/summaryguiddocview/{GUID}` → `doc_id` | `GET /api/content/alf/{doc_id}` |
| Exemptions | `GET /api/browse/documents/summaryguiddocview/{GUID}` → `doc_id` | `GET /api/content/alf/{doc_id}` |
| AC | `POST /api/drs/data-pull/AC/filtered` | `GET /api/drs/data-pull/download/{id}` |
| AIR_POLICY | `POST /api/drs/data-pull/AIR_POLICY/filtered` | `GET /api/drs/data-pull/download/{id}` |

### Campos específicos por doctype

**AC:** `drs:documentNumber`, `drs:title`, `drs:status`, `drs:approvalDate`, `drs:lastReviewedDate`, `drs:cancels`, `drs:cancelledBy`, `drs:changeDesc`, `drs:acPolicyNumber`, `documentGuid`, `mainDocumentDownloadURL`

**AIR_POLICY:** `drs:documentNumber`, `drs:title`, `drs:status`, `drs:airPolicyType` (Deviation Memo / Policy Memo / Guidance Memo), `drs:airPolicyOrderNumber`, `drs:airPolicyCancels`, `drs:airPolicyCanceledBy`, `drs:effectiveDate`, `documentGuid`, `mainDocumentDownloadURL`

### Padrão de 2 passos (ELOS, Exemptions)
1. `GET /api/browse/documents/summaryguiddocview/{GUID}` → JSON com `id` (doc_id interno)
2. `GET /api/content/alf/{doc_id}` → PDF ou HTML binário

### Formato dos GUIDs
- ELOS: `FFED3D977935B0D386257B960049FC23.0001` (hash hex) ou `DRSDOCID951019209020220224130545.0001`
- Exemptions: `FAA00000000000000000000000EX6951.0001`
- ACs/Policies: `DRSDOCID122643633820260518162931` (sem `.0001`)

---

## LIÇÕES APRENDIDAS

### Download e extração
- **GUID no nome do arquivo** — sempre usar `{doc_guid}.pdf` para evitar colisões quando múltiplos registros apontam para o mesmo documento
- **PDFs digitais** → `pdfplumber` funciona bem, texto limpo
- **PDFs escaneados** → `pdf2image` + `pytesseract` (OCR a 300 DPI)
- **HTMLs** → `BeautifulSoup`, remover `script`, `style`, `nav`, `header`, `footer`
- **Resume automático** → JSONL como estado; entradas com `conteudo_*` vazio → reprocessar
- **Corrompidos** → marcar como `"CORRUPTED"` — não reprocessar

### Filtros
- Part 25 nas Exemptions: `re.search(r'(?:^|[\| ])(?:Part )?25[.\s(]', cfr_ref)`
- §25.XXX específico: `re.search(r'Sec\. 25\.143(?:[^0-9]|$)', cfr_section)` — evita capturar §25.1435

### Estrutura de dados
- Todos os outputs em `data\part25\`
- PDFs em `{doctype}_raw\`
- Metadados consolidados: `{doctype}_metadata.json` (sem texto)
- Índice completo com texto: `{doctype}_index.jsonl`

### Qualidade dos dados
- ACs: bug de colisão de GUID corrigido por `fix_ac_download.py` — usar GUID no nome do arquivo
- Policies: ~20 escaneados recuperados via OCR em `fix_policies_meta.py`
- SCs: campo `cfr_section` nos metadados quase sempre vazio — buscar por texto
- ELOS/Exemptions filtrados por §25.143 podem capturar §25.1435 — usar regex preciso

---

## FERRAMENTAS E DEPENDÊNCIAS

```
pdfplumber          # extração texto PDF digital
openpyxl            # leitura xlsx
requests            # HTTP
beautifulsoup4      # parsing HTML
pdf2image           # PDF → imagem (OCR)
pytesseract         # OCR
```

- **Poppler:** `C:\Program Files\poppler-26.02.0\Library\bin`
- **Tesseract:** `C:\Program Files\Tesseract-OCR\tesseract.exe`
- **Python:** 3.13, venv em `C:\DEV\Rule_Machine\.venv`

---

## PROTÓTIPOS GERADOS

| Arquivo | Descrição |
|---|---|
| `artigo_25571_v5.html` | §25.571 Damage Tolerance — 10 emendas + 75 SCs + 16 ELOS + 45 Exemptions + 31 ACs |
| `artigo_25143_v2.html` | §25.143 Controllability — 7 emendas + 3 ELOS + 1 Exemption + 34 ACs |

Modelo editorial: capa com linha do tempo, seções numeradas com prosa + citações originais + NPRM boxes + seção de ACs + panorama regulatório.

---

## TESTE DE QUALIDADE — §25.571 + ERJ 170

Realizado com dados reais. Resultados:

**Modo "requisito" (§25.571):**
- 10 emendas com texto integral (1965–2023)
- 75 SCs: 23 Interaction of systems · 18 HIRF/Lightning · 34 históricos
- 16 ELOS: WFD/P2F (7) · bird strike compósito (1) · outros (8)
- 45 Exemptions: maioria §25.571(e)(1) — instalação de antenas
- 31 ACs: cadeia AC 25.571-x (5 versões) + relacionadas
- Policies: `AIR-600-DM48` (WFD/CMR) diretamente relacionada

**Modo "aeronave" (ERJ 170 — parcial, sem TCDS):**
- 7 SCs específicas (HIRF, EFCS×2, interaction of systems, assentos, baterias lítio)
- 20 ELOS (§25.251 antenas, §25.1389 luzes, §25.1309 sistemas)
- Amarração TCDS pendente para fechar base de certificação oficial por variante
