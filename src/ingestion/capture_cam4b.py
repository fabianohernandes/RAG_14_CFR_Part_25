#!/usr/bin/env python3
"""
capture_cam4b.py — Baixar o CAM 4b (Civil Aeronautics Manual 4b) já com OCR
===========================================================================
Fonte: faasafety.gov (PDF com texto pesquisável, OCR já feito pela FAA).
O CAM 4b é o MANUAL DE ORIENTAÇÃO da era CAR (o "AC" do CAR 4b) — traz o texto
da regra e/ou o material interpretativo. É o ancestral-orientação da §25.571.

NOTA: CAM 4b != CAR 4b.
  CAR 4b = regulamento (a regra). CAM 4b = manual que explica como cumpri-la.
  Ambos interessam; este script pega o CAM (que veio com texto pronto).

Passos:
  1. Baixar o PDF da URL faasafety.gov
  2. Extrair texto (pdfplumber) — confirmar que NÃO é escaneado
  3. Procurar a seção de fadiga/fail-safe/structure (ancestral da 25.571)
  4. Salvar texto por página para garimpo posterior

Uso:
    python capture_cam4b.py
"""
import os, re, json, requests

URL = "https://www.faasafety.gov/files/gslac/library/documents/2018/Oct/163828/Civil%20Aeronautics%20Manual%204b.pdf"
OUT_DIR = "data/car"
PDF_PATH = os.path.join(OUT_DIR, "CAM_4b.pdf")
TXT_PATH = os.path.join(OUT_DIR, "CAM_4b_texto.json")


def baixar():
    os.makedirs(OUT_DIR, exist_ok=True)
    print("1) Baixando CAM 4b de faasafety.gov...")
    # User-Agent de navegador (alguns servidores gov bloqueiam requests sem isso)
    headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}
    r = requests.get(URL, headers=headers, timeout=300)
    if r.status_code != 200:
        print(f"   falhou: HTTP {r.status_code}"); return False
    with open(PDF_PATH, "wb") as f:
        f.write(r.content)
    kb = len(r.content)//1024
    print(f"   salvo: {PDF_PATH} ({kb} KB)")
    if kb < 50:
        print("   ⚠ arquivo muito pequeno — pode ser página de erro, confira.")
        return False
    return True


def extrair():
    import pdfplumber
    print("\n2) Extraindo texto...")
    paginas = []
    with pdfplumber.open(PDF_PATH) as pdf:
        for p in pdf.pages:
            paginas.append(p.extract_text() or "")
    total = sum(len(p) for p in paginas)
    print(f"   páginas: {len(paginas)} | texto: {total} chars")
    if total < 1000:
        print("   ⚠ texto quase vazio — este PDF também é escaneado?")
        return None
    print("   ✓ PDF tem texto pesquisável (sem precisar de OCR)")
    return paginas


def procurar(paginas):
    print("\n3) Procurando a cláusula ancestral (fatigue / fail-safe / structure)...")
    # termos do ancestral da 25.571 + numeração CAR 4b de estrutura
    termos = ["fatigue", "fail-safe", "fail safe", "fatigue evaluation",
              "fatigue strength", "structural", "4b.270", "4b.31", "strength and deformation"]
    paginas_hit = {}
    for i, txt in enumerate(paginas):
        low = txt.lower()
        hits = [t for t in termos if t in low]
        if hits:
            paginas_hit[i] = hits
    print(f"   páginas com termos relevantes: {len(paginas_hit)}")
    # mostrar contexto de 'fatigue' especificamente
    mostrados = 0
    for i, txt in enumerate(paginas):
        low = txt.lower()
        idx = low.find("fatigue")
        if idx >= 0:
            ctx = txt[max(0, idx-200):idx+500].replace("\n", " ")
            print(f"\n   --- pág {i+1} ---")
            print(f"   {ctx}")
            mostrados += 1
            if mostrados >= 6:
                break
    return paginas_hit


def main():
    if not baixar():
        return
    paginas = extrair()
    if not paginas:
        return
    procurar(paginas)
    json.dump({"file": "CAM_4b.pdf", "n_paginas": len(paginas), "paginas": paginas},
              open(TXT_PATH, "w", encoding="utf-8"), ensure_ascii=False)
    print(f"\n4) Texto completo salvo: {TXT_PATH}")
    print("   Próximo: isolar a seção exata da 25.571 ancestral e comparar com a Initial 1965.")


if __name__ == "__main__":
    main()
