"""
download_ac.py
--------------
Baixa Advisory Circulars (AC) do Part 25 via API oficial DRS/FAA.
Usa x-api-key — sem JWT, sem expiração em 12h.

Inclui TODAS as ACs Part 25 (Current + Historical/Cancelled) — 411 documentos.
Texto extraído do PDF/HTML via mainDocumentDownloadURL.

Saída:
  data\part25\ac_raw\          → PDFs/HTMLs
  data\part25\ac_metadata.json → metadados únicos (sem conteudo)
  data\part25\ac_index.jsonl   → índice completo com conteudo_ac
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
API_KEY  = os.environ.get("DRS_API_KEY", "")
BASE     = "https://drs.faa.gov/api/drs/data-pull"
HEADERS  = {"x-api-key": API_KEY}

OUT_RAW      = Path(r"C:\DEV\RAG_14_CFR_Part_25\data\part25\ac_raw")
OUT_METADATA = Path(r"C:\DEV\RAG_14_CFR_Part_25\data\part25\ac_metadata.json")
OUT_JSONL    = Path(r"C:\DEV\RAG_14_CFR_Part_25\data\part25\ac_index.jsonl")

PAGE_SIZE  = 750
RATE_LIMIT = 1.5

POPPLER_PATH  = r"C:\Program Files\poppler-26.02.0\Library\bin"
TESSERACT_CMD = r"C:\Program Files\Tesseract-OCR\tesseract.exe"

# ── Setup ─────────────────────────────────────────────────────────────────────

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
    """Retorna lista sem _EMPTY_ e None."""
    if isinstance(v, list):
        return [x for x in v if x and x != "_EMPTY_"]
    return [v] if v and v != "_EMPTY_" else []


def fetch_all_ac() -> list:
    """Busca todos os metadados de ACs Part 25 via API oficial."""
    url = f"{BASE}/AC/filtered"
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

    log.info(f"Total ACs capturadas: {len(todos)}")
    return todos


def parse_doc(doc: dict) -> dict:
    """Converte documento bruto da API para formato padrão do projeto."""
    return {
        "doc_type":       "AC",
        "ac_number":      doc.get("drs:documentNumber") or doc.get("drs:docID"),
        "doc_guid":       doc.get("documentGuid"),
        "subject":        doc.get("drs:title"),
        "status":         doc.get("drs:status"),
        "cancels":        clean_list(doc.get("drs:cancels")),
        "cancelled_by":   doc.get("drs:cancelledBy"),
        "change_number":  doc.get("drs:changeNumber"),
        "change_desc":    doc.get("drs:changeDesc") or doc.get("drs:comments"),
        "policy_number":  doc.get("drs:acPolicyNumber"),
        "cfr_part":       clean_list(doc.get("drs:partNumber")),
        "cfr_section":    clean_list(doc.get("drs:sectionNumber")),
        "cfr_subpart":    clean_list(doc.get("drs:subPart")),
        "issue_date":     doc.get("drs:approvalDate"),
        "last_reviewed":  doc.get("drs:lastReviewedDate"),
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


def fetch_content(download_url: str, out_path_base: Path, filename: str) -> tuple:
    """
    Baixa arquivo via mainDocumentDownloadURL.
    Retorna (caminho_salvo, texto_extraído).
    """
    if not download_url:
        return None, ""

    # Determinar extensão pelo filename
    ext = Path(filename).suffix.lower() if filename else ".pdf"
    out_path = out_path_base.with_suffix(ext)

    if out_path.exists() and out_path.stat().st_size > 0:
        log.debug(f"  Já existe: {out_path.name}")
        # Extrair texto do arquivo existente
        if ext == ".pdf":
            return out_path, extract_pdf_text(out_path)
        else:
            return out_path, extract_html_text(out_path.read_bytes())

    try:
        r = SESSION.get(download_url, timeout=60)
        r.raise_for_status()
        ct = r.headers.get("Content-Type", "")

        # Detectar tipo pelo Content-Type se filename não ajudou
        if "application/pdf" in ct or r.content[:4] == b"%PDF":
            out_path = out_path_base.with_suffix(".pdf")
            out_path.write_bytes(r.content)
            log.info(f"  PDF: {out_path.name} ({len(r.content)//1024} KB)")
            return out_path, extract_pdf_text(out_path)

        if "html" in ct:
            out_path = out_path_base.with_suffix(".html")
            out_path.write_bytes(r.content)
            log.info(f"  HTML: {out_path.name} ({len(r.content)//1024} KB)")
            return out_path, extract_html_text(r.content)

        # Tentar pelo filename
        out_path.write_bytes(r.content)
        log.info(f"  Arquivo: {out_path.name} ({len(r.content)//1024} KB)")
        if ext == ".pdf":
            return out_path, extract_pdf_text(out_path)
        return out_path, extract_html_text(r.content)

    except Exception as e:
        log.error(f"  Erro download {download_url}: {e}")
        return None, ""


def extract_pdf_text(pdf_path: Path) -> str:
    try:
        with pdfplumber.open(pdf_path) as pdf:
            pages = [p.extract_text() for p in pdf.pages if p.extract_text()]
            return "\n\n".join(pages)
    except Exception as e:
        log.error(f"  Erro extração PDF {pdf_path.name}: {e}")
        return ""


def extract_html_text(html_bytes: bytes) -> str:
    try:
        soup = BeautifulSoup(html_bytes, "html.parser")
        for tag in soup(["script", "style", "nav", "header", "footer"]):
            tag.decompose()
        lines = [l for l in soup.get_text("\n", strip=True).splitlines() if l.strip()]
        return "\n".join(lines)
    except Exception as e:
        log.error(f"  Erro extração HTML: {e}")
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

def _setup_output():
    """Inicializa saídas apenas na execução do downloader legado."""
    OUT_RAW.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
        handlers=[
            logging.FileHandler("ac_download.log", encoding="utf-8"),
            logging.StreamHandler(),
        ]
    )


def main():
    _setup_output()
    # 1. Buscar metadados via API
    raw_docs = fetch_all_ac()

    # Salvar bruto
    raw_path = OUT_RAW.parent / "ac_raw.json"
    raw_path.write_text(json.dumps(raw_docs, ensure_ascii=False, indent=2), encoding="utf-8")
    log.info(f"Bruto salvo: {raw_path} ({len(raw_docs)} docs)")

    # 2. Resume — guiado pelo doc_guid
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
                    if obj.get("conteudo_ac", "").strip():
                        processados.add(guid)
                    else:
                        reprocessar.add(guid)
                except:
                    pass

    log.info(f"Já processados com conteúdo: {len(processados)}")
    log.info(f"Para reprocessar (vazio): {len(reprocessar)}")

    # Remover entradas vazias do JSONL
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
        log.info(f"JSONL reconstruído: {len(linhas_ok)} linhas mantidas")

    meta_index = load_metadata_index()
    pendentes  = [d for d in raw_docs if d.get("documentGuid") not in processados]
    log.info(f"Pendentes: {len(pendentes)}")

    with open(OUT_JSONL, "a", encoding="utf-8") as jsonl_out:
        for i, raw in enumerate(pendentes, 1):
            guid     = raw.get("documentGuid")
            meta     = parse_doc(raw)
            ac_num   = meta.get("ac_number") or guid
            filename = meta.get("filename") or ""
            dl_url   = meta.get("download_url") or ""

            log.info(f"[{i}/{len(pendentes)}] {ac_num} | {filename}")

            # Baixar e extrair texto
            safe_num = re.sub(r'[^\w\-.]', '_', str(ac_num))
            out_base = OUT_RAW / safe_num
            _, conteudo = fetch_content(dl_url, out_base, filename)

            if not conteudo:
                log.warning(f"  Conteúdo vazio: {ac_num}")

            # Metadados sem conteudo → JSON único
            meta_index[guid] = {k: v for k, v in meta.items() if k != "conteudo_ac"}
            save_metadata_index(meta_index)

            # JSONL com conteudo
            jsonl_out.write(json.dumps({**meta, "conteudo_ac": conteudo}, ensure_ascii=False) + "\n")
            jsonl_out.flush()

            time.sleep(RATE_LIMIT)

    log.info("✅ Download ACs concluído.")
    log.info(f"   Bruto:    {OUT_RAW.parent / 'ac_raw.json'}")
    log.info(f"   Arquivos: {OUT_RAW}")
    log.info(f"   Metadata: {OUT_METADATA}  ({len(meta_index)} docs)")
    log.info(f"   JSONL:    {OUT_JSONL}")


if __name__ == "__main__":
    main()
