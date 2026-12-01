# =============================================================
# organizar_rule_machine.ps1
# Rule Machine — limpeza e organização da raiz do projeto
# Executar em: C:\DEV\Rule_Machine\
# =============================================================

$raiz = $PSScriptRoot

Write-Host "=== ORGANIZANDO RULE MACHINE ===" -ForegroundColor Cyan
Write-Host "Pasta: $raiz"
Write-Host ""

# ── 1. CRIAR PASTAS DE DESTINO ────────────────────────────────
$pastas = @("_temp", "docs", "docs\artigos", "docs\htmls_secoes", "docs\pdfs", "docs\xlsx")
foreach ($p in $pastas) {
    $caminho = Join-Path $raiz $p
    if (-not (Test-Path $caminho)) {
        New-Item -ItemType Directory -Path $caminho | Out-Null
        Write-Host "  [+] Criada: $p" -ForegroundColor Green
    }
}
Write-Host ""

# ── 2. SCRIPTS DE TESTE → _temp\ ──────────────────────────────
Write-Host "--- Scripts de teste e diagnóstico → _temp\" -ForegroundColor Yellow
$testes = @(
    "test_84_21.py", "test_car.py", "test_car4b.py", "test_sc_25-385.py",
    "test_secao_25-25.py", "test_single_nprm.py", "test_incremental.py",
    "test_official_api.py", "test_appendix_grafico.py",
    "teste_psm.py",
    "diag_datas.py", "diag_far.py", "diag_nprm.py", "diag_pdf_camada.py"
)
foreach ($f in $testes) {
    $src = Join-Path $raiz $f
    if (Test-Path $src) {
        Move-Item $src (Join-Path $raiz "_temp\$f") -Force
        Write-Host "  mv $f" -ForegroundColor Gray
    }
}

# ── 3. SCRIPTS OBSOLETOS → _temp\ ────────────────────────────
Write-Host ""
Write-Host "--- Scripts obsoletos (versões v1 / descontinuados) → _temp\" -ForegroundColor Yellow
$obsoletos = @(
    "capture_car4b.py", "capture_nprm.py",
    "download_part25.py", "download_nprms.py", "download_far25.py", "download_part25_only.py",
    "extrair_cam4b.py", "ocr_cam4b.py",
    "inspect_appendix_html.py", "parse_cfr_to_elastic.py"
)
foreach ($f in $obsoletos) {
    $src = Join-Path $raiz $f
    if (Test-Path $src) {
        Move-Item $src (Join-Path $raiz "_temp\$f") -Force
        Write-Host "  mv $f" -ForegroundColor Gray
    }
}

# ── 4. ARTIGOS HTML (outputs finais) → docs\artigos\ ─────────
Write-Host ""
Write-Host "--- Artigos HTML → docs\artigos\" -ForegroundColor Yellow
$artigos = @(
    "artigo_25143.html", "artigo_25571.html", "artigo_25629.html",
    "rule_machine_apresentacao.html",
    "evolucao_25571.md", "evolucao_25571.md.pdf", "evolucao_25571.pdf", "evolucao_25571.png"
)
foreach ($f in $artigos) {
    $src = Join-Path $raiz $f
    if (Test-Path $src) {
        Move-Item $src (Join-Path $raiz "docs\artigos\$f") -Force
        Write-Host "  mv $f" -ForegroundColor Gray
    }
}

# ── 5. HTMLs DE SEÇÕES → docs\htmls_secoes\ ──────────────────
Write-Host ""
Write-Host "--- HTMLs de seções §25.XXX → docs\htmls_secoes\" -ForegroundColor Yellow
$htmls = Get-ChildItem $raiz -Filter "25_*.html" -File
foreach ($f in $htmls) {
    Move-Item $f.FullName (Join-Path $raiz "docs\htmls_secoes\$($f.Name)") -Force
}
Write-Host "  mv $($htmls.Count) arquivos 25_*.html" -ForegroundColor Gray

# Outros HTMLs avulsos
$outros_html = @(
    "appendix_A25_api.html", "appendix_A25_external.html",
    "appendix_B25_api.html", "appendix_B25_external.html",
    "DRS-Sec. A25.html", "NPRM_84-21.html", "saved_resource.html"
)
foreach ($f in $outros_html) {
    $src = Join-Path $raiz $f
    if (Test-Path $src) {
        Move-Item $src (Join-Path $raiz "docs\htmls_secoes\$f") -Force
        Write-Host "  mv $f" -ForegroundColor Gray
    }
}

# ── 6. PDFs → docs\pdfs\ ────────────────────────────────────
Write-Host ""
Write-Host "--- PDFs → docs\pdfs\" -ForegroundColor Yellow
$pdfs_raiz = Get-ChildItem $raiz -Filter "*.pdf" -File
foreach ($f in $pdfs_raiz) {
    Move-Item $f.FullName (Join-Path $raiz "docs\pdfs\$($f.Name)") -Force
    Write-Host "  mv $($f.Name)" -ForegroundColor Gray
}

