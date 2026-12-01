#!/usr/bin/env python3
"""
Capturador de Special Conditions (Final) - Part 25
===================================================
Segue o mesmo padrao do capture_part25.py.

Gera:
  data/part25/sc_sections.jsonl
  data/part25/sc_raw.json

Uso:
    python capture_sc.py
"""

import os, re, json, time, requests
from datetime import datetime

API_KEY = os.environ.get("DRS_API_KEY", "COLE_SUA_KEY_AQUI")
BASE    = "https://drs.faa.gov/api/drs/data-pull"
HEADERS = {"x-api-key": API_KEY}

OUT_DIR    = "data/part25"
F_SECTIONS = os.path.join(OUT_DIR, "sc_sections.jsonl")
F_RAW      = os.path.join(OUT_DIR, "sc_raw.json")
PAGE       = 750

# Regex para extrair referências §25.XXX do texto
RE_SEC25 = re.compile(r'Sec\.\s*25\.(\d+\w*)')


def first(v):
    if isinstance(v, list):
        return v[0] if v else None
    return v


def extract_refs_25(text):
    """Extrai todas as referências §25.XXX únicas do texto."""
    if not text:
        return []
    return sorted(set(f"25.{m}" for m in RE_SEC25.findall(text)))


def fetch_all():
    url = f"{BASE}/SCFINAL/filtered"
    todos, offset = [], 0
    while True:
        payload = {
            "offset": offset,
            "documentFilters": {
                "drs:partNumber": ["Part 25"]
            }
        }
        r = None
        for t in range(3):
            r = requests.post(url, headers=HEADERS, json=payload, timeout=180)
            if r.status_code == 200:
                break
            print(f"   offset {offset}: HTTP {r.status_code}, retry {t+1}/3")
            time.sleep(2)
        if not r or r.status_code != 200:
            print(f"   FALHA no offset {offset}: {r.text[:200] if r else 'sem resposta'}")
            break
        data = r.json()
        s    = data.get("summary", {})
        docs = data.get("documents", [])
        todos.extend(docs)
        print(f"   offset {offset}: +{len(docs)} ({len(todos)}/{s.get('totalItems','?')})")
        if not s.get("hasMoreItems"):
            break
        offset += PAGE
        time.sleep(0.3)
    return todos


def build_doc(d):
    sc_number = first(d.get("drs:documentNumber"))
    if not sc_number:
        return None

    # Texto normativo: sc_info_text é o texto das special conditions em si
    # supplementary é o background/contexto
    # summary é o resumo
    sc_info      = d.get("drs:scfinalSCInfoText") or ""
    supplementary = d.get("drs:scfinalSupplementaryInfo") or ""
    summary      = d.get("drs:scfinalSummary") or ""

    # rule_text = texto normativo principal
    rule_text = sc_info or supplementary or None

    # Extrair referências §25.XXX do texto completo
    texto_completo = f"{sc_info}\n{supplementary}\n{summary}"
    refs_25_texto  = extract_refs_25(texto_completo)

    # Referências dos metadados (drs:sectionNumber — quase sempre vazio)
    sec_refs = d.get("drs:sectionNumber") or []
    if isinstance(sec_refs, str):
        sec_refs = [sec_refs]
    refs_25_meta = [s for s in sec_refs if '25.' in s]

    # Unir as duas fontes
    refs_25 = sorted(set(refs_25_texto + refs_25_meta))

    doc = {
        "_id":          f"SC:{sc_number}",
        "sc_number":    sc_number,
        "doc_type":     "SC",
        "part":         "25",
        "title":        d.get("drs:title"),
        "status":       first(d.get("drs:status")),
        "make":         d.get("drs:scfinalMake"),
        "model":        d.get("drs:scfinalModel"),
        "applicant":    d.get("drs:scfinalApplicant"),
        "docket":       d.get("drs:scfinalDocketNumber"),
        "product_type": first(d.get("drs:scfinalProductType")),
        "effective_date":  d.get("drs:effectiveDate"),
        "issue_date":      d.get("drs:scfinalIssueDate"),
        "publish_date":    d.get("drs:scfinalPublishDate"),
        "comments_close":  d.get("drs:scfinalCommentsCloseDate"),
        # referências cruzadas — combinando metadados + extração do texto
        "ref_part":        d.get("drs:partNumber"),
        "ref_subpart":     d.get("drs:subPart"),
        "ref_cfr_section": sec_refs,
        "ref_cfr_25":      refs_25,      # §25.XXX extraídas do texto + metadados
        "ref_car":         d.get("drs:CARReference"),
        "ref_ab":          d.get("drs:ABReference"),
        "ref_exemption":   d.get("drs:EXReference"),
        "ref_sfar":        d.get("drs:SFARReference"),
        # texto — mapeamento explícito das três camadas
        "summary":         summary or None,
        "supplementary":   supplementary or None,
        "rule_text":       rule_text,    # sc_info_text > supplementary
        "action":          d.get("drs:scfinalAction"),
        "citation":        d.get("drs:scfinalCitation"),
        "has_text":        bool(rule_text),
        # download (disponível mas não necessário — texto já vem nos metadados)
        "doc_guid":        d.get("documentGuid"),
        "document_url":    d.get("documentURL"),
        "download_url":    d.get("mainDocumentDownloadURL"),
        "filename":        d.get("mainDocumentFileName"),
        "has_attachments": d.get("hasMoreAttachments", False),
        "attachments_url": d.get("otherAttachmentDetailsUrl"),
        "modified_date":   d.get("docLastModifiedDate"),
    }
    return doc


