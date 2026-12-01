"""
download_policies.py
--------------------
Baixa AIR Policies do Part 25 via API oficial DRS/FAA.
Usa x-api-key — sem JWT, sem expiração.

225 políticas Part 25 (Status=all).

Saída:
  data\part25\policies_raw\          → PDFs/HTMLs
  data\part25\policies_metadata.json → metadados únicos (sem conteudo)
  data\part25\policies_index.jsonl   → índice completo com conteudo_policy
"""

import os
import re
import json
import time
import logging
from pathlib import Path

import requests
import pdfplumber
from bs4 import BeautifulSoup

# ── Configuração ──────────────────────────────────────────────────────────────
API_KEY  = os.environ.get("DRS_API_KEY", os.environ["DRS_API_KEY"])
BASE     = "https://drs.faa.gov/api/drs/data-pull"
HEADERS  = {"x-api-key": API_KEY}

OUT_RAW      = Path(r"C:\DEV\RAG_14_CFR_Part_25\data\part25\policies_raw")
OUT_METADATA = Path(r"C:\DEV\RAG_14_CFR_Part_25\data\part25\policies_metadata.json")
OUT_JSONL    = Path(r"C:\DEV\RAG_14_CFR_Part_25\data\part25\policies_index.jsonl")

PAGE_SIZE  = 750
RATE_LIMIT = 1.5

POPPLER_PATH  = r"C:\Program Files\poppler-26.02.0\Library\bin"
TESSERACT_CMD = r"C:\Program Files\Tesseract-OCR\tesseract.exe"

# ── Setup ─────────────────────────────────────────────────────────────────────
OUT_RAW.mkdir(parents=True, exist_ok=True)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s",
    handlers=[
        logging.FileHandler("policies_download.log", encoding="utf-8"),
        logging.StreamHandler(),
    ]
)
log = logging.getLogger(__name__)

SESSION = requests.Session()
SESSION.headers.update(HEADERS)

# ── Helpers ───────────────────────────────────────────────────────────────────

def first(v):
    if isinstance(v, list):
        items = [x for x in v if x and x != "_EMPTY_"]
        return items[0] if items else None
    return v if v != "_EMPTY_" else None


def clean_list(v):
    if isinstance(v, list):
        return [x for x in v if x and x != "_EMPTY_"]
    return [v] if v and v != "_EMPTY_" else []


def fetch_all_policies() -> list:
    """Busca todos os metadados de AIR Policies Part 25 via API oficial."""
    url = f"{BASE}/AIR_POLICY/filtered"
    todos, offset = [], 0

    while True:
        payload = {
            "offset": offset,
            "documentFilters": {
                "drs:partNumber": ["Part 25"]
            }
        }
        for attempt in range(3):
            try:
                r = SESSION.post(url, json=payload, timeout=120)
                if r.status_code == 200:
                    break
                log.warning(f"HTTP {r.status_code} offset={offset}, tentativa {attempt+1}/3")
                time.sleep(3)
            except Exception as e:
                log.error(f"Erro offset={offset}: {e}")
                time.sleep(3)
        else:
            log.error(f"Falha definitiva no offset {offset}")
            break

        data = r.json()
        summ = data.get("summary", {})
        docs = data.get("documents", [])
        todos.extend(docs)
        log.info(f"offset={offset}: +{len(docs)} ({len(todos)}/{summ.get('totalItems','?')})")

        if not summ.get("hasMoreItems", False):
            break
        offset += PAGE_SIZE
        time.sleep(0.5)

    log.info(f"Total policies capturadas: {len(todos)}")
    return todos


def inspect_first(docs: list):
    """Inspeciona estrutura do primeiro documento para mapear campos."""
    if not docs:
        return
    doc = docs[0]
    log.info("=== CAMPOS DO PRIMEIRO DOCUMENTO ===")
    for k, v in doc.items():
        log.info(f"  {k}: {str(v)[:100]}")


def parse_doc(doc: dict) -> dict:
    """Converte documento bruto para formato padrão — campos ajustados após inspeção."""
    return {
        "doc_type":       "AIR_POLICY",
        "policy_number":  doc.get("drs:documentNumber") or doc.get("drs:docID"),
        "doc_guid":       doc.get("documentGuid"),
        "subject":        doc.get("drs:title") or doc.get("drs:subject"),
        "status":         doc.get("drs:status"),
        "cfr_part":       clean_list(doc.get("drs:partNumber")),
        "cfr_section":    clean_list(doc.get("drs:sectionNumber")),
        "cfr_subpart":    clean_list(doc.get("drs:subPart")),
        "issue_date":     doc.get("drs:approvalDate") or doc.get("drs:effectiveDate"),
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
        "cancels":        clean_list(doc.get("drs:cancels")),
        "cancelled_by":   doc.get("drs:cancelledBy"),
        "filename":       doc.get("mainDocumentFileName"),
        "download_url":   doc.get("mainDocumentDownloadURL"),
        "source_url":     doc.get("documentURL", ""),
        "has_attachment": doc.get("hasMoreAttachments", False),
        "modified_date":  doc.get("docLastModifiedDate"),
    }


