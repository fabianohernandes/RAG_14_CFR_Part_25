#!/usr/bin/env python3
"""
Capturador definitivo do 14 CFR Part 25 - v2
=============================================
Incorpora todas as regras descobertas na investigacao:

  * Hierarquia uniforme: container_type/id/name (Subpart OU Appendix)
  * Limpeza: descarta secao 0.0 e a Initial duplicada errada (1965-01-02)
  * _id unico mesmo com colisao secao@amendment (inclui data efetiva)
  * Appendices convivem no mesmo indice (Opcao 1: fiel a FAA, 2 eras)
  * A25/B25 graficos: sem rule_text, marcados is_graphic + guarda URL
  * Vinculos NPRM / Final Rule extraidos por regex (validados)

Gera:
  data/part25/far_sections.jsonl   (1 por secao+emenda)
  data/part25/far_catalog.jsonl    (1 por secao, linha do tempo)
  data/part25/far_relacoes.jsonl   (arestas FAR->NPRM / FAR->FinalRule)
  data/part25/far_part25_raw.json  (bruto, backup)

Uso:
    python capture_part25.py
"""

import os
import re
import json
import time
import requests
from collections import defaultdict
from datetime import datetime

API_KEY = os.environ.get("DRS_API_KEY", "COLE_SUA_KEY_AQUI")
BASE = "https://drs.faa.gov/api/drs/data-pull"
HEADERS = {"x-api-key": API_KEY}
PART = "25"

OUT_DIR = "data/part25"
F_SECTIONS = os.path.join(OUT_DIR, "far_sections.jsonl")
F_CATALOG = os.path.join(OUT_DIR, "far_catalog.jsonl")
F_RELACOES = os.path.join(OUT_DIR, "far_relacoes.jsonl")
F_RAW = os.path.join(OUT_DIR, "far_part25_raw.json")
PAGE = 750

RE_NPRM = re.compile(r'Notice No\.\s*([\w-]+);\s*Issued on\s*(\d{2}/\d{2}/\d{2,4})')
RE_FR = re.compile(r'Docket No\.\s*([\w-]+);\s*Issued on\s*(\d{2}/\d{2}/\d{2,4})')

DESCARTAR_SECOES = {"0.0"}
DESCARTAR_INITIAL_DUP = {("25.333", "1965-01-02")}
DESCARTAR_FINAL_RULE_DOCKET = {"28417"}
SECOES_GRAFICAS = {"A25", "B25"}


def first(v):
    if isinstance(v, list):
        return v[0] if v else None
    return v


def iso_date(d):
    if not d:
        return None
    try:
        mm, dd, yy = d.split("/")
        yy = int(yy)
        if yy < 100:
            yy = 1900 + yy if yy > 30 else 2000 + yy
        return f"{yy:04d}-{int(mm):02d}-{int(dd):02d}"
    except Exception:
        return None


def section_num(section_str):
    m = re.search(r'25\.(\d+)', section_str or "")
    if m:
        return round(25 + int(m.group(1)) / 1000, 3)
    return None


def amdt_seq(amdt):
    if not amdt:
        return None
    if str(amdt).lower() == "initial":
        return 0
    m = re.search(r'-(\d+)', str(amdt))
    return int(m.group(1)) if m else None


def parse_nprm(text):
    if not text:
        return None, None
    m = RE_NPRM.search(text)
    return (m.group(1), iso_date(m.group(2))) if m else (None, None)


def parse_fr(text):
    if not text:
        return None, None
    m = RE_FR.search(text)
    return (m.group(1), iso_date(m.group(2))) if m else (None, None)


def parse_container(subpart):
    if not subpart:
        return None, None, None
    s = subpart.strip()
    m = re.match(r'Subpart\s+([A-Z])\s*[-\u2013]\s*(.+)', s)
    if m:
        return "Subpart", m.group(1), m.group(2).strip()
    m = re.match(r'Appendix\s+([A-Z])\b', s, re.I)
    if m:
        letra = m.group(1).upper()
        resto = s[m.end():].strip()
        resto = re.sub(r'^(to|TO)\s+Part\s+25\s*', '', resto).strip()
        resto = re.sub(r'^[-\u2013]+\s*', '', resto).strip()
        return "Appendix", letra, (resto or None)
    return None, None, s


