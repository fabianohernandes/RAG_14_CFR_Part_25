"""
gerar_artigo.py
---------------
Gera artigos editoriais sobre §§ do Part 25 usando Claude API + template HTML.

Uso:
    python gerar_artigo.py 25.571
    python gerar_artigo.py 25.143
"""
import os

import re, json, sys, time
from pathlib import Path
import anthropic

# ── Config ────────────────────────────────────────────────────────────────────
API_KEY  = os.environ["ANTHROPIC_API_KEY"]
MODEL    = "claude-sonnet-4-6"
DATA_DIR = Path(r"C:\DEV\RAG_14_CFR_Part_25\data\part25")
OUT_DIR  = Path(r"C:\DEV\RAG_14_CFR_Part_25\output\artigos")
TMPL     = Path(r"C:\DEV\RAG_14_CFR_Part_25\src\llm\templates\template_artigo.html")

OUT_DIR.mkdir(exist_ok=True)
client = anthropic.Anthropic(api_key=API_KEY)

# ── Carregar dados do corpus ──────────────────────────────────────────────────

def get_dados(secao: str) -> dict:
    pat_sec = re.compile(r'^' + re.escape(secao) + r'(?:[^0-9]|$)')

    # FAR — dedup por emenda, pegar versão com mais texto
    far, seen = [], {}
    with open(DATA_DIR / "far_sections.jsonl", encoding="utf-8") as f:
        for line in f:
            try:
                r = json.loads(line)
                sec = str(r.get("section",""))
                if pat_sec.match(sec):
                    amdt = str(r.get("amendment",""))
                    chars = len(str(r.get("rule_text","")))
                    if amdt not in seen or chars > seen[amdt]:
                        seen[amdt] = chars
                        far = [v for v in far if str(v.get("amendment","")) != amdt]
                        far.append(r)
            except: pass

    amdt_ord = {"Initial":0,"25-10":1,"25-23":2,"25-45":3,"25-46":4,"25-54":5,
                "25-72":6,"25-77":7,"25-86":8,"25-96":9,"25-102":10,"25-123":11,
                "25-132":12,"25-146":13,"25-148":14,"25-152":15}
    far.sort(key=lambda x: amdt_ord.get(str(x.get("amendment","")),
             int(str(x.get("amendment","0")).replace("25-","99"))
             if str(x.get("amendment","")).startswith("25-") else 0))

    # SCs
    scs = []
    with open(DATA_DIR / "sc_raw.json", encoding="utf-8") as f:
        for r in json.load(f):
            txt = " ".join([str(r.get("drs:title","")),
                            str(r.get("drs:scfinalSCInfoText","")),
                            str(r.get("drs:scfinalSummary",""))])
            if secao in txt:
                scs.append({"sc": r.get("drs:documentNumber"),
                             "title": r.get("drs:title","")[:80],
                             "make": str(r.get("drs:scfinalMake","")).strip("[]'")[:30],
                             "year": str(r.get("drs:effectiveDate",""))[:4],
                             "summary": str(r.get("drs:scfinalSummary",""))[:300]})

    # ELOS
    elos = []
    with open(DATA_DIR / "elos_index.jsonl", encoding="utf-8") as f:
        for line in f:
            try:
                r = json.loads(line)
                if re.search(r'Sec\.\s*' + re.escape(secao) + r'(?:[^0-9]|$)',
                             str(r.get("cfr_section",""))):
                    elos.append(r)
            except: pass

    # Exemptions
    exs = []
    with open(DATA_DIR / "exemptions_index.jsonl", encoding="utf-8") as f:
        for line in f:
            try:
                r = json.loads(line)
                if re.search(r'(?:^|[\| ])(?:Part )?' + re.escape(secao) + r'(?:[^0-9\.]|$)',
                             str(r.get("cfr_reference",""))):
                    exs.append(r)
            except: pass

    # ACs
    acs = []
    with open(DATA_DIR / "ac_index.jsonl", encoding="utf-8") as f:
        for line in f:
            try:
                r = json.loads(line)
                if secao in str(r.get("cfr_section","")) or secao in str(r.get("ac_number","")):
                    acs.append(r)
            except: pass

    # Policies
    pols = []
    with open(DATA_DIR / "policies_index.jsonl", encoding="utf-8") as f:
        for line in f:
            try:
                r = json.loads(line)
                if secao in str(r.get("cfr_section","")) or \
                   secao in str(r.get("conteudo_policy",""))[:300]:
                    pols.append(r)
            except: pass

    return {"secao":secao, "far":far, "scs":scs, "elos":elos,
            "exemptions":exs, "acs":acs, "policies":pols}


