<#
.SYNOPSIS
  Teste da API DRS/FAA (data-pull) com API key.

.DESCRIPTION
  T1  sem key            -> espera 401/403 (endpoint existe e exige auth)
  T2  GET pagina 0       -> lista documentos, salva JSON bruto
  T3  GET pagina 1       -> confirma que o parametro offset pagina
  T4  download 1 arquivo -> confirma que o link baixa um PDF valido
  T5  POST /filtered     -> exploratorio (filtro drs:status = Current)
  Resultado: tabela no console + drs_test_out\resultado.csv

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File .\Test-DrsApi.ps1
  .\Test-DrsApi.ps1 -DocTypes AC,NPRM,SCFINAL,ELOS,EXEMPTION,FAR,AIR_POLICY -SkipDownload
  .\Test-DrsApi.ps1 -ApiKey <key>
#>
[CmdletBinding()]
param(
    [string]  $ApiKey   = $env:DRS_API_KEY,
    [string[]]$DocTypes = @('AC', 'NPRM'),
    [string]  $BaseUrl  = 'https://drs.faa.gov/api/drs/data-pull',
    [string]  $OutDir   = '.\drs_test_out',
    [string]  $EnvFile  = '.\.env',
    [switch]  $SkipDownload
)

$ErrorActionPreference = 'Stop'
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12

# ---------- API key: -ApiKey > $env:DRS_API_KEY > .env ----------
if (-not $ApiKey -and (Test-Path $EnvFile)) {
    $line = Get-Content $EnvFile | Where-Object { $_ -match '^\s*DRS_API_KEY\s*=' } | Select-Object -First 1
    if ($line) { $ApiKey = ($line -split '=', 2)[1].Trim().Trim('"').Trim("'") }
}
if (-not $ApiKey) { throw 'DRS_API_KEY nao encontrada (use -ApiKey, $env:DRS_API_KEY ou .env)' }

New-Item -ItemType Directory -Force -Path $OutDir | Out-Null
$AbsOut  = (Resolve-Path $OutDir).Path
$masked  = $ApiKey.Substring(0, 6) + '...' + $ApiKey.Substring($ApiKey.Length - 4)
$ApiKey  = $ApiKey.Trim()
$UA      = 'faa-drs/0.1.1 (+https://github.com/cldixon/faa-drs)'
$authHdr = @{ 'x-api-key' = $ApiKey; 'Accept' = '*/*'; 'User-Agent' = $UA }

# sanidade da key (copiar/colar truncado e o erro mais comum)
$isHex = $ApiKey -match '^[0-9a-fA-F]+$'
Write-Host ("Key: {0} chars, hex={1}" -f $ApiKey.Length, $isHex) -ForegroundColor DarkGray
$results = New-Object System.Collections.Generic.List[object]

Write-Host "DRS API test | key $masked | base $BaseUrl" -ForegroundColor Cyan
Write-Host "PowerShell $($PSVersionTable.PSVersion)`n"

# ---------- helpers ----------
function Invoke-Drs {
    param([string]$Uri, [string]$Method = 'GET', [hashtable]$Headers = @{}, $Body = $null, [string]$OutFile = $null)
    $sw = [Diagnostics.Stopwatch]::StartNew()
    # PS 5.1: User-Agent precisa ir pelo parametro -UserAgent, nao por -Headers
    $h = @{} + $Headers
    $ua = $null
    if ($h.ContainsKey('User-Agent')) { $ua = $h['User-Agent']; $h.Remove('User-Agent') }
    $p = @{ Uri = $Uri; Method = $Method; Headers = $h; UseBasicParsing = $true; TimeoutSec = 90 }
    if ($ua) { $p.UserAgent = $ua }
    if ($Body)    { $p.Body = ($Body | ConvertTo-Json -Depth 10 -Compress); $p.ContentType = 'application/json' }
    if ($OutFile) { $p.OutFile = $OutFile; $p.PassThru = $true }
    try {
        $r = Invoke-WebRequest @p
        $content = $null
        if (-not $OutFile) { $content = $r.Content }
        return [pscustomobject]@{ Status = [int]$r.StatusCode; Ms = $sw.ElapsedMilliseconds; Content = $content; Error = $null }
    } catch {
        $err = $_
        $code = 0; $msg = $err.Exception.Message; $body = ''; $hdrs = ''
        $resp = $err.Exception.Response
        if ($resp) {
            try { $code = [int]$resp.StatusCode } catch {}
            # corpo e headers da resposta de erro (PS 5.1 = WebResponse)
            try {
                if ($resp -is [System.Net.WebResponse]) {
                    $sr = New-Object IO.StreamReader($resp.GetResponseStream())
                    $body = $sr.ReadToEnd(); $sr.Close()
                    $hdrs = ($resp.Headers.AllKeys | Where-Object { $_ -match 'amz|error|server|www-auth|x-' } |
                             ForEach-Object { "$_=$($resp.Headers[$_])" }) -join '; '
                }
            } catch {}
        }
        if ($err.ErrorDetails -and $err.ErrorDetails.Message) { $body = $err.ErrorDetails.Message }
        if ($body) { $msg = "body: $body" }
        if ($hdrs) { $msg = "$msg | hdr: $hdrs" }
        if ($msg.Length -gt 400) { $msg = $msg.Substring(0, 400) + '...' }
        return [pscustomobject]@{ Status = $code; Ms = $sw.ElapsedMilliseconds; Content = $null; Error = $msg }
    }
}