def fetch_all():
    url = f"{BASE}/FAR/filtered"
    todos, offset = [], 0
    while True:
        payload = {"offset": offset, "documentFilters": {"drs:documentNumber": [PART]}}
        r = None
        for t in range(3):
            r = requests.post(url, headers=HEADERS, json=payload, timeout=180)
            if r.status_code == 200:
                break
            print(f"   offset {offset}: HTTP {r.status_code}, retry {t+1}/3")
            time.sleep(2)
        if not r or r.status_code != 200:
            print(f"   FALHA no offset {offset}")
            break
        data = r.json()
        s = data.get("summary", {})
        docs = data.get("documents", [])
        todos.extend(docs)
        print(f"   offset {offset}: +{len(docs)} ({len(todos)}/{s.get('totalItems')})")
        if not s.get("hasMoreItems"):
            break
        offset += PAGE
        time.sleep(0.3)
    return todos


def build_doc(d):
    section = (first(d.get("drs:sectionNumber")) or "").replace("Sec. ", "").replace("Sec ", "").strip()
    amdt = first(d.get("drs:farAmendmentNumber"))
    if not section or not amdt:
        return None, "sem_secao_ou_amdt"
    if section in DESCARTAR_SECOES:
        return None, "secao_descartada"
    eff = d.get("drs:effectiveDate")
    if (section, eff) in DESCARTAR_INITIAL_DUP:
        return None, "initial_duplicada"

    ctype, cid, cname = parse_container(first(d.get("drs:subPart")))
    nprm_notice, nprm_issued = parse_nprm(d.get("drs:farNPRMActions"))
    fr_docket, fr_issued = parse_fr(d.get("drs:farFinalRuleActions"))
    status = d.get("drs:status")
    rule_text = d.get("drs:farSectionRule")
    is_graphic = section in SECOES_GRAFICAS

    doc = {
        "_id": f"{section}@{amdt}",
        "_eff_for_id": eff,
        "container_type": ctype,
        "container_id": cid,
        "container_name": cname,
        "part": d.get("drs:documentNumber"),
        "part_name": d.get("drs:farPartName"),
        "subject_group": d.get("drs:farSubjectGroup"),
        "section": section,
        "section_num": section_num(section),
        "is_appendix": ctype == "Appendix",
        "is_graphic": is_graphic,
        "is_reserved": bool(d.get("drs:title") and "reserved" in str(d.get("drs:title")).lower()),
        "amendment": amdt,
        "amendment_seq": amdt_seq(amdt),
        "is_initial": str(amdt).lower() == "initial",
        "effective_date": eff,
        "status": status,
        "is_current": status == "Current",
        "title": d.get("drs:title"),
        "rule_text": rule_text,
        "has_text": bool(rule_text),
        "comments": d.get("drs:comments"),
        "nprm_notice": nprm_notice,
        "nprm_issued": nprm_issued,
        "final_rule_docket": fr_docket,
        "final_rule_issued": fr_issued,
        "doc_guid": d.get("documentGuid"),
        "document_url": d.get("documentURL"),
        "download_url": d.get("mainDocumentDownloadURL"),
        "modified_date": d.get("docLastModifiedDate"),
    }
    return doc, "ok"


def resolve_ids(sections):
    grupos = defaultdict(list)
    for s in sections:
        grupos[s["_id"]].append(s)
    for _id, grupo in grupos.items():
        if len(grupo) > 1:
            for s in grupo:
                s["_id"] = f"{s['section']}@{s['amendment']}#{s.get('_eff_for_id') or 'na'}"
    for s in sections:
        s.pop("_eff_for_id", None)


def enrich_container_names(sections):
    nomes = {}
    for s in sections:
        if s["container_id"] and s["container_name"]:
            nomes.setdefault((s["container_type"], s["container_id"]), s["container_name"])
    for s in sections:
        if s["container_id"] and not s["container_name"]:
            s["container_name"] = nomes.get((s["container_type"], s["container_id"]))


