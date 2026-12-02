"""
fix_policies_meta.py
--------------------
Corrige o policies_index.jsonl e policies_metadata.json adicionando
os campos específicos das AIR Policies que não estavam no parse_doc original:
  - policy_type  (drs:airPolicyType)
  - order_number (drs:airPolicyOrderNumber)
  - cancels      (drs:airPolicyCancels)
  - cancelled_by (drs:airPolicyCanceledBy)

Também reprocessa entradas com conteudo_policy vazio (PDFs escaneados via OCR).
"""

import os, re, json, time, logging
from pathlib import Path

import requests, pdfplumber
from bs4 import BeautifulSoup

OUT_RAW      = Path(r"C:\DEV\RAG_14_CFR_Part_25\data\part25\policies_raw")
OUT_METADATA = Path(r"C:\DEV\RAG_14_CFR_Part_25\data\part25\policies_metadata.json")
OUT_JSONL    = Path(r"C:\DEV\RAG_14_CFR_Part_25\data\part25\policies_index.jsonl")
RAW_JSON     = Path(r"C:\DEV\RAG_14_CFR_Part_25\data\part25\policies_raw.json")

API_KEY      = os.environ.get("DRS_API_KEY", "")
POPPLER_PATH = r"C:\Program Files\poppler-26.02.0\Library\bin"
TESS_CMD     = r"C:\Program Files\Tesseract-OCR\tesseract.exe"
RATE         = 1.5

log = logging.getLogger(__name__)

SESSION = requests.Session()
SESSION.headers.update({"x-api-key": API_KEY})


def clean_list(v):
    if isinstance(v, list):
        return [x for x in v if x and x != "_EMPTY_"]
    return [v] if v and v != "_EMPTY_" else []


def first(v):
    items = clean_list(v) if isinstance(v, list) else ([v] if v else [])
    return items[0] if items else None


def parse_doc(doc: dict) -> dict:
    """Parse completo com todos os campos específicos de AIR_POLICY."""
    return {
        "doc_type":       "AIR_POLICY",
        "policy_number":  doc.get("drs:documentNumber") or doc.get("drs:docID"),
        "doc_guid":       doc.get("documentGuid"),
        "subject":        doc.get("drs:title") or doc.get("drs:subject"),
        "status":         doc.get("drs:status"),
        "policy_type":    doc.get("drs:airPolicyType"),           # novo
        "order_number":   clean_list(doc.get("drs:airPolicyOrderNumber")),  # novo
        "cancels":        clean_list(doc.get("drs:airPolicyCancels")),       # novo
        "cancelled_by":   doc.get("drs:airPolicyCanceledBy"),               # novo
        "cfr_part":       clean_list(doc.get("drs:partNumber")),
        "cfr_section":    clean_list(doc.get("drs:sectionNumber")),
        "cfr_subpart":    clean_list(doc.get("drs:subPart")),
        "issue_date":     doc.get("drs:effectiveDate") or doc.get("drs:approvalDate"),
        "last_reviewed":  doc.get("drs:lastReviewedDate"),
        "change_desc":    doc.get("drs:changeDesc") or doc.get("drs:comments"),
        "service_office": first(doc.get("drs:documentOwner")),
        "opr":            first(doc.get("drs:primaryRespOffice")),
        "standards":      doc.get("drs:standards"),
        "ab_reference":   doc.get("drs:ABReference"),
        "ad_reference":   doc.get("drs:ADReference"),
        "car_reference":  doc.get("drs:CARReference"),
        "exemption_ref":  doc.get("drs:EXReference"),
        "sfar_reference": doc.get("drs:SFARReference"),
        "filename":       doc.get("mainDocumentFileName"),
        "download_url":   doc.get("mainDocumentDownloadURL"),
        "source_url":     doc.get("documentURL", ""),
        "has_attachment": doc.get("hasMoreAttachments", False),
        "modified_date":  doc.get("docLastModifiedDate"),
    }


def extract_pdf(path: Path) -> str:
    try:
        with pdfplumber.open(path) as pdf:
            return "\n\n".join(p.extract_text() for p in pdf.pages if p.extract_text())
    except Exception as e:
        log.error(f"  PDF error {path.name}: {e}")
        return ""


def ocr_pdf(path: Path) -> str:
    try:
        import pytesseract
        from pdf2image import convert_from_path
        pytesseract.pytesseract.tesseract_cmd = TESS_CMD
        images = convert_from_path(str(path), dpi=300, poppler_path=POPPLER_PATH)
        pages = [pytesseract.image_to_string(img, lang="eng") for img in images]
        return "\n\n".join(p.strip() for p in pages if p.strip())
    except Exception as e:
        log.error(f"  OCR error {path.name}: {e}")
        return ""


