"""
fix_exemptions_ocr.py
---------------------
Reprocessa Exemptions com conteudo_exemption vazio por falta de OCR.
Usa pdf2image + pytesseract para PDFs escaneados.
Marca corrompidos com flag específica.

Casos conhecidos:
  - PDFs sem OCR: 13048A, 10868A, 10199A, 17064, 10387, 3469
  - Corrompido:   7779B
"""

import json
import logging
from pathlib import Path

import pytesseract
from pdf2image import convert_from_path

# ── Configuração ──────────────────────────────────────────────────────────────
OUT_RAW   = Path(r"C:\DEV\RAG_14_CFR_Part_25\data\part25\exemptions_raw")
OUT_JSONL = Path(r"C:\DEV\RAG_14_CFR_Part_25\data\part25\exemptions_index.jsonl")
OUT_META  = Path(r"C:\DEV\RAG_14_CFR_Part_25\data\part25\exemptions_metadata.json")

# Ajustar se Tesseract não estiver no PATH
pytesseract.pytesseract.tesseract_cmd = r"C:\Program Files\Tesseract-OCR\tesseract.exe"

CORROMPIDOS = {"7779B"}
SEM_OCR     = {"13048A", "10868A", "10199A", "17064", "10387", "3469"}

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s",
    handlers=[
        logging.FileHandler("exemptions_ocr.log", encoding="utf-8"),
        logging.StreamHandler(),
    ]
)
log = logging.getLogger(__name__)

# ── OCR ───────────────────────────────────────────────────────────────────────

POPPLER_PATH = r"C:\Program Files\poppler-26.02.0\Library\bin"

def ocr_pdf(pdf_path: Path) -> str:
    try:
        log.info(f"  OCR: {pdf_path.name}")
        images = convert_from_path(str(pdf_path), dpi=300, poppler_path=POPPLER_PATH)
        pages = []
        for i, img in enumerate(images, 1):
            text = pytesseract.image_to_string(img, lang="eng")
            if text.strip():
                pages.append(text.strip())
            log.debug(f"    Página {i}: {len(text)} chars")
        result = "\n\n".join(pages)
        log.info(f"  OCR concluído: {len(result)} chars em {len(pages)} páginas")
        return result
    except Exception as e:
        log.error(f"  Erro OCR {pdf_path.name}: {e}")
        return ""

# ── Main ──────────────────────────────────────────────────────────────────────

def main():
    # Carregar JSONL
    linhas = []
    with open(OUT_JSONL, encoding="utf-8") as f:
        for line in f:
            try:
                linhas.append(json.loads(line))
            except:
                pass

    log.info(f"JSONL carregado: {len(linhas)} entradas")

    atualizados = 0
    for i, obj in enumerate(linhas):
        num = obj.get("exemption_number", "").strip()

        # Corrompido
        if num in CORROMPIDOS:
            if obj.get("conteudo_exemption") != "CORRUPTED":
                log.info(f"Marcando corrompido: {num}")
                obj["conteudo_exemption"] = "CORRUPTED"
                atualizados += 1
            continue

        # Sem OCR
        if num in SEM_OCR:
            if obj.get("conteudo_exemption", "").strip():
                log.info(f"Já tem conteúdo: {num} — pulando")
                continue

            # Localizar PDF
            safe_num = num.replace(" ", "_")
            pdf_path = OUT_RAW / f"{safe_num}.pdf"
            if not pdf_path.exists():
                log.warning(f"PDF não encontrado: {pdf_path}")
                continue

            texto = ocr_pdf(pdf_path)
            if texto:
                obj["conteudo_exemption"] = texto
                atualizados += 1
            else:
                log.warning(f"OCR retornou vazio: {num}")

    log.info(f"Entradas atualizadas: {atualizados}")

    if atualizados == 0:
        log.info("Nada a reescrever.")
        return

    # Reescrever JSONL
    with open(OUT_JSONL, "w", encoding="utf-8") as f:
        for obj in linhas:
            f.write(json.dumps(obj, ensure_ascii=False) + "\n")
    log.info(f"JSONL reescrito: {OUT_JSONL}")

    # Atualizar metadata (sem conteudo)
    if OUT_META.exists():
        with open(OUT_META, encoding="utf-8") as f:
            meta_list = json.load(f)
        meta_index = {m["guid"]: m for m in meta_list if m.get("guid")}
        # metadata não tem conteudo — não precisa atualizar
        log.info("Metadata não requer atualização (sem campo conteudo).")

    log.info("✅ OCR fix concluído.")


if __name__ == "__main__":
    main()