def main():
    if API_KEY == "COLE_SUA_KEY_AQUI":
        print("Defina a key (DRS_API_KEY)")
        raise SystemExit(1)
    os.makedirs(OUT_DIR, exist_ok=True)

    print("=" * 70)
    print(f"CAPTURA DEFINITIVA v2 - 14 CFR Part {PART}")
    print("=" * 70)
    print(f"Inicio: {datetime.now():%Y-%m-%d %H:%M:%S}\n")

    print("1) Baixando FAR Part 25...")
    raw = fetch_all()
    with open(F_RAW, "w", encoding="utf-8") as f:
        json.dump(raw, f, ensure_ascii=False)
    print(f"   bruto: {len(raw)}")

    print("\n2) Transformando...")
    sections, motivos = [], defaultdict(int)
    for d in raw:
        doc, motivo = build_doc(d)
        motivos[motivo] += 1
        if doc:
            sections.append(doc)
    resolve_ids(sections)
    enrich_container_names(sections)
    print(f"   docs validos: {len(sections)}")
    print(f"   descartes: {dict(motivos)}")
    with open(F_SECTIONS, "w", encoding="utf-8") as f:
        for s in sections:
            f.write(json.dumps(s, ensure_ascii=False) + "\n")

    print("\n3) Catalogo...")
    por_secao = defaultdict(list)
    for s in sections:
        por_secao[s["section"]].append(s)
    catalog = []
    for sec, vs in por_secao.items():
        vs = sorted(vs, key=lambda x: x["effective_date"] or "")
        cur = next((v for v in vs if v["is_current"]), vs[-1])
        catalog.append({
            "_id": sec, "section": sec, "section_num": cur["section_num"],
            "title": cur["title"], "container_type": cur["container_type"],
            "container_id": cur["container_id"], "container_name": cur["container_name"],
            "subject_group": cur["subject_group"],
            "is_appendix": cur["is_appendix"], "is_graphic": cur["is_graphic"],
            "current_amendment": cur["amendment"], "n_versions": len(vs),
            "versions": [
                {"amdt": v["amendment"], "eff": v["effective_date"],
                 "status": v["status"], "nprm": v["nprm_notice"]} for v in vs
            ],
        })
    catalog.sort(key=lambda x: (x["section_num"] is None, x["section_num"] or 0, x["section"]))
    with open(F_CATALOG, "w", encoding="utf-8") as f:
        for c in catalog:
            f.write(json.dumps(c, ensure_ascii=False) + "\n")
    print(f"   secoes: {len(catalog)}")

    print("\n4) Relacoes...")
    relacoes = []
    for s in sections:
        if s["nprm_notice"]:
            relacoes.append({"origem_tipo": "FAR", "origem_id": s["_id"],
                             "relacao": "motivada_por", "destino_tipo": "NPRM",
                             "destino_id": s["nprm_notice"], "fonte": "drs:farNPRMActions"})
        if s["final_rule_docket"] and s["final_rule_docket"] not in DESCARTAR_FINAL_RULE_DOCKET:
            relacoes.append({"origem_tipo": "FAR", "origem_id": s["_id"],
                             "relacao": "promulgada_por", "destino_tipo": "FINAL_RULE",
                             "destino_id": s["final_rule_docket"], "fonte": "drs:farFinalRuleActions"})
    with open(F_RELACOES, "w", encoding="utf-8") as f:
        for r in relacoes:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    print(f"   relacoes: {len(relacoes)}")

    print("\n" + "=" * 70)
    print("RESUMO")
    print("=" * 70)
    apx = [s for s in sections if s["is_appendix"]]
    graf = [s for s in sections if s["is_graphic"]]
    sem_txt = [s for s in sections if not s["has_text"]]
    print(f"  docs secao+emenda: {len(sections)}")
    print(f"  secoes unicas:     {len(catalog)}")
    print(f"  appendices (docs): {len(apx)}")
    print(f"  graficos (A/B):    {len(graf)} -> {[s['_id'] for s in graf]}")
    print(f"  sem rule_text:     {len(sem_txt)} -> {sorted(set(s['section'] for s in sem_txt))}")
    print(f"  relacoes:          {len(relacoes)}")
    print(f"\nFim: {datetime.now():%Y-%m-%d %H:%M:%S}")

    print("\n--- 25.25 (catalogo) ---")
    ex = next((c for c in catalog if c["section"] == "25.25"), None)
    print(json.dumps(ex, indent=2, ensure_ascii=False))
    print("\n--- Appendix H (catalogo, 2 eras) ---")
    exh = [c for c in catalog if c["container_id"] == "H" and c["is_appendix"]]
    for c in exh:
        print(f"  {c['section']:8} ({c['n_versions']} vers) cur={c['current_amendment']} :: {c['title']}")


if __name__ == "__main__":
    main()