def fetch_content(download_url: str, doc_guid: str, filename: str) -> tuple:
    """Baixa arquivo usando GUID no nome para garantir unicidade."""
    if not download_url:
        return None, ""

    ext = Path(filename).suffix.lower() if filename else ".pdf"
    out = OUT_RAW / f"{doc_guid}{ext}"

    if out.exists() and out.stat().st_size > 0:
        log.debug(f"  Cache: {out.name}")
        return out, extract_pdf(out) if ext == ".pdf" else extract_html(out.read_bytes())

    try:
        r = SESSION.get(download_url, timeout=60)
        r.raise_for_status()
        ct = r.headers.get("Content-Type", "")

        if "application/pdf" in ct or r.content[:4] == b"%PDF":
            out = OUT_RAW / f"{doc_guid}.pdf"
            out.write_bytes(r.content)
            log.info(f"  PDF: {out.name} ({len(r.content)//1024} KB)")
            return out, extract_pdf(out)

        if "html" in ct:
            out = OUT_RAW / f"{doc_guid}.html"
            out.write_bytes(r.content)
            log.info(f"  HTML: {out.name} ({len(r.content)//1024} KB)")
            return out, extract_html(r.content)

        # Fallback pelo filename
        out.write_bytes(r.content)
        log.info(f"  Arquivo: {out.name} ({len(r.content)//1024} KB)")
        return out, extract_pdf(out) if ext == ".pdf" else extract_html(r.content)

    except Exception as e:
        log.error(f"  Erro download {download_url}: {e}")
        return None, ""


def extract_pdf(path: Path) -> str:
    try:
        with pdfplumber.open(path) as pdf:
            pages = [p.extract_text() for p in pdf.pages if p.extract_text()]
            return "\n\n".join(pages)
    except Exception as e:
        log.error(f"  Erro PDF {path.name}: {e}")
        return ""


def extract_html(data: bytes) -> str:
    try:
        soup = BeautifulSoup(data, "html.parser")
        for t in soup(["script", "style", "nav", "header", "footer"]):
            t.decompose()
        lines = [l for l in soup.get_text("\n", strip=True).splitlines() if l.strip()]
        return "\n".join(lines)
    except Exception as e:
        log.error(f"  Erro HTML: {e}")
        return ""


# ── Metadata index ────────────────────────────────────────────────────────────

def load_metadata_index() -> dict:
    if OUT_METADATA.exists():
        with open(OUT_METADATA, encoding="utf-8") as f:
            data = json.load(f)
        return {item["doc_guid"]: item for item in data if item.get("doc_guid")}
    return {}


def save_metadata_index(index: dict):
    with open(OUT_METADATA, "w", encoding="utf-8") as f:
        json.dump(list(index.values()), f, ensure_ascii=False, indent=2)


# ── Main ──────────────────────────────────────────────────────────────────────

def main():
    # 1. Buscar metadados
    raw_docs = fetch_all_policies()

    # Inspecionar primeiro doc para validar campos
    inspect_first(raw_docs)

    # Salvar bruto
    raw_path = OUT_RAW.parent / "policies_raw.json"
    raw_path.write_text(json.dumps(raw_docs, ensure_ascii=False, indent=2), encoding="utf-8")
    log.info(f"Bruto salvo: {raw_path} ({len(raw_docs)} docs)")

    # 2. Resume
    processados = set()
    reprocessar = set()
    if OUT_JSONL.exists():
        with open(OUT_JSONL, encoding="utf-8") as f:
            for line in f:
                try:
                    obj = json.loads(line)
                    guid = obj.get("doc_guid")
                    if not guid:
                        continue
                    if obj.get("conteudo_policy", "").strip():
                        processados.add(guid)
                    else:
                        reprocessar.add(guid)
                except:
                    pass

    log.info(f"Já processados: {len(processados)} | Reprocessar: {len(reprocessar)}")

    if reprocessar:
        linhas_ok = []
        with open(OUT_JSONL, encoding="utf-8") as f:
            for line in f:
                try:
                    obj = json.loads(line)
                    if obj.get("doc_guid") not in reprocessar:
                        linhas_ok.append(line)
                except:
                    linhas_ok.append(line)
        with open(OUT_JSONL, "w", encoding="utf-8") as f:
            f.writelines(linhas_ok)
        log.info(f"JSONL reconstruído: {len(linhas_ok)} linhas")

    meta_index = load_metadata_index()
    pendentes  = [d for d in raw_docs if d.get("documentGuid") not in processados]
    log.info(f"Pendentes: {len(pendentes)}")

    with open(OUT_JSONL, "a", encoding="utf-8") as jsonl_out:
        for i, raw in enumerate(pendentes, 1):
            guid     = raw.get("documentGuid")
            meta     = parse_doc(raw)
            pol_num  = meta.get("policy_number") or guid
            filename = meta.get("filename") or ""
            dl_url   = meta.get("download_url") or ""

            log.info(f"[{i}/{len(pendentes)}] {pol_num} | {filename}")

            _, conteudo = fetch_content(dl_url, guid, filename)

            if not conteudo:
                log.warning(f"  Conteúdo vazio: {pol_num}")

            meta_index[guid] = {k: v for k, v in meta.items() if k != "conteudo_policy"}
            save_metadata_index(meta_index)

            jsonl_out.write(json.dumps({**meta, "conteudo_policy": conteudo}, ensure_ascii=False) + "\n")
            jsonl_out.flush()

            time.sleep(RATE_LIMIT)

    log.info("✅ Download Policies concluído.")
    log.info(f"   Bruto:    {OUT_RAW.parent / 'policies_raw.json'}")
    log.info(f"   Arquivos: {OUT_RAW}")
    log.info(f"   Metadata: {OUT_METADATA}  ({len(meta_index)} docs)")
    log.info(f"   JSONL:    {OUT_JSONL}")


if __name__ == "__main__":
    main()