function Add-Result($Test, $DocType, $Resp, $Note) {
    $ok = ($Resp.Status -ge 200 -and $Resp.Status -lt 300)
    if ($Test -eq 'T1') { $ok = ($Resp.Status -in 401, 403) }   # T1: erro e o esperado
    $obj = [pscustomobject]@{ Test = $Test; DocType = $DocType; Status = $Resp.Status; Ms = $Resp.Ms; OK = $ok; Note = $Note }
    $results.Add($obj)
    $color = 'Red'; if ($ok) { $color = 'Green' }
    Write-Host ("  [{0}] {1,-4} {2,-5} HTTP {3,3}  {4,6} ms  {5}" -f ($(if ($ok) {'OK'} else {'!!'})), $Test, $DocType, $Resp.Status, $Resp.Ms, $Note) -ForegroundColor $color
}

# primeiro array de objetos no JSON (lista de documentos)
function Get-DocArray($json) {
    if ($json -is [array]) { return , $json }
    foreach ($p in $json.PSObject.Properties) {
        if ($p.Value -is [array] -and $p.Value.Count -gt 0 -and $p.Value[0] -is [pscustomobject]) { return , $p.Value }
    }
    return , @()
}

# campos tipo total*/count*/hasMore* no 1o e 2o nivel
function Get-Totals($json) {
    $out = @()
    if ($json -is [array]) { return '' }
    foreach ($p in $json.PSObject.Properties) {
        if ($p.Name -match 'total|count|hasMore') { $out += "$($p.Name)=$($p.Value)" }
        if ($p.Value -is [pscustomobject]) {
            foreach ($q in $p.Value.PSObject.Properties) {
                if ($q.Name -match 'total|count|hasMore') { $out += "$($p.Name).$($q.Name)=$($q.Value)" }
            }
        }
    }
    return ($out -join ' ')
}

# primeira URL http(s) de download no documento (1o nivel e arrays)
function Find-DownloadUrl($doc) {
    foreach ($p in $doc.PSObject.Properties) {
        $v = $p.Value
        if ($v -is [string] -and $v -match '^https?://' -and $p.Name -match 'download|url|pdf|document') { return $v }
        if ($v -is [array]) {
            foreach ($x in $v) {
                if ($x -is [string] -and $x -match '^https?://') { return $x }
                if ($x -is [pscustomobject]) {
                    foreach ($q in $x.PSObject.Properties) {
                        if ($q.Value -is [string] -and $q.Value -match '^https?://') { return $q.Value }
                    }
                }
            }
        }
    }
    return $null
}

# ---------- T1: sem key ----------
Write-Host "T1 - sem API key (espera 401/403)" -ForegroundColor Yellow
$r = Invoke-Drs -Uri "$BaseUrl/$($DocTypes[0])?offset=0" -Headers @{ 'Accept' = '*/*'; 'User-Agent' = $UA }
$note = 'sem auth'
if ($r.Status -in 401, 403) { $note = 'auth exigida - OK' } elseif ($r.Error) { $note = $r.Error }
Add-Result 'T1' $DocTypes[0] $r $note