# ── Preparar contexto para o Claude ──────────────────────────────────────────

def build_context(d: dict) -> str:
    far, secao = d["far"], d["secao"]
    sec_num = secao.split(".")[-1]  # ex: "571" de "25.571"

    emendas = ""
    for v in far:
        amdt  = v.get("amendment","?")
        yr    = str(v.get("effective_date",""))[:4]
        txt   = str(v.get("rule_text",""))[:2000]
        nprm  = v.get("nprm_notice","")
        title = v.get("title","")
        emendas += f"\n{'='*60}\nAmdt {amdt} ({yr}) | NPRM: {nprm} | {title}\n{txt}\n"

    scs_ctx = "\n".join(
        f"- {s['sc']} ({s['year']}) [{s['make']}]: {s['title']}\n  {s['summary']}"
        for s in d["scs"][:20])

    elos_ctx = "\n".join(
        f"- {e['finding_number']}: {e.get('subject','')} [{e.get('make','')} · {e.get('model_series','')}]"
        for e in d["elos"][:15])

    # ACs — separar a AC principal (mesmo número da seção) das relacionadas
    ac_principal = None
    acs_outras = []
    for a in d["acs"]:
        num = str(a.get("ac_number",""))
        # AC principal: contém o número da seção no próprio número (ex: AC 25.571-1D)
        if re.search(r'AC\s+' + re.escape(secao), num):
            if a.get("status","").lower() == "current" or ac_principal is None:
                ac_principal = a
        else:
            acs_outras.append(a)

    ac_principal_ctx = ""
    if ac_principal:
        ac_num   = ac_principal.get("ac_number","")
        ac_yr    = str(ac_principal.get("issue_date",""))[:4]
        ac_subj  = ac_principal.get("subject","")
        ac_texto = str(ac_principal.get("conteudo_ac",""))[:3000]
        ac_url   = ac_principal.get("source_url","")
        ac_principal_ctx = f"""
AC PRINCIPAL (MoC vigente): {ac_num} ({ac_yr})
Assunto: {ac_subj}
URL: {ac_url}
Excerto do texto:
{ac_texto}
"""

    acs_ctx = "\n".join(
        f"- {a['ac_number']} ({str(a.get('issue_date',''))[:4]}) [{a.get('status','')}]: {a.get('subject','')}"
        for a in acs_outras[:15])

    # CAR 4b — antecessor (seção com mesmo número no CAR)
    car_ctx = f"""
CAR 4b ANTECESSOR: O §4b.{sec_num} do Civil Aeronautics Manual 4b era o antecessor direto.
Foi recodificado para §{secao} pela Final Rule FR Doc. 64-13261 (dezembro 1964),
que criou o 14 CFR Part 25. O texto original foi herdado quase literalmente do CAR 4b.
"""

    return f"""SEÇÃO: §{secao}

{car_ctx}

EMENDAS ({len(far)} versões — em ordem cronológica):
{emendas}

SPECIAL CONDITIONS ({len(d['scs'])} total):
{scs_ctx}

ELOS ({len(d['elos'])} total):
{elos_ctx}

{ac_principal_ctx}

OUTRAS ADVISORY CIRCULARS RELACIONADAS ({len(acs_outras)}):
{acs_ctx}

ESTATÍSTICAS: {len(far)} emendas · {len(d['scs'])} SCs · {len(d['elos'])} ELOS · {len(d['exemptions'])} Exemptions · {len(d['acs'])} ACs · {len(d['policies'])} Policies"""


