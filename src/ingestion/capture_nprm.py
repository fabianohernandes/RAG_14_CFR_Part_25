#!/usr/bin/env python3
"""
Capturador de NPRMs do Part 25 - v3 (FINAL)
============================================
Modelo definido apos investigacao exaustiva:
  * cada documento e unico -> _id pelo documentGuid
  * documentos agrupados por DOCKET (entidade-processo de rulemaking)
  * NADA removido (proposta, extensao, withdrawal preservados)
  * is_withdrawal / is_extension (deteccao textual) + is_followup (posicao no docket)
  * data: issue_date; se vazio, FALLBACK extraindo do nprmCitation (data do FR)
  * ligacao FAR<->NPRM por DOCKET (bate 23340<->23340, 100% preenchido)
  * sectionNumber vem vazio no NPRM (0%): vinculo seçao<->NPRM vem do FAR;
    o texto do NPRM (regulatory_text) guardado p/ enriquecimento futuro

Gera:
  data/part25/nprm.jsonl           (1 por documento NPRM)
  data/part25/nprm_dockets.jsonl   (1 por docket, lista de documentos)
  data/part25/nprm_raw.json        (bruto)

Uso:
    python capture_nprm.py
"""
import argparse
import os, re, json
from collections import defaultdict
from datetime import datetime
from src.ingestion.drs_client import DRSClient
from utils.config import get_config

OUT_DIR = get_config()["paths"]["corpus_dir"]
F_NPRM = os.path.join(OUT_DIR, "nprm.jsonl")
F_DOCKETS = os.path.join(OUT_DIR, "nprm_dockets.jsonl")
F_RAW = os.path.join(OUT_DIR, "nprm_raw.json")

MESES = {m: i for i, m in enumerate(
    ["January","February","March","April","May","June","July",
     "August","September","October","November","December"], 1)}
RE_DATA_EXT = re.compile(r'([A-Z][a-z]+)\s+(\d{1,2}),\s+(\d{4})')


def as_list(v):
    return [] if v is None else (v if isinstance(v, list) else [v])


def date_from_citation(cit):
    """Extrai a data do FR da citation: pega a ultima 'Month DD, YYYY'."""
    if not cit:
        return None
    matches = RE_DATA_EXT.findall(cit)
    if not matches:
        return None
    mes, dia, ano = matches[-1]
    if mes not in MESES:
        return None
    return f"{int(ano):04d}-{MESES[mes]:02d}-{int(dia):02d}"


def classify(title, action):
    t = (title or "").lower()
    a = (action or "").lower()
    is_withdrawal = "withdrawal" in t or "withdraw" in a or "withdraw" in t
    is_extension = any(k in t for k in [
        "reopening", "extension", "extend", "comment period", "supplemental", "reopen"])
    return is_withdrawal, is_extension


def fetch_all(limit=None):
    client = DRSClient(get_config())
    try:
        return list(client.iter_documents("NPRM", limit=limit, filters={
            "drs:status": ["Current", "Historical"],
            "drs:partNumber": ["Part 25"],
        }))
    finally:
        client.session.close()


def build_doc(d):
    guid = d.get("documentGuid")
    notice = d.get("drs:documentNumber")
    docket = d.get("drs:nprmDocket")
    title = d.get("drs:title")
    action = d.get("drs:nprmAction")
    citation = d.get("drs:nprmCitation")
    is_wd, is_ext = classify(title, action)

    issue = d.get("drs:nprmIssueDate")
    date_estimated = False
    if not issue:
        issue = date_from_citation(citation)
        date_estimated = bool(issue)

    suppl = " ".join(as_list(d.get("drs:nprmSupplementaryInfo")))
    regtext = d.get("drs:nprmRegulatoryText") or ""
    return {
        "_id": guid,
        "notice_number": notice,
        "docket": docket,
        "status": d.get("drs:status"),
        "title": title,
        "action": action,
        "is_withdrawal": is_wd,
        "is_extension": is_ext,
        "is_followup": False,   # preenchido depois (posicao no docket)
        # conteudo
        "summary": d.get("drs:nprmSummary"),
        "regulatory_text": regtext,
        "supplementary_info": suppl,
        # datas
        "issue_date": issue,
        "date_estimated": date_estimated,   # True se veio da citation
        "publish_date": d.get("drs:nprmPublishDate"),
        "comment_date": d.get("drs:nprmCommentDate"),
        # referencias
        "parts": as_list(d.get("drs:partNumber")),
        "subparts": as_list(d.get("drs:subPart")),
        "sections": [str(x).replace("Sec.", "").strip() for x in as_list(d.get("drs:sectionNumber"))],
        "ad_refs": as_list(d.get("drs:ADReference")),
        "car_refs": as_list(d.get("drs:CARReference")),
        "sfar_refs": as_list(d.get("drs:SFARReference")),
        # citacao
        "citation": citation,
        "page_number": d.get("drs:nprmPageNumber"),
        # rastreabilidade
        "doc_guid": guid,
        "document_url": d.get("documentURL"),
        "download_url": d.get("mainDocumentDownloadURL"),
        "modified_date": d.get("docLastModifiedDate"),
        "_len_regtext": len(regtext),
    }


