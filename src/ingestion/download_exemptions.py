"""
download_exemptions.py
----------------------
Baixa documentos Exemptions do DRS/FAA referentes ao Part 25.

Filtro: Regulation/CFR Reference contém referência a §25.xxx ou Part 25
Fonte:  Exemption.xlsx
Fluxo:
  1. GET /api/browse/documents/summaryguiddocview/{GUID} → doc_id interno
  2. GET /api/content/alf/{doc_id}                      → PDF ou HTML
  3. Extrai texto (pdfplumber para PDF, BeautifulSoup para HTML)

Saída:
  data\part25\exemptions_raw\          → PDFs/HTMLs
  data\part25\exemptions_metadata.json → metadados únicos (sem conteudo)
  data\part25\exemptions_index.jsonl   → índice completo com conteudo_exemption

Resume automático: reprocessa entradas com conteudo_exemption vazio.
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
import openpyxl

# ── Configuração ──────────────────────────────────────────────────────────────
XLSX_PATH    = Path(r"C:\DEV\RAG_14_CFR_Part_25\data\part25\inputs\Exemption.xlsx")
OUT_RAW      = Path(r"C:\DEV\RAG_14_CFR_Part_25\data\part25\exemptions_raw")
OUT_METADATA = Path(r"C:\DEV\RAG_14_CFR_Part_25\data\part25\exemptions_metadata.json")
OUT_JSONL    = Path(r"C:\DEV\RAG_14_CFR_Part_25\data\part25\exemptions_index.jsonl")

BASE_URL     = "https://drs.faa.gov"
SUMMARY_EP   = BASE_URL + "/api/browse/documents/summaryguiddocview/{guid}"
CONTENT_EP   = BASE_URL + "/api/content/alf/{doc_id}"

# !! Atualizar quando expirar (~12h) — copiar do DevTools → Request Headers → jwt
JWT_TOKEN    = os.environ.get("DRS_JWT", "")

RATE_LIMIT   = 1.5

# ── Setup ─────────────────────────────────────────────────────────────────────

log = logging.getLogger(__name__)

SESSION = requests.Session()
SESSION.headers.update({
    "User-Agent":        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
    "Accept":            "application/json, text/plain, */*",
    "jwt":               JWT_TOKEN,
    "user":              "G",
    "if-modified-since": "0",
    "Referer":           BASE_URL + "/browse/EXEMPTION/doctypeDetails",
})

# ── Helpers ───────────────────────────────────────────────────────────────────

def is_part25(ref: str) -> bool:
    if not ref:
        return False
    return bool(re.search(r'(?:^|[\| ])(?:Part )?25[.\s(]', str(ref)))


def parse_exemption(raw: str) -> tuple:
    s = str(raw).strip()
    num = s.split("#")[0].strip()
    m = re.search(r"excelExternalWindow/(FAA[A-Z0-9 ]+\.0001)", s)
    guid = m.group(1) if m else None
    return num, guid


def xlsx_to_records(xlsx_path: Path) -> list:
    wb = openpyxl.load_workbook(xlsx_path, read_only=True)
    ws = wb.active
    rows = list(ws.iter_rows(values_only=True))
    headers = [str(h).strip() for h in rows[0]]
    records = []
    for row in rows[1:]:
        rec = dict(zip(headers, row))
        if not is_part25(str(rec.get("Regulation/CFR Reference") or "")):
            continue
        raw_num = str(rec.get("Exemption Number") or "")
        num, guid = parse_exemption(raw_num)
        rec["exemption_number"] = num
        rec["guid"] = guid
        records.append(rec)
    log.info(f"Exemptions Part 25: {len(records)}")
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


def fetch_content(doc_id: str, out_path_base: Path) -> tuple:
    """
    Baixa o conteúdo e retorna (caminho_salvo, texto_extraído).
    Trata PDF e HTML automaticamente pelo Content-Type.
    """
    url = CONTENT_EP.format(doc_id=doc_id)
    try:
        resp = SESSION.get(url, timeout=60)
        resp.raise_for_status()
        ct = resp.headers.get("Content-Type", "")

        # ── PDF ──────────────────────────────────────────────────────────────
        if "application/pdf" in ct or resp.content[:4] == b"%PDF":
            out_path = out_path_base.with_suffix(".pdf")
            if not (out_path.exists() and out_path.stat().st_size > 0):
                out_path.write_bytes(resp.content)
                log.info(f"  PDF: {out_path.name} ({len(resp.content)//1024} KB)")
            texto = extract_pdf_text(out_path)
            return out_path, texto

        # ── HTML ─────────────────────────────────────────────────────────────
        if "html" in ct or resp.content[:5] in (b"<html", b"<!DOC", b"<HTML"):
            out_path = out_path_base.with_suffix(".html")
            html_bytes = resp.content
            if not (out_path.exists() and out_path.stat().st_size > 0):
                out_path.write_bytes(html_bytes)
                log.info(f"  HTML: {out_path.name} ({len(html_bytes)//1024} KB)")
            texto = extract_html_text(html_bytes)
            return out_path, texto

        log.warning(f"  Content-Type inesperado '{ct}' para doc_id={doc_id}")
        return None, ""

    except Exception as e:
        log.error(f"  Erro fetch {doc_id}: {e}")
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
        # Remove scripts, styles e navegação
        for tag in soup(["script", "style", "nav", "header", "footer"]):
            tag.decompose()
        text = soup.get_text(separator="\n", strip=True)
        # Limpar linhas em branco excessivas
        lines = [l for l in text.splitlines() if l.strip()]
        return "\n".join(lines)
    except Exception as e:
        log.error(f"  Erro extração HTML: {e}")
        return ""


def build_meta(rec: dict, doc_id: str, doc_name: str) -> dict:
    return {
        "doc_type":         "EXEMPTION",
        "exemption_number": rec.get("exemption_number"),
        "guid":             rec.get("guid"),
        "doc_id":           doc_id,
        "doc_name":         doc_name,
        "cfr_reference":    rec.get("Regulation/CFR Reference"),
        "company_name":     rec.get("Company Name"),
        "disposition":      rec.get("Disposition"),
        "expiration_date":  str(rec.get("Expiration Date") or ""),
        "effective_date":   str(rec.get("Effective Date") or ""),
        "docket_number":    rec.get("Docket Number"),
        "service_office":   rec.get("Service/Office"),
        "opr":              rec.get("Office of Primary Responsibility"),
        "petitioner_name":  rec.get("Petitioner Name"),
        "equipment":        rec.get("Equipment"),
        "petition_date":    str(rec.get("Petition Date") or ""),
        "car_reference":    rec.get("CAR Reference"),
        "sfar_reference":   rec.get("SFAR Reference"),
        "source_url":       BASE_URL + f"/browse/excelExternalWindow/{rec.get('guid')}?modalOpened=true",
    }


# ── Metadata index ────────────────────────────────────────────────────────────

def load_metadata_index() -> dict:
    if OUT_METADATA.exists():
        with open(OUT_METADATA, encoding="utf-8") as f:
            data = json.load(f)
        return {item["guid"]: item for item in data if item.get("guid")}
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
            logging.FileHandler("exemptions_download.log", encoding="utf-8"),
            logging.StreamHandler(),
        ]
    )


def main():
    from src.ingestion.descartes_drs import excluded_guids, normalized_guid
    from utils.config import get_config
    _setup_output()
    records = xlsx_to_records(XLSX_PATH)
    excluded = excluded_guids(get_config(), 'EXEMPTION')
    records = [r for r in records if r.get("guid") and normalized_guid(r['guid']) not in excluded]
    log.info(f"Com GUID: {len(records)}")

    # Resume: já processados COM conteúdo
    processados = set()
    reprocessar = set()  # processados mas sem conteúdo (HTML não tratado)
    if OUT_JSONL.exists():
        with open(OUT_JSONL, encoding="utf-8") as f:
            for line in f:
                try:
                    obj = json.loads(line)
                    guid = obj.get("guid")
                    if not guid:
                        continue
                    if obj.get("conteudo_exemption", "").strip():
                        processados.add(guid)
                    else:
                        reprocessar.add(guid)  # vazio → reprocessar
                except:
                    pass

    log.info(f"Já processados com conteúdo: {len(processados)}")
    log.info(f"Para reprocessar (conteúdo vazio): {len(reprocessar)}")

    meta_index = load_metadata_index()

    # Pendentes = nunca processados + reprocessar
    pendentes = [r for r in records if r["guid"] not in processados]
    log.info(f"Pendentes (novos + reprocessar): {len(pendentes)}")

    # Reescrever JSONL sem as entradas que serão reprocessadas
    if reprocessar:
        log.info("Reconstruindo JSONL — removendo entradas vazias para reprocessamento...")
        linhas_ok = []
        with open(OUT_JSONL, encoding="utf-8") as f:
            for line in f:
                try:
                    obj = json.loads(line)
                    if obj.get("guid") not in reprocessar:
                        linhas_ok.append(line)
                except:
                    linhas_ok.append(line)
        with open(OUT_JSONL, "w", encoding="utf-8") as f:
            f.writelines(linhas_ok)
        log.info(f"JSONL reconstruído: {len(linhas_ok)} linhas mantidas")

    with open(OUT_JSONL, "a", encoding="utf-8") as jsonl_out:
        for i, rec in enumerate(pendentes, 1):
            guid   = rec["guid"]
            num    = rec["exemption_number"]
            log.info(f"[{i}/{len(pendentes)}] {num} | {guid}")

            # Passo 1: doc_id
            doc_id, doc_name = get_doc_id(guid)
            if not doc_id:
                log.warning(f"  Sem doc_id — pulando {num}")
                continue

            # Passo 2: baixar e extrair (PDF ou HTML)
            safe_num = re.sub(r'\s+', '_', num.strip())
            out_base = OUT_RAW / safe_num
            _, conteudo = fetch_content(doc_id, out_base)

            if not conteudo:
                log.warning(f"  Conteúdo vazio: {num}")

            # Passo 3: metadados
            meta = build_meta(rec, doc_id, doc_name)
            meta_index[guid] = meta
            save_metadata_index(meta_index)

            # Passo 4: JSONL
            jsonl_out.write(json.dumps({**meta, "conteudo_exemption": conteudo}, ensure_ascii=False) + "\n")
            jsonl_out.flush()

            time.sleep(RATE_LIMIT)

    log.info("✅ Concluído.")
    log.info(f"   PDFs/HTMLs: {OUT_RAW}")
    log.info(f"   Metadata:   {OUT_METADATA}  ({len(meta_index)} docs)")
    log.info(f"   JSONL:      {OUT_JSONL}")


if __name__ == "__main__":
    main()