# ── Gerar HTML via Claude ─────────────────────────────────────────────────────

SYSTEM_PROMPT = """Você é um especialista sênior em certificação aeronáutica 14 CFR Part 25 e redator técnico de excelência. Escreve para engenheiros e especialistas — linguagem densa, analítica, precisa. Sem jargão desnecessário, sem simplificação excessiva.

Seu output é SEMPRE HTML puro seguindo exatamente o template fornecido. Nunca use markdown. Nunca adicione explicações fora do HTML."""


def gerar_html(dados: dict, template: str) -> str:
    ctx = build_context(dados)
    secao = dados["secao"]
    far = dados["far"]

    # Pré-calcular valores simples
    n_em  = len(far)
    n_sc  = len(dados["scs"])
    n_el  = len(dados["elos"])
    n_ex  = len(dados["exemptions"])
    n_ac  = len(dados["acs"])
    ano_i = str(far[0].get("effective_date",""))[:4] if far else "1965"
    ano_f = str(far[-1].get("effective_date",""))[:4] if far else "2023"
    ancestral = f"CAM 4b §4b.{secao.split('.')[1]}" if far else "—"

    # Timeline rows
    tl_rows = ""
    for v in far:
        amdt = str(v.get("amendment",""))
        yr   = str(v.get("effective_date",""))[:4]
        curr = v.get("is_current") or v.get("status","").lower() == "current"
        tag  = '<span class="tag teal" style="font-size:8px;padding:1px 5px">VIGENTE</span>' if curr else ""
        tl_rows += f'<div class="tl-row"><span class="tl-amdt">{amdt}</span><span class="tl-year">{yr}</span>{tag}</div>\n'

    # CAR 4b: ano e seção
    sec_num  = secao.split(".")[-1]
    ano_car  = "1962"  # CAR 4b era de 1962
    car_secao = f"CAM 4b §4b.{sec_num} (1962)"

    # Timeline rows — inclui CAR 4b como primeiro item
    tl_rows = '''<div class="tl-item">
      <div class="tl-year">1962</div>
      <div class="tl-dot big teal"></div>
      <div class="tl-badge teal">CAM 4b §4b.''' + sec_num + ''' · antecessor</div>
    </div>\n'''
    for v in far:
        amdt = str(v.get("amendment",""))
        yr   = str(v.get("effective_date",""))[:4]
        curr = v.get("is_current") or v.get("status","").lower() == "current"
        if curr:
            badge_cls = "teal"
            extra = " · VIGENTE"
        else:
            badge_cls = "gray" if amdt == "Initial" else ""
            extra = ""
        dot_cls = "big teal" if (curr or amdt == "Initial") else ""
        tl_rows += f'''<div class="tl-item">
      <div class="tl-year">{yr}</div>
      <div class="tl-dot {dot_cls}"></div>
      <div class="tl-badge {badge_cls}">{amdt}{extra}</div>
    </div>\n'''

    # Template base com valores simples já preenchidos
    tmpl_base = (template
        .replace("{{SECAO}}", secao)
        .replace("{{N_EMENDAS}}", str(n_em))
        .replace("{{N_SCS}}", str(n_sc))
        .replace("{{N_ELOS}}", str(n_el))
        .replace("{{N_EXS}}", str(n_ex))
        .replace("{{N_ACS}}", str(n_ac))
        .replace("{{ANO_INICIAL}}", ano_i)
        .replace("{{ANO_FINAL}}", ano_f)
        .replace("{{ANO_CAR}}", ano_car)
        .replace("{{ANCESTRAL}}", car_secao)
        .replace("{{TIMELINE_ROWS}}", tl_rows)
        .replace("{{COVER_SUB}}", "")  # será preenchido pelo Claude via LEAD
    )

    # ── CHAMADA 1: LEAD + NÚCLEO + SEÇÕES DE EMENDAS ─────────────────────────
    prompt1 = f"""Você vai gerar partes do HTML de um artigo técnico sobre §{secao} do 14 CFR Part 25.
Escreva em PORTUGUÊS BRASILEIRO, tom analítico e denso, para engenheiros de certificação.

DADOS:
{ctx}

GERE EXATAMENTE 3 blocos separados por ===BLOCO===:

===BLOCO===LEAD
Um parágrafo de abertura (3-4 frases) sobre o que §{secao} regula, sua posição singular no Part 25, e o que torna sua evolução histórica relevante. Sem HTML — texto puro.

===BLOCO===EVOLUCAO_INTRO
Um parágrafo analítico (3-5 frases) resumindo as forças que moldaram a evolução do requisito ao longo das emendas — eventos históricos, avanços tecnológicos, harmonizações. Sem HTML — texto puro.

===BLOCO===NUCLEO
O trecho do texto regulatório que permaneceu estável em todas as versões desde {ano_i}. Use HTML com <em> para itálico. Ex: <em>"The airplane must be safely controllable..."</em>

===BLOCO===SECOES_EMENDAS
Antes das emendas, gere OBRIGATORIAMENTE uma seção sobre o CAR 4b antecessor (número 0):

<div class="section">
  <div class="section-header">
    <span class="section-num">0</span>
    <h2>Ancestral: CAM 4b §4b.{{sec_num_placeholder}} (1962)</h2>
  </div>
  <p>Explique o antecessor CAR 4b: o que estabelecia, como foi recodificado para §{secao} em 1964/1965, e o que foi herdado ou modificado na recodificação.</p>
  <div class="nprm-box">
    <div class="nprm-label">Final Rule FR Doc. 64-13261 · Docket 5066 · dezembro 1964</div>
    A recodificação do CAR 4b para 14 CFR Part 25 através do NPRM 64-28 criou §{secao} a partir de §4b.XXX. O texto foi herdado com mínimas alterações.
  </div>
  <div class="quote navy">
    <em>"Trecho do texto CAR 4b original quando disponível."</em>
    <div class="quote-source">CAM 4b §4b.XXX · texto original CAA/CAB</div>
  </div>
</div>

Em seguida, gere UMA seção por emenda, seguindo EXATAMENTE este padrão para CADA uma:

<div class="section">
  <div class="section-header">
    <span class="section-num">N</span>
    <h2>Título descritivo da emenda (ano)</h2>
  </div>
  <p>Análise: o que mudou, por que, qual o contexto histórico. Mínimo 2 parágrafos por emenda.</p>
  <div class="nprm-box">
    <div class="nprm-label">NPRM XX-XX · Docket XXXXX · ano</div>
    O que o NPRM propôs e como foi finalizado na regra.
  </div>
  <div class="quote teal">
    <em>"Trecho representativo do texto regulatório desta versão."</em>
    <div class="quote-source">§{secao}, Amdt XX-XX · texto original FAA</div>
  </div>
  <div class="delta">
    <div class="delta-before"><div class="delta-label">ANTES</div>O que a versão anterior estabelecia.</div>
    <div class="delta-after"><div class="delta-label">MUDANÇA ESSENCIAL</div>O que esta emenda introduziu.</div>
  </div>
</div>

Gere uma seção para CADA uma das {n_em} emendas: {", ".join(str(v.get("amendment","")) for v in far)}

IMPORTANTE: Retorne APENAS os 3 blocos com os separadores ===BLOCO===. Sem markdown, sem explicações."""

    print("  Chamada 1: LEAD + NÚCLEO + EMENDAS...")
    resp1 = client.messages.create(
        model=MODEL, max_tokens=16000, temperature=0.3,
        system=SYSTEM_PROMPT,
        messages=[{"role": "user", "content": prompt1}]
    )
    raw1 = resp1.content[0].text.strip()
    print(f"  Chamada 1 retornou: {len(raw1):,} chars")

    # Parsear blocos
    blocos = {}
    for parte in raw1.split("===BLOCO==="):
        parte = parte.strip()
        if not parte: continue
        nl = parte.find("\n")
        key = parte[:nl].strip() if nl > 0 else parte
        val = parte[nl+1:].strip() if nl > 0 else ""
        blocos[key] = val

    lead           = blocos.get("LEAD", "")
    evolucao_intro = blocos.get("EVOLUCAO_INTRO", "")
    nucleo         = blocos.get("NUCLEO", "")
    secoes_emendas = blocos.get("SECOES_EMENDAS", "")

    # ── CHAMADA 2: PANORAMA SC/ELOS/EXEMPTIONS ────────────────────────────────
    scs_lista = "\n".join(f"- {s['sc']} ({s['year']}) [{s['make']}]: {s['title']}" for s in dados["scs"][:25])
    elos_lista = "\n".join(f"- {e['finding_number']}: {e.get('subject','')[:60]} [{e.get('make','')[:25]} · {e.get('model_series','')[:30]}]" for e in dados["elos"][:15])
    exs_lista = "\n".join(f"- Nº {e['exemption_number']} ({str(e.get('effective_date',''))[:4]}) {e.get('company_name','')} [{e.get('disposition','')}]" for e in dados["exemptions"][:15])

    prompt2 = f"""Gere o bloco HTML de panorama regulatório para §{secao} do 14 CFR Part 25.
Escreva em PORTUGUÊS BRASILEIRO, tom analítico, para engenheiros de certificação.

SPECIAL CONDITIONS ({n_sc} total):
{scs_lista}

ELOS ({n_el} total):
{elos_lista}

EXEMPTIONS ({n_ex} total):
{exs_lista}

Gere HTML usando estas classes CSS (já definidas no CSS do artigo):
- .pan-block.teal / .amber / .purple / .navy — blocos de análise com borda colorida
- .pan-block-head — título do bloco
- .pan-block-body — texto analítico
- .chips / .chip.teal / .chip.amber / .chip.gray — tags de documentos
- .sec-title — título de seção (ex: "Special Conditions — temas dominantes")

Estrutura esperada:
<p>Parágrafo introdutório analisando os padrões gerais em SCs, ELOS e Exemptions para §{secao}.</p>

<div class="sec-title">Special Conditions — temas dominantes</div>
<div class="pan-block teal">
  <div class="pan-block-head">Tema 1 (N SCs)</div>
  <div class="pan-block-body">Análise do tema, por que surgiu, quais aeronaves.</div>
  <div class="chips">
    <span class="chip teal">SC-XXX (ano)</span>
  </div>
</div>
[... mais blocos de SCs ...]

<div class="sec-title">ELOS — equivalência aceita pela FAA</div>
[... blocos de ELOS ...]

<div class="sec-title">Exemptions — padrão dominante</div>
[... blocos de Exemptions ...]

IMPORTANTE: Retorne APENAS o HTML. Sem markdown, sem explicações."""

    # ── CHAMADA 3: ADVISORY CIRCULARS ────────────────────────────────────────
    # Identificar AC principal (mesmo nome da seção)
    ac_principal = None
    for a in dados["acs"]:
        num = str(a.get("ac_number",""))
        if re.search(r'AC\s+' + re.escape(secao), num):
            if a.get("status","").lower() == "current" or ac_principal is None:
                ac_principal = a

    ac_todas = "\n".join(
        f"- {a['ac_number']} ({str(a.get('issue_date',''))[:4]}) [{a.get('status','')}]: {a.get('subject','')}"
        for a in dados["acs"])

    ac_texto_principal = str(ac_principal.get("conteudo_ac",""))[:4000] if ac_principal else ""
    ac_num_principal = ac_principal.get("ac_number","") if ac_principal else f"AC {secao}-1"

    prompt3 = f"""Gere uma seção HTML sobre Advisory Circulars relacionadas ao §{secao} do 14 CFR Part 25.
Escreva em PORTUGUÊS BRASILEIRO, tom analítico e denso.

AC PRINCIPAL (MoC vigente): {ac_num_principal}
Texto da AC principal:
{ac_texto_principal}

TODAS AS ACs RELACIONADAS:
{ac_todas}

Gere HTML usando as classes CSS do artigo (.section, .section-header, .section-num, .nprm-box, .quote, .pan-block, .chips, .chip):

<div class="section">
  <div class="section-header">
    <span class="section-num" style="background:var(--teal)">AC</span>
    <h2>Advisory Circulars — Meios de Cumprimento</h2>
  </div>
  <p>Parágrafo explicando o papel das ACs como MoC para §{secao} e a estrutura da cadeia de ACs ao longo do tempo.</p>

  <!-- AC principal com análise rica -->
  <div class="nprm-box">
    <div class="nprm-label">{ac_num_principal} — AC vigente · MoC principal para §{secao}</div>
    Explicação do que esta AC define como método aceitável de compliance.
  </div>
  <div class="quote teal">
    <em>"Excerto relevante do texto da AC principal sobre como demonstrar compliance."</em>
    <div class="quote-source">{ac_num_principal} · texto original FAA</div>
  </div>

  <!-- Outras ACs relacionadas -->
  <p>Parágrafo sobre as demais ACs relacionadas e seus contextos específicos.</p>
  <div class="pan-block navy">
    <div class="pan-block-head">Cadeia histórica de ACs</div>
    <div class="pan-block-body">Análise da evolução das ACs acompanhando as emendas do requisito.</div>
    <div class="chips">
      [chips com cada AC relevante usando <span class="chip navy">AC número (ano)</span>]
    </div>
  </div>
</div>

IMPORTANTE: Use excertos REAIS do texto da AC principal fornecido acima. Retorne APENAS o HTML."""

    print("  Chamada 3: ACs...")
    resp3 = client.messages.create(
        model=MODEL, max_tokens=3000, temperature=0.3,
        system=SYSTEM_PROMPT,
        messages=[{"role": "user", "content": prompt3}]
    )
    acs_html = resp3.content[0].text.strip()
    acs_html = re.sub(r'^```html\s*', '', acs_html)
    acs_html = re.sub(r'\s*```$', '', acs_html)
    print(f"  Chamada 3 retornou: {len(acs_html):,} chars")

    print("  Chamada 2: PANORAMA...")
    resp2 = client.messages.create(
        model=MODEL, max_tokens=4000, temperature=0.3,
        system=SYSTEM_PROMPT,
        messages=[{"role": "user", "content": prompt2}]
    )
    panorama = resp2.content[0].text.strip()
    panorama = re.sub(r'^```html\s*', '', panorama)
    panorama = re.sub(r'\s*```$', '', panorama)
    print(f"  Chamada 2 retornou: {len(panorama):,} chars")

    # ── MONTAR HTML FINAL ─────────────────────────────────────────────────────
    html = (tmpl_base
        .replace("{{LEAD}}", lead)
        .replace("{{COVER_SUB}}", lead[:180] + "..." if len(lead) > 180 else lead)
        .replace("{{EVOLUCAO_INTRO}}", evolucao_intro)
        .replace("{{NUCLEO_TEXTUAL}}", nucleo)
        .replace("{{SECOES_EMENDAS}}", secoes_emendas + "\n" + acs_html)
        .replace("{{PANORAMA_BLOCO}}", panorama)
    )

    return html


# ── Main ──────────────────────────────────────────────────────────────────────

def main():
    secao = sys.argv[1] if len(sys.argv) > 1 else "25.571"
    print(f"\nGerando artigo §{secao}...")

    # Carregar template
    if not TMPL.exists():
        print(f"ERRO: template não encontrado em {TMPL}")
        sys.exit(1)
    template = TMPL.read_text(encoding="utf-8")

    # Coletar dados
    print("  Coletando dados do corpus...")
    d = get_dados(secao)
    print(f"  FAR:{len(d['far'])} SCs:{len(d['scs'])} ELOS:{len(d['elos'])} "
          f"Exs:{len(d['exemptions'])} ACs:{len(d['acs'])} Pols:{len(d['policies'])}")

    # Gerar HTML
    html = gerar_html(d, template)

    # Salvar
    out = OUT_DIR / f"artigo_{secao.replace('.','_')}.html"
    out.write_text(html, encoding="utf-8")
    print(f"  ✅ Salvo: {out} ({len(html):,} chars)")


if __name__ == "__main__":
    main()