# ── 7. XLSX / PLANILHAS → docs\xlsx\ ────────────────────────
Write-Host ""
Write-Host "--- Planilhas → docs\xlsx\" -ForegroundColor Yellow
$xlsx = @("revisao_herda_de.xlsx", "revisao_herda_v2.xlsx", "teste_base_rag.xlsx")
foreach ($f in $xlsx) {
    $src = Join-Path $raiz $f
    if (Test-Path $src) {
        Move-Item $src (Join-Path $raiz "docs\xlsx\$f") -Force
        Write-Host "  mv $f" -ForegroundColor Gray
    }
}

# ── 8. JSONs AVULSOS NA RAIZ → _temp\ ────────────────────────
Write-Host ""
Write-Host "--- JSONs avulsos (testes/exploração) → _temp\" -ForegroundColor Yellow
$jsons_temp = @(
    "nprm_84-21_full.json", "sc_25-385-SC_full.json", "sc_25-385-SC_relacoes.json",
    "secao_25-25_versoes.json", "amendments_all.json", "nprms_all.json",
    "far_part25_raw.json", "nprm_raw.json", "nprm_relacoes.jsonl",
    "far_relacoes.jsonl", "far_catalog.jsonl", "relacoes_relatorio.json",
    "CAM_4b_ocr.json"
)
foreach ($f in $jsons_temp) {
    $src = Join-Path $raiz $f
    if (Test-Path $src) {
        Move-Item $src (Join-Path $raiz "_temp\$f") -Force
        Write-Host "  mv $f" -ForegroundColor Gray
    }
}

# JSONs de seções individuais 25_*.json
$jsons_sec = Get-ChildItem $raiz -Filter "25_*.json" -File
foreach ($f in $jsons_sec) {
    Move-Item $f.FullName (Join-Path $raiz "_temp\$($f.Name)") -Force
}
Write-Host "  mv $($jsons_sec.Count) arquivos 25_*.json" -ForegroundColor Gray

# ── 9. DOCS DE PROJETO → docs\ ───────────────────────────────
Write-Host ""
Write-Host "--- Docs de projeto → docs\" -ForegroundColor Yellow
$docs_md = @(
    "ORGANIZACAO.md", "ESTRATEGIA_FONTES_PART25.md", "GUIA_DOWNLOAD_FAR25.md"
)
foreach ($f in $docs_md) {
    $src = Join-Path $raiz $f
    if (Test-Path $src) {
        Move-Item $src (Join-Path $raiz "docs\$f") -Force
        Write-Host "  mv $f" -ForegroundColor Gray
    }
}

# Outros arquivos avulsos de exploração
$outros_avulsos = @(
    "25_sections.txt", "estrutura.txt", "DRS-Sec.A25.html"
)
foreach ($f in $outros_avulsos) {
    $src = Join-Path $raiz $f
    if (Test-Path $src) {
        Move-Item $src (Join-Path $raiz "_temp\$f") -Force
        Write-Host "  mv $f" -ForegroundColor Gray
    }
}

# PNGs de exploração
$pngs = Get-ChildItem $raiz -Filter "EC28SE91*.png" -File
foreach ($f in $pngs) {
    Move-Item $f.FullName (Join-Path $raiz "_temp\$($f.Name)") -Force
}

# Logs de download
$logs = Get-ChildItem $raiz -Filter "download_*.log" -File
foreach ($f in $logs) {
    Move-Item $f.FullName (Join-Path $raiz "_temp\$($f.Name)") -Force
}
Write-Host "  mv $($logs.Count) logs de download" -ForegroundColor Gray

# ── 10. RESUMO FINAL ──────────────────────────────────────────
Write-Host ""
Write-Host "=== CONCLUÍDO ===" -ForegroundColor Cyan
Write-Host ""
Write-Host "Raiz agora contém apenas:" -ForegroundColor White
Write-Host "  Scripts de produção:" -ForegroundColor Green
$producao = @(
    "build_relacoes.py", "capture_cam4b.py", "capture_part25.py",
    "download_part25_v2.py", "ocr_cam4b_v2.py"
)
foreach ($f in $producao) {
    if (Test-Path (Join-Path $raiz $f)) {
        Write-Host "    ✓ $f" -ForegroundColor Green
    }
}
Write-Host "  Dados:" -ForegroundColor Green
$dados_ok = @(
    "far_sections.jsonl", "nprm.jsonl", "nprm_dockets.jsonl",
    "cam4b_sections.jsonl", "relacoes_far_nprm.jsonl",
    "mapa_canonico_4b_para_25.json", "CAM_4b_ocr_v2.json"
)
foreach ($f in $dados_ok) {
    if (Test-Path (Join-Path $raiz $f)) {
        Write-Host "    ✓ $f" -ForegroundColor Green
    }
}
Write-Host "  Configuração: .venv\  .idea\  data\  requirements.txt  README.md  LEMBRE-ME_*.md" -ForegroundColor Green
Write-Host ""
Write-Host "Arquivos movidos para:"
Write-Host "  _temp\   → scripts obsoletos/teste, JSONs de exploração, logs"
Write-Host "  docs\    → documentação do projeto"
Write-Host "  docs\artigos\       → artigos HTML gerados"
Write-Host "  docs\htmls_secoes\  → HTMLs brutos das seções §25.XXX"
Write-Host "  docs\pdfs\          → PDFs"
Write-Host "  docs\xlsx\          → planilhas"