foreach ($dt in $DocTypes) {
    Write-Host "`n=== $dt ===" -ForegroundColor Yellow

    # ---------- T2: pagina 0 ----------
    $r = Invoke-Drs -Uri "$BaseUrl/$dt`?offset=0" -Headers $authHdr
    if (-not $r.Content) { Add-Result 'T2' $dt $r $r.Error; continue }

    [IO.File]::WriteAllText((Join-Path $AbsOut "${dt}_page0.json"), $r.Content)
    $json = $r.Content | ConvertFrom-Json
    $docs = Get-DocArray $json
    $top  = ''
    if ($json -isnot [array]) { $top = ($json.PSObject.Properties.Name -join ',') }
    Add-Result 'T2' $dt $r ("docs={0} top=[{1}] {2}" -f $docs.Count, $top, (Get-Totals $json))

    if ($docs.Count -eq 0) { continue }
    $first = $docs[0]
    $first | ConvertTo-Json -Depth 10 | Set-Content -Encoding UTF8 (Join-Path $OutDir "${dt}_doc0.json")
    $fields = $first.PSObject.Properties.Name
    Write-Host ("      campos ({0}): {1}" -f $fields.Count, (($fields | Select-Object -First 25) -join ', ')) -ForegroundColor DarkGray

    # ---------- T3: pagina 1 ----------
    Start-Sleep -Milliseconds 500
    $off = $docs.Count
    $r2 = Invoke-Drs -Uri "$BaseUrl/$dt`?offset=$off" -Headers $authHdr
    $note = $r2.Error
    if ($r2.Content) {
        $docs2 = Get-DocArray ($r2.Content | ConvertFrom-Json)
        $same = $false
        if ($docs2.Count -gt 0) { $same = (($docs2[0] | ConvertTo-Json -Depth 5 -Compress) -eq ($first | ConvertTo-Json -Depth 5 -Compress)) }
        $note = "offset=$off docs=$($docs2.Count) paginou=$(-not $same)"
    }
    Add-Result 'T3' $dt $r2 $note

    # ---------- T4: download ----------
    if (-not $SkipDownload) {
        # download oficial: file id = ultimo segmento de mainDocumentDownloadURL -> GET {base}/download/{id}
        $url = $null
        $main = $first.PSObject.Properties | Where-Object { $_.Name -eq 'mainDocumentDownloadURL' } | Select-Object -First 1
        if ($main -and $main.Value) {
            $fileId = ([Uri]$main.Value).AbsolutePath.TrimEnd('/').Split('/')[-1]
            $url = "$BaseUrl/download/$fileId"
        }
        if (-not $url) {
            Write-Host "      T4: nenhuma URL encontrada no doc0 - ver ${dt}_doc0.json" -ForegroundColor DarkYellow
        } else {
            Start-Sleep -Milliseconds 500
            $pdf = Join-Path $AbsOut "${dt}_sample.pdf"
            $r3 = Invoke-Drs -Uri $url -Headers @{ 'x-api-key' = $ApiKey } -OutFile $pdf
            $note = $r3.Error
            if (Test-Path $pdf) {
                $bytes = [IO.File]::ReadAllBytes($pdf)
                $magic = [Text.Encoding]::ASCII.GetString($bytes, 0, [Math]::Min(4, $bytes.Length))
                $note = "{0:N0} bytes, magic='{1}', PDF={2} | {3}" -f $bytes.Length, $magic, ($magic -eq '%PDF'), $url
            }
            Add-Result 'T4' $dt $r3 $note
        }
    }

    # ---------- T5: filtered (exploratorio) ----------
    Start-Sleep -Milliseconds 500
    $body = @{ offset = 0; documentFilters = @{ 'drs:status' = @('Current') } }
    $r4 = Invoke-Drs -Uri "$BaseUrl/$dt/filtered" -Method POST -Headers $authHdr -Body $body
    $note = $r4.Error
    if ($r4.Content) {
        [IO.File]::WriteAllText((Join-Path $AbsOut "${dt}_filtered.json"), $r4.Content)
        $jf = $r4.Content | ConvertFrom-Json
        $note = "docs=$((Get-DocArray $jf).Count) $(Get-Totals $jf)"
    }
    Add-Result 'T5' $dt $r4 $note
}

# ---------- resumo ----------
$csv = Join-Path $OutDir 'resultado.csv'
$results | Export-Csv -NoTypeInformation -Encoding UTF8 $csv
Write-Host "`n=== RESUMO ===" -ForegroundColor Cyan
$results | Format-Table Test, DocType, Status, Ms, OK -AutoSize
$fail = @($results | Where-Object { -not $_.OK -and $_.Test -ne 'T1' -and $_.Test -ne 'T5' })
if ($fail.Count -eq 0) { Write-Host "API key OK. Saidas em $OutDir" -ForegroundColor Green }
else { Write-Host "$($fail.Count) falha(s) critica(s). Ver $csv e JSONs em $OutDir" -ForegroundColor Red }