def mark_followups(docs):
    """Recalcula as flags em memória; o chamador decide o que gravar."""
    # marcar is_followup: dentro de cada docket, documentos apos o 1o (cronologico)
    por_docket = defaultdict(list)
    for d in docs:
        por_docket[d["docket"]].append(d)
    for dock, grupo in por_docket.items():
        grupo_ord = sorted(grupo, key=lambda x: x["issue_date"] or "9999")
        for i, g in enumerate(grupo_ord):
            g["is_followup"] = i > 0



def build_dockets(docs):
    por_docket = defaultdict(list)
    for doc in docs:
        por_docket[doc["docket"]].append(doc)
    dockets = []
    for dock, grupo in por_docket.items():
        grupo_ord = sorted(grupo, key=lambda x: x["issue_date"] or "9999")
        principal = next((g for g in grupo_ord
                          if not g["is_withdrawal"] and not g["is_extension"] and not g["is_followup"]),
                         grupo_ord[0])
        dockets.append({
            "_id": dock, "docket": dock,
            "notice_numbers": sorted(set(g["notice_number"] for g in grupo if g["notice_number"])),
            "subject": principal["title"],
            "parts": principal["parts"],
            "n_documents": len(grupo),
            "has_withdrawal": any(g["is_withdrawal"] for g in grupo),
            "documents": [
                {"guid": g["_id"], "notice": g["notice_number"], "issue": g["issue_date"],
                 "date_estimated": g["date_estimated"], "title": g["title"],
                 "is_withdrawal": g["is_withdrawal"], "is_extension": g["is_extension"],
                 "is_followup": g["is_followup"]}
                for g in grupo_ord
            ],
        })
    dockets.sort(key=lambda x: x["_id"] or "")
    return dockets


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--limit", type=int)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    if args.limit is not None and args.limit < 1:
        parser.error("--limit deve ser maior que zero")

    print("="*70); print("CAPTURA NPRM v3 (FINAL) - Part 25"); print("="*70)
    print(f"Inicio: {datetime.now():%Y-%m-%d %H:%M:%S}\n")

    print("1) Baixando...")
    raw = fetch_all(args.limit)
    if args.dry_run:
        print(f"Dry-run: {len(raw)} documentos, nenhum arquivo gravado")
        return
    os.makedirs(OUT_DIR, exist_ok=True)
    with open(F_RAW, "w", encoding="utf-8") as f:
        json.dump(raw, f, ensure_ascii=False)
    print(f"   bruto: {len(raw)}")

    print("\n2) Transformando...")
    docs = [build_doc(d) for d in raw]

    mark_followups(docs)

    guids = [d["_id"] for d in docs]
    print(f"   documentos: {len(docs)} | guids unicos: {len(set(guids))}")
    with open(F_NPRM, "w", encoding="utf-8") as f:
        for d in docs:
            out = {k: v for k, v in d.items() if not k.startswith("_len")}
            f.write(json.dumps(out, ensure_ascii=False) + "\n")

    print("\n3) Agrupando por docket...")
    dockets = build_dockets(docs)
    with open(F_DOCKETS, "w", encoding="utf-8") as f:
        for dk in dockets:
            f.write(json.dumps(dk, ensure_ascii=False) + "\n")
    print(f"   dockets: {len(dockets)}")

    # resumo
    print("\n"+"="*70); print("RESUMO"); print("="*70)
    wd = [d for d in docs if d["is_withdrawal"]]
    ext = [d for d in docs if d["is_extension"]]
    fup = [d for d in docs if d["is_followup"]]
    est = [d for d in docs if d["date_estimated"]]
    sem_data = [d for d in docs if not d["issue_date"]]
    com_txt = sum(1 for d in docs if d["_len_regtext"] > 0)
    multi = [dk for dk in dockets if dk["n_documents"] > 1]
    print(f"  documentos NPRM:        {len(docs)}")
    print(f"  dockets unicos:         {len(dockets)}")
    print(f"  dockets c/ >1 doc:      {len(multi)}")
    print(f"  withdrawals:            {len(wd)}")
    print(f"  extensions:             {len(ext)}")
    print(f"  follow-ups:             {len(fup)}")
    print(f"  datas estimadas (cit):  {len(est)} -> {[(d['notice_number'],d['issue_date']) for d in est]}")
    print(f"  AINDA sem data:         {len(sem_data)} -> {[d['notice_number'] for d in sem_data]}")
    print(f"  com regulatory_text:    {com_txt}/{len(docs)}")
    print(f"  com docket (ligacao):   {sum(1 for d in docs if d['docket'])}/{len(docs)}")

    print("\n--- Dockets com multiplos documentos (com flags) ---")
    for dk in multi:
        print(f"  {dk['_id']:18} ({dk['n_documents']} docs){'  [WD]' if dk['has_withdrawal'] else ''}")
        for doc in dk["documents"]:
            tags = []
            if doc["is_withdrawal"]: tags.append("WD")
            if doc["is_extension"]: tags.append("EXT")
            if doc["is_followup"]: tags.append("followup")
            if doc["date_estimated"]: tags.append("data~cit")
            tagstr = (" [" + ",".join(tags) + "]") if tags else ""
            print(f"       {doc['issue'] or '????-??-??'} notice={doc['notice']}{tagstr} :: {(doc['title'] or '')[:45]}")

    print(f"\nFim: {datetime.now():%Y-%m-%d %H:%M:%S}")


if __name__ == "__main__":
    main()
