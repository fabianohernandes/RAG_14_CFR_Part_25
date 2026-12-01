#!/usr/bin/env python3
"""
Exploração da API de SCFINAL — descobre campos reais
"""
import os, json, requests

API_KEY = os.environ.get("DRS_API_KEY", "COLE_SUA_KEY_AQUI")
BASE    = "https://drs.faa.gov/api/drs/data-pull"
HEADERS = {"x-api-key": API_KEY}

# Teste 1: sem filtro, pegar 2 docs pra ver os campos
print("=== Teste 1: sem filtro (offset=0, pegar primeiros) ===")
r = requests.post(f"{BASE}/SCFINAL/filtered",
                  headers=HEADERS,
                  json={"offset": 0},
                  timeout=30)
print(f"Status: {r.status_code}")
if r.status_code == 200:
    data = r.json()
    s = data.get("summary", {})
    print(f"Total SCFINAL no DRS: {s.get('totalItems','?')}")
    docs = data.get("documents", [])
    if docs:
        print(f"\n--- Campos do primeiro doc ---")
        d = docs[0]
        for k, v in d.items():
            print(f"  {k}: {v}")
        print(f"\n--- SC Number e Part Reference ---")
        # procurar campos de part/cfr
        for k, v in d.items():
            if any(x in k.lower() for x in ['part','cfr','section','number','sc']):
                print(f"  {k}: {v}")
else:
    print(f"Erro: {r.text[:300]}")

