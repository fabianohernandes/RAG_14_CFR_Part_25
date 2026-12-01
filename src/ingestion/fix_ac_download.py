"""
fix_ac_download.py
------------------
Corrige o ac_index.jsonl reprocessando ACs com texto errado.
Usa doc_guid no nome do arquivo para garantir unicidade.

Problema: múltiplos registros com mesmo mainDocumentDownloadURL
ou mesmo safe_num causaram extração de texto errado.

Solução: renomear arquivos com GUID e reextrair texto correto.
"""

import os, re, json, time, logging
from pathlib import Path

import requests, pdfplumber
from bs4 import BeautifulSoup

OUT_RAW      = Path(r"C:\DEV\RAG_14_CFR_Part_25\data\part25\ac_raw")
OUT_METADATA = Path(r"C:\DEV\RAG_14_CFR_Part_25\data\part25\ac_metadata.json")
OUT_JSONL    = Path(r"C:\DEV\RAG_14_CFR_Part_25\data\part25\ac_index.jsonl")
AC_RAW_JSON  = Path(r"C:\DEV\RAG_14_CFR_Part_25\data\part25\ac_raw.json")

API_KEY  = os.environ.get("DRS_API_KEY", os.environ["DRS_API_KEY"])
POPPLER  = r"C:\Program Files\poppler-26.02.0\Library\bin"
TESS_CMD = r"C:\Program Files\Tesseract-OCR\tesseract.exe"
RATE     = 1.5

logging.basicConfig(level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s",
    handlers=[logging.FileHandler("ac_fix.log", encoding="utf-8"), logging.StreamHandler()])
log = logging.getLogger(__name__)

SESSION = requests.Session()
SESSION.headers.update({"x-api-key": API_KEY})

def extract_pdf(path):
    try:
        with pdfplumber.open(path) as pdf:
            return "\n\n".join(p.extract_text() for p in pdf.pages if p.extract_text())
    except Exception as e:
        log.error(f"PDF error {path.name}: {e}")
        return ""

def extract_html(data):
    try:
        soup = BeautifulSoup(data, "html.parser")
        for t in soup(["script","style","nav","header","footer"]): t.decompose()
        return "\n".join(l for l in soup.get_text("\n", strip=True).splitlines() if l.strip())
    except: return ""

def fetch(url, guid, filename):
    """Baixa usando GUID no nome do arquivo."""
    ext = Path(filename).suffix.lower() if filename else ".pdf"
    out = OUT_RAW / f"{guid}{ext}"

    if out.exists() and out.stat().st_size > 0:
        log.debug(f"  Cache: {out.name}")
        return extract_pdf(out) if ext == ".pdf" else extract_html(out.read_bytes())

    try:
        r = SESSION.get(url, timeout=60)
        r.raise_for_status()
        ct = r.headers.get("Content-Type","")
        if "application/pdf" in ct or r.content[:4] == b"%PDF":
            out = OUT_RAW / f"{guid}.pdf"
            out.write_bytes(r.content)
            log.info(f"  PDF: {out.name} ({len(r.content)//1024}KB)")
            return extract_pdf(out)
        if "html" in ct:
            out = OUT_RAW / f"{guid}.html"
            out.write_bytes(r.content)
            log.info(f"  HTML: {out.name}")
            return extract_html(r.content)
        out.write_bytes(r.content)
        return extract_pdf(out) if ext==".pdf" else extract_html(r.content)
    except Exception as e:
        log.error(f"  Fetch error {url}: {e}")
        return ""

def main():
    # Carregar raw da API
    raw_docs = json.loads(AC_RAW_JSON.read_text(encoding="utf-8"))
    raw_by_guid = {d["documentGuid"]: d for d in raw_docs}

    # Carregar JSONL atual
    linhas = []
    with open(OUT_JSONL, encoding="utf-8") as f:
        for line in f:
            try: linhas.append(json.loads(line))
            except: pass

    log.info(f"Total no JSONL: {len(linhas)}")

    # Identificar problemáticos: texto vazio ou texto com 52187 chars (conteúdo errado da 25.629-1C)
    TEXTO_ERRADO_SIZE = 52187
    problematicos = [o for o in linhas
                     if not o.get("conteudo_ac","").strip()
                     or len(o.get("conteudo_ac","")) == TEXTO_ERRADO_SIZE]

    log.info(f"Problemáticos (vazio ou texto duplicado): {len(problematicos)}")

    corrigidos = 0
    for obj in problematicos:
        guid = obj.get("doc_guid")
        ac   = obj.get("ac_number","?")
        raw  = raw_by_guid.get(guid,{})
        url  = raw.get("mainDocumentDownloadURL") or obj.get("download_url","")
        fn   = raw.get("mainDocumentFileName") or obj.get("filename","")

        log.info(f"Reprocessando: {ac} | {guid}")

        if not url:
            log.warning(f"  Sem URL: {ac}")
            continue

        texto = fetch(url, guid, fn)
        if texto:
            obj["conteudo_ac"] = texto
            corrigidos += 1
            log.info(f"  OK: {len(texto)} chars")
        else:
            log.warning(f"  Vazio: {ac}")

        time.sleep(RATE)

    log.info(f"Corrigidos: {corrigidos}/{len(problematicos)}")

    # Reescrever JSONL
    with open(OUT_JSONL, "w", encoding="utf-8") as f:
        for obj in linhas:
            f.write(json.dumps(obj, ensure_ascii=False) + "\n")

    # Atualizar metadata
    meta = {o["doc_guid"]: {k:v for k,v in o.items() if k!="conteudo_ac"}
            for o in linhas if o.get("doc_guid")}
    with open(OUT_METADATA, "w", encoding="utf-8") as f:
        json.dump(list(meta.values()), f, ensure_ascii=False, indent=2)

    log.info("✅ Fix concluído.")
    log.info(f"   JSONL: {OUT_JSONL}")

if __name__ == "__main__":
    main()
