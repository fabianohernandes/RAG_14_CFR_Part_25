# 📁 ORGANIZAÇÃO DO PROJETO - DRS Downloader

## ✅ ARQUIVOS PARA MANTER (Raiz do projeto)

```
drs_downloader/
├── download_part25_v3.py          ← SCRIPT PRINCIPAL (usar este!)
├── 25_sections.txt                 ← Lista de seções do Part 25
├── requirements.txt                ← Dependências Python
├── README.md                       ← Documentação
└── data/                           ← Dados baixados (MANTER!)
    ├── part25_sections_raw/        ← HTMLs das seções
    ├── part25_sections_metadata/   ← Metadados das seções
    ├── part25_nprms_raw/           ← HTMLs dos NPRMs
    ├── part25_nprms_metadata/      ← Metadados dos NPRMs
    └── part25_links/               ← Mapas de relacionamentos
```

---

## 🗑️ ARQUIVOS PARA MOVER PARA `/temp` OU DELETAR

### Scripts antigos (substituídos pelo V3):
```
temp/
├── download_part25.py              ← V1 (OBSOLETO)
├── download_part25_v2.py           ← V2 (OBSOLETO)
└── test_scripts/                   ← Testes experimentais
```

### Dados antigos/duplicados (se existirem):
```
temp/
├── part25_raw/                     ← Dados do V1 (se existir)
├── part25_metadata/                ← Metadados do V1 (se existir)
└── backup_*/                       ← Backups temporários
```

---

## 🎯 ESTRUTURA FINAL RECOMENDADA

```
drs_downloader/
│
├── download_part25_v3.py           ← SCRIPT ATIVO
├── 25_sections.txt
├── requirements.txt
├── README.md
│
├── data/                           ← DADOS PRODUÇÃO (GIT IGNORE)
│   ├── part25_sections_raw/
│   ├── part25_sections_metadata/
│   ├── part25_nprms_raw/
│   ├── part25_nprms_metadata/
│   └── part25_links/
│       ├── section_to_nprm.json    ← Mapa seção → NPRM
│       └── nprm_index.json         ← Índice de NPRMs
│
├── docs/                           ← DOCUMENTAÇÃO (opcional)
│   ├── API_ENDPOINTS.md
│   ├── DATA_STRUCTURE.md
│   └── CHANGELOG.md
│
├── scripts/                        ← UTILITÁRIOS (opcional)
│   ├── parse_html.py
│   ├── export_to_markdown.py
│   └── validate_data.py
│
└── temp/                           ← SCRIPTS/DADOS ANTIGOS
    ├── download_part25.py
    ├── download_part25_v2.py
    └── old_data/
```

---

## 📋 COMANDOS PARA ORGANIZAR

### 1. Criar pasta temp e mover scripts antigos:
```bash
cd /home/claude/drs_downloader
mkdir -p temp

# Mover scripts antigos
mv download_part25.py temp/
mv download_part25_v2.py temp/

# Se houver dados antigos (verificar antes!)
# mv part25_raw temp/old_data/
# mv part25_metadata temp/old_data/
```

### 2. Verificar estrutura final:
```bash
tree -L 2 -I 'temp'
```

Saída esperada:
```
.
├── download_part25_v3.py
├── 25_sections.txt
├── requirements.txt
└── data
    ├── part25_sections_raw
    ├── part25_sections_metadata
    ├── part25_nprms_raw
    ├── part25_nprms_metadata
    └── part25_links
```

---

## 🔧 ARQUIVO .gitignore SUGERIDO

```gitignore
# Dados baixados (muito grande para git)
data/
*.html
*.json

# Arquivos temporários
temp/
*.pyc
__pycache__/
.pytest_cache/
*.log

# Ambiente virtual
venv/
env/
.venv/

# IDE
.vscode/
.idea/
*.swp
*.swo

# OS
.DS_Store
Thumbs.db
```

---

## 📊 TAMANHO ESTIMADO DOS DADOS

Após download completo do Part 25:

```
data/
├── part25_sections_raw/      ~50-100 MB  (HTMLs de ~450 seções)
├── part25_sections_metadata/ ~5-10 MB    (JSONs)
├── part25_nprms_raw/         ~200-300 MB (HTMLs de ~150 NPRMs)
├── part25_nprms_metadata/    ~2-5 MB     (JSONs)
└── part25_links/             <1 MB       (Mapas)
                              ─────────────
TOTAL:                        ~250-400 MB
```

---

## ✅ CHECKLIST DE LIMPEZA

- [ ] Criar pasta `temp/`
- [ ] Mover `download_part25.py` → `temp/`
- [ ] Mover `download_part25_v2.py` → `temp/`
- [ ] Verificar se há dados duplicados em `part25_raw/` vs `part25_sections_raw/`
- [ ] Se sim, mover antigos para `temp/old_data/`
- [ ] Criar `.gitignore` com regras acima
- [ ] Testar `download_part25_v3.py`
- [ ] Após confirmação: deletar `temp/` (ou manter como backup)

---

## 🚀 USO DO SCRIPT V3

```bash
# Executar download completo
python download_part25_v3.py 25_sections.txt

# Ou simplesmente (usa 25_sections.txt por padrão)
python download_part25_v3.py
```

---

## 📝 NOTAS

1. **NÃO DELETE** a pasta `data/` enquanto não tiver um backup
2. Os scripts V1 e V2 podem ficar em `temp/` como referência histórica
3. Considere fazer backup compactado periódico:
   ```bash
   tar -czf backup_part25_$(date +%Y%m%d).tar.gz data/
   ```
