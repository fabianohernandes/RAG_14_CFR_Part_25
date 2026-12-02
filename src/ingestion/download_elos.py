"""
download_elos.py
----------------
Baixa documentos ELOS do DRS/FAA referentes ao Part 25.

Fluxo por documento:
  1. GET /api/browse/documents/summaryguiddocview/{GUID} → doc_id interno
  2. GET /api/content/alf/{doc_id}                      → PDF binário
  3. Extrai texto com pdfplumber → conteudo_elos

Saída:
  data/elos_raw/        → PDFs (1 por documento)
  elos_metadata.json    → metadados de todos os docs (sem conteudo, arquivo único)
  elos_index.jsonl      → índice completo com conteudo_elos (para RAG)
"""
import os

import re
import json
import time
import logging
from pathlib import Path

import requests
import pdfplumber
import openpyxl

# ── Configuração ──────────────────────────────────────────────────────────────
XLSX_PATH     = Path(r"C:\DEV\RAG_14_CFR_Part_25\data\part25\inputs\ELOS.xlsx")
OUT_RAW       = Path(r"C:\DEV\RAG_14_CFR_Part_25\data\part25\elos_raw")
OUT_METADATA  = Path(r"C:\DEV\RAG_14_CFR_Part_25\data\part25\elos_metadata.json")
OUT_JSONL     = Path(r"C:\DEV\RAG_14_CFR_Part_25\data\part25\elos_index.jsonl")

BASE_URL      = "https://drs.faa.gov"
SUMMARY_EP    = BASE_URL + "/api/browse/documents/summaryguiddocview/{guid}"
CONTENT_EP    = BASE_URL + "/api/content/alf/{doc_id}"

# !! Atualizar quando expirar (~12h) — copiar do DevTools → Request Headers → jwt
JWT_TOKEN     = os.environ.get("DRS_JWT", "")

RATE_LIMIT    = 1.5  # segundos entre documentos

# ── Setup ─────────────────────────────────────────────────────────────────────

log = logging.getLogger(__name__)

SESSION = requests.Session()
SESSION.headers.update({
    "User-Agent":        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
    "Accept":            "application/json, text/plain, */*",
    "jwt":               JWT_TOKEN,
    "user":              "G",
    "if-modified-since": "0",
    "Referer":           BASE_URL + "/browse/ELOS/doctypeDetails",
})

# ── Helpers ───────────────────────────────────────────────────────────────────

def parse_finding(raw: str) -> tuple:
    s = str(raw).strip()
    finding = s.split("#")[0].strip()
    m = re.search(r"excelExternalWindow/([A-Za-z0-9]+\.\d+)", s)
    guid = m.group(1) if m else None
    return finding, guid


def xlsx_to_records(xlsx_path: Path) -> list:
    wb = openpyxl.load_workbook(xlsx_path, read_only=True)
    ws = wb.active
    rows = list(ws.iter_rows(values_only=True))
    headers = [str(h).strip() for h in rows[0]]
    records = []
    for row in rows[1:]:
        rec = dict(zip(headers, row))
        if "Part 25" not in str(rec.get("CFR Part Reference") or ""):
            continue
        finding, guid = parse_finding(str(rec.get("Finding Number") or ""))
        rec["finding_number"] = finding
        rec["guid"] = guid
        records.append(rec)
    log.info(f"Registros Part 25: {len(records)}")
    return records


def get_doc_id(guid: str) -> tuple:
    try:
        resp = SESSION.get(SUMMARY_EP.format(guid=guid), timeout=30)
        resp.raise_for_status()
        data = resp.json()
        return data.get("id"), data.get("docName", "")
    except Exception as e:
        log.error(f"  summaryguiddocview {guid}: {e}")
        return None, None


def download_pdf(doc_id: str, out_path: Path) -> bool:
    if out_path.exists() and out_path.stat().st_size > 0:
        log.debug(f"  Já existe: {out_path.name}")
        return True
    try:
        resp = SESSION.get(CONTENT_EP.format(doc_id=doc_id), timeout=60)
        resp.raise_for_status()
        if "application/pdf" in resp.headers.get("Content-Type", "") or resp.content[:4] == b"%PDF":
            out_path.write_bytes(resp.content)
            log.info(f"  PDF: {out_path.name} ({len(resp.content)//1024} KB)")
            return True
        log.warning(f"  Conteúdo inesperado para doc_id={doc_id}")
        return False
    except Exception as e:
        log.error(f"  Erro PDF {doc_id}: {e}")
        return False


def extract_text(pdf_path: Path) -> str:
    try:
        with pdfplumber.open(pdf_path) as pdf:
            pages = [p.extract_text() for p in pdf.pages if p.extract_text()]
            return "\n\n".join(pages)
    except Exception as e:
        log.error(f"  Erro extração {pdf_path.name}: {e}")
        return ""