def fetch_and_extract(url: str, guid: str, filename: str) -> str:
    """Baixa e extrai texto — tenta OCR se PDF vazio."""
    if not url:
        return ""
    ext = Path(filename).suffix.lower() if filename else ".pdf"
    out = OUT_RAW / f"{guid}{ext}"

    if not (out.exists() and out.stat().st_size > 0):
        try:
            r = SESSION.get(url, timeout=60)
            r.raise_for_status()
            ct = r.headers.get("Content-Type", "")
            if "application/pdf" in ct or r.content[:4] == b"%PDF":
                out = OUT_RAW / f"{guid}.pdf"
            elif "html" in ct:
                out = OUT_RAW / f"{guid}.html"
            out.write_bytes(r.content)
            log.info(f"  Baixado: {out.name} ({len(r.content)//1024} KB)")
        except Exception as e:
            log.error(f"  Fetch error: {e}")
            return ""

    if out.suffix == ".pdf":
        txt = extract_pdf(out)
        if not txt:
            log.info(f"  Tentando OCR: {out.name}")
            txt = ocr_pdf(out)
        return txt

    try:
        soup = BeautifulSoup(out.read_bytes(), "html.parser")
        for t in soup(["script","style","nav","header","footer"]): t.decompose()
        return "\n".join(l for l in soup.get_text("\n",strip=True).splitlines() if l.strip())
    except:
        return ""


def _setup_output():
    """Inicializa saídas apenas na execução do downloader legado."""
    logging.basicConfig(level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
        handlers=[logging.FileHandler("policies_fix.log", encoding="utf-8"),
                  logging.StreamHandler()])


def main():
    _setup_output()
    # Carregar raw da API
    raw_docs = json.loads(RAW_JSON.read_text(encoding="utf-8"))
    raw_by_guid = {d["documentGuid"]: d for d in raw_docs}
    log.info(f"Raw docs: {len(raw_docs)}")

    # Carregar JSONL atual
    linhas = []
    with open(OUT_JSONL, encoding="utf-8") as f:
        for line in f:
            try: linhas.append(json.loads(line))
            except: pass
    log.info(f"JSONL atual: {len(linhas)} entradas")

    # 1. Atualizar metadados com campos novos
    atualizados_meta = 0
    for obj in linhas:
        guid = obj.get("doc_guid")
        raw = raw_by_guid.get(guid, {})
        if not raw:
            continue
        # Adicionar campos novos
        obj["policy_type"]  = raw.get("drs:airPolicyType")
        obj["order_number"] = clean_list(raw.get("drs:airPolicyOrderNumber"))
        obj["cancels"]      = clean_list(raw.get("drs:airPolicyCancels"))
        obj["cancelled_by"] = raw.get("drs:airPolicyCanceledBy")
        atualizados_meta += 1

    log.info(f"Metadados atualizados: {atualizados_meta}")

    # 2. Reprocessar entradas com conteudo_policy vazio
    vazios = [o for o in linhas if not o.get("conteudo_policy","").strip()]
    log.info(f"Entradas vazias para reprocessar: {len(vazios)}")

    corrigidos = 0
    for obj in vazios:
        guid = obj.get("doc_guid")
        num  = obj.get("policy_number","?")
        raw  = raw_by_guid.get(guid, {})
        url  = raw.get("mainDocumentDownloadURL","")
        fn   = raw.get("mainDocumentFileName","")

        log.info(f"Reprocessando: {num} | {guid}")
        txt = fetch_and_extract(url, guid, fn)
        if txt:
            obj["conteudo_policy"] = txt
            corrigidos += 1
            log.info(f"  OK: {len(txt)} chars")
        else:
            obj["conteudo_policy"] = "CORRUPTED"
            log.warning(f"  Vazio/corrompido: {num}")

        time.sleep(RATE)

    log.info(f"Corrigidos: {corrigidos}/{len(vazios)}")

    # 3. Reescrever JSONL
    with open(OUT_JSONL, "w", encoding="utf-8") as f:
        for obj in linhas:
            f.write(json.dumps(obj, ensure_ascii=False) + "\n")

    # 4. Reescrever metadata (sem conteudo)
    meta = {o["doc_guid"]: {k:v for k,v in o.items() if k != "conteudo_policy"}
            for o in linhas if o.get("doc_guid")}
    with open(OUT_METADATA, "w", encoding="utf-8") as f:
        json.dump(list(meta.values()), f, ensure_ascii=False, indent=2)

    log.info("✅ Fix concluído.")
    log.info(f"   JSONL:    {OUT_JSONL}")
    log.info(f"   Metadata: {OUT_METADATA}")


if __name__ == "__main__":
    main()
