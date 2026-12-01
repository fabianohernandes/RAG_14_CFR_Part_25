#!/usr/bin/env python3
"""
ocr_cam4b.py — OCR v2 das 384 páginas do CAM 4b — com --psm 4 (trata DUAS COLUNAS)
=============================================================
O PDF é imagem pura (confirmado: 0 chars embutidos, 1 imagem/página).
Este script converte cada página em imagem de alta resolução e passa
pelo Tesseract, gerando o texto. Salva progresso a cada página (retomável).

PRÉ-REQUISITOS (instalar no Windows uma vez):
  1. Tesseract OCR:
     - Baixe o instalador: https://github.com/UB-Mannheim/tesseract/wiki
     - Instale (anote o caminho, ex: C:\\Program Files\\Tesseract-OCR\\tesseract.exe)
  2. Poppler (para pdf->imagem):
     - Baixe: https://github.com/oschwartz10612/poppler-windows/releases
     - Extraia e anote o caminho da pasta 'bin'
  3. pip install pdf2image pytesseract pillow

CONFIGURE os dois caminhos abaixo (TESSERACT_EXE e POPPLER_BIN) se necessário.

Uso:
    python ocr_cam4b.py
Saída:
    data/car/CAM_4b_ocr_v2.json   (texto por página)
    data/car/CAM_4b_ocr_v2.txt    (texto corrido, p/ conferência)
"""
import os, json, sys

# ----- CONFIG (ajuste se o instalador pôs em outro lugar) -----
TESSERACT_EXE = r"C:\Program Files\Tesseract-OCR\tesseract.exe"
POPPLER_BIN   = r"C:\ProgramData\Release-26.02.0-0\poppler-26.02.0\Library\bin"
PDF = "data/car/CAM_4b.pdf"
DPI = 300                      # 300 é bom p/ texto; 400 se sair com erros
# --------------------------------------------------------------

OUT_JSON = "data/car/CAM_4b_ocr_v2.json"
OUT_TXT  = "data/car/CAM_4b_ocr_v2.txt"


def setup():
    import pytesseract
    if os.path.exists(TESSERACT_EXE):
        pytesseract.pytesseract.tesseract_cmd = TESSERACT_EXE
    # testa
    try:
        v = pytesseract.get_tesseract_version()
        print(f"   Tesseract {v}")
    except Exception as e:
        print(f"   ⚠ Tesseract não encontrado em {TESSERACT_EXE}")
        print(f"     Ajuste TESSERACT_EXE no topo do script. Erro: {e}")
        sys.exit(1)
    return pytesseract


def carregar_progresso():
    if os.path.exists(OUT_JSON):
        try:
            d = json.load(open(OUT_JSON, encoding="utf-8"))
            return d.get("paginas", {})
        except Exception:
            return {}
    return {}


def main():
    if not os.path.exists(PDF):
        print(f"Não achei {PDF}"); return
    print("="*64); print("OCR CAM 4b — 384 páginas"); print("="*64)

    pytesseract = setup()
    from pdf2image import convert_from_path
    from PIL import Image

    # progresso (retomável)
    feitas = carregar_progresso()
    print(f"   páginas já feitas: {len(feitas)}")

    # converter PDF -> imagens (em lotes para não estourar memória)
    print(f"   convertendo PDF em imagens a {DPI} DPI (pode levar minutos)...")
    LOTE = 20
    # descobrir total
    from pdf2image.pdf2image import pdfinfo_from_path
    info = pdfinfo_from_path(PDF, poppler_path=POPPLER_BIN if os.path.exists(POPPLER_BIN) else None)
    total = info["Pages"]
    print(f"   total de páginas: {total}")

    paginas = dict(feitas)
    for ini in range(1, total+1, LOTE):
        fim = min(ini+LOTE-1, total)
        # pular se o lote todo já foi feito
        if all(str(p) in paginas for p in range(ini, fim+1)):
            continue
        imgs = convert_from_path(PDF, dpi=DPI, first_page=ini, last_page=fim,
                                 poppler_path=POPPLER_BIN if os.path.exists(POPPLER_BIN) else None)
        for offset, img in enumerate(imgs):
            pno = ini + offset
            if str(pno) in paginas:
                continue
            # OCR: psm 6 = bloco uniforme; oem 1 = LSTM
            txt = pytesseract.image_to_string(img, lang="eng", config="--oem 1 --psm 3")  # psm 3 detecta colunas automaticamente (VENCEDOR do teste)
            paginas[str(pno)] = txt
            # salvar progresso a cada página
            json.dump({"file": "CAM_4b.pdf", "dpi": DPI, "total": total, "paginas": paginas},
                      open(OUT_JSON, "w", encoding="utf-8"), ensure_ascii=False)
            if pno % 10 == 0 or pno == total:
                print(f"   OCR página {pno}/{total} ({len(paginas)} prontas)")

    # texto corrido para conferência
    with open(OUT_TXT, "w", encoding="utf-8") as f:
        for p in range(1, total+1):
            f.write(f"\n===== PÁGINA {p} =====\n")
            f.write(paginas.get(str(p), ""))
    chars = sum(len(v) for v in paginas.values())
    print(f"\n   ✓ OCR completo: {len(paginas)} páginas, {chars} chars")
    print(f"   Salvo: {OUT_JSON} e {OUT_TXT}")
    print(f"\n   PRÓXIMO: suba o {OUT_JSON} aqui que eu estruturo em seções 4b.XXX (formato FAR).")


if __name__ == "__main__":
    main()