def main():
    if API_KEY == "COLE_SUA_KEY_AQUI":
        print("Defina a variavel de ambiente DRS_API_KEY")
        raise SystemExit(1)
    os.makedirs(OUT_DIR, exist_ok=True)

    print("=" * 60)
    print("CAPTURA — Special Conditions (Final) Part 25")
    print("=" * 60)
    print(f"Inicio: {datetime.now():%Y-%m-%d %H:%M:%S}\n")

    print("1) Baixando metadados via API...")
    raw = fetch_all()
    with open(F_RAW, "w", encoding="utf-8") as f:
        json.dump(raw, f, ensure_ascii=False)
    print(f"   bruto salvo: {len(raw)} docs")

    print("\n2) Transformando...")
    sections, sem_id = [], 0
    for d in raw:
        doc = build_doc(d)
        if doc:
            sections.append(doc)
        else:
            sem_id += 1

    with open(F_SECTIONS, "w", encoding="utf-8") as f:
        for s in sections:
            f.write(json.dumps(s, ensure_ascii=False) + "\n")

    # Diagnóstico
    com_texto    = sum(1 for s in sections if s["has_text"])
    com_refs     = sum(1 for s in sections if s["ref_cfr_25"])
    com_download = sum(1 for s in sections if s.get("download_url"))
    # distribuição de fabricantes
    from collections import Counter
    makes = Counter()
    for s in sections:
        for m in (s.get("make") or []):
            makes[m] += 1

    print(f"\n{'='*60}")
    print("RESUMO")
    print(f"{'='*60}")
    print(f"  SCs capturados:        {len(sections)}")
    print(f"  Descartados (sem id):  {sem_id}")
    print(f"  Com rule_text:         {com_texto}")
    print(f"  Com ref §25.XXX:       {com_refs}")
    print(f"  Com download_url:      {com_download}")
    print(f"\n  Top fabricantes:")
    for make, n in makes.most_common(8):
        print(f"    {make}: {n}")
    print(f"\nFim: {datetime.now():%Y-%m-%d %H:%M:%S}")

    if sections:
        print("\n--- Exemplo refs extraídas (primeiro SC com refs) ---")
        ex = next((s for s in sections if s["ref_cfr_25"]), None)
        if ex:
            print(f"  SC: {ex['sc_number']}")
            print(f"  Title: {ex['title'][:60]}")
            print(f"  refs §25: {ex['ref_cfr_25']}")


if __name__ == "__main__":
    main()