def build_meta(rec: dict, doc_id: str, doc_name: str) -> dict:
    """Metadados sem conteudo — para o elos_metadata.json."""
    return {
        "doc_type":       "ELOS",
        "finding_number": rec.get("finding_number"),
        "guid":           rec.get("guid"),
        "doc_id":         doc_id,
        "doc_name":       doc_name,
        "subject":        rec.get("Subject"),
        "status":         rec.get("Status"),
        "cfr_part":       rec.get("CFR Part Reference"),
        "cfr_section":    rec.get("CFR Section Reference"),
        "cfr_subpart":    rec.get("CFR Subpart/Appendix Reference"),
        "issue_date":     str(rec.get("Document Issue Date") or ""),
        "service_office": rec.get("Service/Office"),
        "opr":            rec.get("Office of Primary Responsibility"),
        "applicant":      rec.get("Applicant"),
        "make":           rec.get("Make"),
        "model_series":   rec.get("Model/Series"),
        "ab_reference":   rec.get("AB Reference"),
        "ad_reference":   rec.get("AD Reference"),
        "car_reference":  rec.get("CAR Reference"),
        "exemption_ref":  rec.get("Exemption Reference"),
        "sfar_reference": rec.get("SFAR Reference"),
        "comments":       rec.get("Comments"),
        "source_url":     BASE_URL + f"/browse/excelExternalWindow/{rec.get('guid')}?modalOpened=true",
    }


# ── Main ──────────────────────────────────────────────────────────────────────

def load_metadata_index() -> dict:
    """Carrega elos_metadata.json existente como dict keyed por guid."""
    if OUT_METADATA.exists():
        with open(OUT_METADATA, encoding="utf-8") as f:
            data = json.load(f)
        return {item["guid"]: item for item in data if item.get("guid")}
    return {}


def save_metadata_index(index: dict):
    """Salva o dict de metadados como lista JSON."""
    with open(OUT_METADATA, "w", encoding="utf-8") as f:
        json.dump(list(index.values()), f, ensure_ascii=False, indent=2)


def _setup_output():
    """Inicializa saídas apenas na execução do downloader legado."""
    OUT_RAW.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
        handlers=[
            logging.FileHandler("elos_download.log", encoding="utf-8"),
            logging.StreamHandler(),
        ]
    )


def main():
    _setup_output()
    records = xlsx_to_records(XLSX_PATH)
    records = [r for r in records if r.get("guid")]
    log.info(f"Com GUID: {len(records)}")

    # Resume — guiado pelo JSONL (tem conteudo) e metadata (tem metadados)
    processados = set()
    if OUT_JSONL.exists():
        with open(OUT_JSONL, encoding="utf-8") as f:
            for line in f:
                try:
                    obj = json.loads(line)
                    if obj.get("guid"):
                        processados.add(obj["guid"])
                except:
                    pass
    log.info(f"Já processados: {len(processados)}")

    # Carregar metadata index existente
    meta_index = load_metadata_index()

    pendentes = [r for r in records if r["guid"] not in processados]
    log.info(f"Pendentes: {len(pendentes)}")

    with open(OUT_JSONL, "a", encoding="utf-8") as jsonl_out:
        for i, rec in enumerate(pendentes, 1):
            guid    = rec["guid"]
            finding = rec["finding_number"]
            log.info(f"[{i}/{len(pendentes)}] {finding} | {guid}")

            # Passo 1: doc_id interno
            doc_id, doc_name = get_doc_id(guid)
            if not doc_id:
                log.warning(f"  Sem doc_id — pulando {finding}")
                continue

            # Passo 2: baixar PDF
            pdf_path = OUT_RAW / f"{finding}.pdf"
            ok = download_pdf(doc_id, pdf_path)

            # Passo 3: extrair texto
            conteudo = ""
            if ok and pdf_path.exists():
                conteudo = extract_text(pdf_path)
                if not conteudo:
                    log.warning(f"  Texto vazio: {finding}")

            # Passo 4: metadados (sem conteudo) → JSON único
            meta = build_meta(rec, doc_id, doc_name)
            meta_index[guid] = meta
            save_metadata_index(meta_index)  # reescreve o JSON único

            # Passo 5: linha completa (com conteudo) → JSONL
            jsonl_out.write(json.dumps({**meta, "conteudo_elos": conteudo}, ensure_ascii=False) + "\n")
            jsonl_out.flush()

            time.sleep(RATE_LIMIT)

    log.info("✅ Concluído.")
    log.info(f"   PDFs:     {OUT_RAW}")
    log.info(f"   Metadata: {OUT_METADATA}  ({len(meta_index)} docs)")
    log.info(f"   JSONL:    {OUT_JSONL}")


if __name__ == "__main__":
    main()
