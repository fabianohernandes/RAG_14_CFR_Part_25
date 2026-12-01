<#
.SYNOPSIS
  git init + 1o commit + cria repo PUBLICO fabianohernandes/RAG_14_CFR_Part_25 e faz push.

.DESCRIPTION
  Requer: git e GitHub CLI (winget install GitHub.cli; gh auth login).
  Antes do commit: confere .env fora do Git, arquivos > 50 MB e padroes de segredo.
  Pede confirmacao antes de criar o repo publico.

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File .\scripts\setup_github.ps1
#>
[CmdletBinding()]
param(
    [string]$Owner = 'fabianohernandes',
    [string]$Repo  = 'RAG_14_CFR_Part_25',
    [string]$Description = 'RAG regulatorio para certificacao 14 CFR Part 25 (FAA DRS corpus + Elasticsearch + Claude API)'
)
$ErrorActionPreference = 'Stop'
$Root = Split-Path $PSScriptRoot -Parent
Set-Location $Root
Write-Host "Repo local: $Root" -ForegroundColor Cyan

foreach ($cmd in 'git', 'gh') {
    if (-not (Get-Command $cmd -ErrorAction SilentlyContinue)) { throw "$cmd nao encontrado no PATH" }
}
& gh auth status 2>&1 | Out-Null
if ($LASTEXITCODE -ne 0) { throw 'gh nao autenticado: rode  gh auth login' }

if (-not (Test-Path '.git')) { & git init -b main | Out-Null }
& git add -A

# --- checagens no que esta staged ---
$staged = @(& git diff --cached --name-only)
Write-Host "Arquivos staged: $($staged.Count)"
$bad = @()

if ($staged -match '(^|/)\.env$') { $bad += '.env esta staged (verificar .gitignore)' }

$big = foreach ($f in $staged) {
    if (Test-Path $f) { $i = Get-Item $f; if ($i.Length -gt 50MB) { '{0} ({1:N0} MB)' -f $f, ($i.Length / 1MB) } }
}
if ($big) { $bad += "Arquivos > 50 MB (GitHub bloqueia > 100 MB): $($big -join '; ')" }

$secret = '(?i)(sk-ant-[a-z0-9_-]{10,}|AIza[0-9A-Za-z_-]{20,}|\b[0-9a-f]{40,}\b)'
$hits = foreach ($f in $staged) {
    if ((Test-Path $f) -and ((Get-Item $f).Length -lt 5MB)) {
        Select-String -Path $f -Pattern $secret -ErrorAction SilentlyContinue | ForEach-Object { "$($f):$($_.LineNumber)" }
    }
}
if ($hits) { $bad += "Possiveis segredos: $($hits -join '; ')" }

$sizeMB = (($staged | Where-Object { Test-Path $_ } | ForEach-Object { (Get-Item $_).Length }) | Measure-Object -Sum).Sum / 1MB
Write-Host ("Tamanho total staged: {0:N1} MB" -f $sizeMB)

if ($bad) {
    $bad | ForEach-Object { Write-Host "BLOQUEIO: $_" -ForegroundColor Red }
    & git reset -q
    throw 'Corrija os itens acima (ou ajuste .gitignore) e rode de novo.'
}

& git commit -q -m 'Estrutura inicial RAG_14_CFR_Part_25'
Write-Host 'Commit criado.' -ForegroundColor Green

$ans = Read-Host "Criar repo PUBLICO github.com/$Owner/$Repo e fazer push? (s/N)"
if ($ans -notmatch '^[sSyY]') { Write-Host 'Parado antes do push. Commit local mantido.'; return }

& gh repo create "$Owner/$Repo" --public --description $Description --source . --remote origin --push
if ($LASTEXITCODE -eq 0) { Write-Host "OK: https://github.com/$Owner/$Repo" -ForegroundColor Green }
