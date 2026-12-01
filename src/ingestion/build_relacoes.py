#!/usr/bin/env python3
"""
build_relacoes.py — Cruzamento FAR <-> NPRM + Genealogia FAR <-> CAM 4b
=========================================================================
Script DERIVADO: não vai à API, só lê índices locais e produz a malha.
RE-EXECUTÁVEL: roda de novo → regenera do zero (idempotente).
Deve ser rodado sempre que FAR, NPRM ou CAM 4b forem atualizados.

Arestas geradas:
  1. FAR --motivada_por--> NPRM       (emenda → notice que a motivou)
  2. FAR --no_processo-->  NPRM       (emenda → docket inteiro / saga completa)
  3. FAR --herda_de-->     CAM4b      (seção Initial → seção ancestral 4b.XXX)

Entrada (data/part25/):  far_sections.jsonl, nprm.jsonl, nprm_dockets.jsonl
Entrada (data/car/):     cam4b_sections.jsonl
Saída   (data/part25/):  relacoes_far_nprm.jsonl, relacoes_relatorio.json

Uso:
    python build_relacoes.py
"""
import os, json, re
from collections import defaultdict
from datetime import datetime

DATA_FAR  = "data/part25"
DATA_CAR  = "data/car"
F_FAR     = os.path.join(DATA_FAR, "far_sections.jsonl")
F_NPRM    = os.path.join(DATA_FAR, "nprm.jsonl")
F_DOCKETS = os.path.join(DATA_FAR, "nprm_dockets.jsonl")
F_CAM     = os.path.join(DATA_CAR,  "cam4b_sections.jsonl")
F_OUT     = os.path.join(DATA_FAR, "relacoes_far_nprm.jsonl")
F_REL     = os.path.join(DATA_FAR, "relacoes_relatorio.json")

# Mapa canônico de recodificação 4b→25 (FR Doc. 64-13261, Final Rule dez/1964)
# Fonte primária: N.E. Halaby, Administrador FAA. Tabela definitiva de recodificação.
# Parser: seção base → primeiro destino 25.XXX listado na tabela.
# Typo corrigido: "4b.113 25.331" na tabela = typo de "4b.213 25.331".
# Overrides validados pelo especialista de domínio (prevalecem sobre a tabela).
OVERRIDES = {
    '4b.270': '25.571',  # validado pelo especialista; tabela correta (FR 64-13261)
}
F_MAPA_CANONICO = os.path.join(DATA_CAR, "mapa_canonico_4b_para_25.json")


def load(path):
    with open(path, encoding='utf-8') as f:
        return [json.loads(l) for l in f]


def norm_titulo(t):
    t = re.sub(r'[.;,:\[\]{}()\-–]', ' ', (t or '').lower())
    return re.sub(r'\s+', ' ', t).strip()


def sim(a, b):
    return SequenceMatcher(None, norm_titulo(a), norm_titulo(b)).ratio()


def main():
    print("=" * 70)
    print("build_relacoes.py — FAR ↔ NPRM + FAR ↔ CAM 4b")
    print("=" * 70)
    print(f"Início: {datetime.now():%Y-%m-%d %H:%M:%S}\n")

    far     = load(F_FAR)
    nprm    = load(F_NPRM)
    dockets = load(F_DOCKETS)
    cam     = load(F_CAM) if os.path.exists(F_CAM) else []
    print(f"Carregado: FAR={len(far)} NPRM={len(nprm)} dockets={len(dockets)} CAM4b={len(cam)}")

    # ── índices NPRM ──────────────────────────────────────────────────
    nprm_por_notice  = defaultdict(list)
    nprm_por_docket  = defaultdict(list)
    for n in nprm:
        if n.get('notice_number'):
            nprm_por_notice[n['notice_number']].append(n)
        if n.get('docket'):
            nprm_por_docket[n['docket']].append(n)

    relacoes = []
    far_motiv_match = far_motiv_miss = 0
    far_dock_match  = far_dock_miss  = 0

    # ── Arestas 1 & 2: FAR ↔ NPRM ────────────────────────────────────
    print("\n[1/3] Cruzamento FAR ↔ NPRM...")
    for s in far:
        fid    = s['_id']
        notice = s.get('nprm_notice')
        docket = s.get('final_rule_docket')

        # aresta 1: motivada_por (por notice)
        if notice:
            alvos = nprm_por_notice.get(notice, [])
            if alvos:
                far_motiv_match += 1
                for n in alvos:
                    relacoes.append({
                        'origem_tipo': 'FAR', 'origem_id': fid,
                        'relacao': 'motivada_por', 'destino_tipo': 'NPRM',
                        'destino_id': n['_id'], 'destino_notice': notice,
                        'fonte': 'far.nprm_notice<->nprm.notice_number',
                    })
            else:
                far_motiv_miss += 1
                relacoes.append({
                    'origem_tipo': 'FAR', 'origem_id': fid,
                    'relacao': 'motivada_por', 'destino_tipo': 'NPRM_AUSENTE',
                    'destino_id': None, 'destino_notice': notice,
                    'fonte': 'far.nprm_notice (NPRM não no recorte)',
                })

        # aresta 2: no_processo (por docket)
        if docket:
            docs = nprm_por_docket.get(docket, [])
            if docs:
                far_dock_match += 1
                for n in docs:
                    relacoes.append({
                        'origem_tipo': 'FAR', 'origem_id': fid,
                        'relacao': 'no_processo', 'destino_tipo': 'NPRM',
                        'destino_id': n['_id'], 'destino_notice': n.get('notice_number'),
                        'destino_docket': docket,
                        'doc_tipo': ('withdrawal' if n.get('is_withdrawal')
                                     else 'extension' if n.get('is_extension')
                                     else 'followup' if n.get('is_followup')
                                     else 'proposta'),
                        'fonte': 'far.final_rule_docket<->nprm.docket',
                    })
            else:
                far_dock_miss += 1

    print(f"  motivada_por: {far_motiv_match} casados | {far_motiv_miss} ausentes")
    print(f"  no_processo:  {far_dock_match} casados | {far_dock_miss} ausentes")

    # ── Aresta 3: FAR --herda_de--> CAM 4b ───────────────────────────
    print("\n[2/3] Genealogia FAR ↔ CAM 4b...")
    n_herda_conf = n_herda_cand = n_herda_over = 0

    if cam and os.path.exists(F_MAPA_CANONICO):
        mapa_canon = json.load(open(F_MAPA_CANONICO, encoding='utf-8'))
        far_idx = {s['_id']: s for s in far}
        # índice por seção (Initial preferido)
        far_por_sec = {}
        for s in far:
            sec = s['section']
            if sec not in far_por_sec or s.get('is_initial'):
                far_por_sec[sec] = s

        cam_regs = [c for c in cam
                    if c['type'] == 'regulation' and c.get('title') and c.get('has_text')]

        for c in cam_regs:
            cam_id = c['_id']
            cam_title = c.get('title', '')

            # Override manual tem prioridade absoluta
            if cam_id in OVERRIDES:
                dst = OVERRIDES[cam_id]
                far_doc = far_por_sec.get(dst)
                if far_doc:
                    relacoes.append({
                        'origem_tipo': 'FAR', 'origem_id': far_doc['_id'],
                        'relacao': 'herda_de', 'destino_tipo': 'CAM4b',
                        'destino_id': cam_id, 'destino_titulo': cam_title,
                        'confianca': 'override_manual',
                        'fonte': 'override_especialista',
                    })
                    n_herda_over += 1
                continue

            # Mapa canônico da Final Rule (FR Doc. 64-13261)
            dst = mapa_canon.get(cam_id)
            if dst is None or dst == 'NOT_A_RULE':
                continue  # não virou Part 25

            far_doc = far_por_sec.get(dst)
            if far_doc:
                relacoes.append({
                    'origem_tipo': 'FAR', 'origem_id': far_doc['_id'],
                    'relacao': 'herda_de', 'destino_tipo': 'CAM4b',
                    'destino_id': cam_id, 'destino_titulo': cam_title,
                    'confianca': 'final_rule_oficial',
                    'fonte': 'Final_Rule_FR64-13261',
                })
                n_herda_conf += 1

        print(f"  herda_de (override manual): {n_herda_over}")
        print(f"  herda_de (Final Rule oficial): {n_herda_conf}")
        print(f"  herda_de_candidato: 0 (eliminado — fonte primária usada)")
    elif cam and not os.path.exists(F_MAPA_CANONICO):
        print(f"  ⚠ mapa canônico não encontrado em {F_MAPA_CANONICO} — pulando genealogia")
    else:
        print("  CAM 4b não encontrado — pulando genealogia")

    # ── Lado NPRM: quais não viraram regra ───────────────────────────
    far_dockets = set(s.get('final_rule_docket') for s in far if s.get('final_rule_docket'))
    nprm_nao_regra = [
        {'docket': dk['docket'], 'subject': dk.get('subject'),
         'notice_numbers': dk.get('notice_numbers'), 'has_withdrawal': dk.get('has_withdrawal'),
         'n_documents': dk.get('n_documents')}
        for dk in dockets if dk['docket'] not in far_dockets
    ]

    # ── Salvar ────────────────────────────────────────────────────────
    print(f"\n[3/3] Salvando...")
    os.makedirs(DATA_FAR, exist_ok=True)
    with open(F_OUT, 'w', encoding='utf-8') as f:
        for r in relacoes:
            f.write(json.dumps(r, ensure_ascii=False) + '\n')

    relatorio = {
        'gerado_em': datetime.now().isoformat(timespec='seconds'),
        'totais': {
            'far_docs': len(far), 'nprm_docs': len(nprm),
            'cam4b_secoes': len(cam), 'arestas_total': len(relacoes),
        },
        'aresta_motivada_por': {
            'far_com_notice_casado': far_motiv_match,
            'far_com_notice_ausente': far_motiv_miss,
        },
        'aresta_no_processo': {
            'far_com_docket_casado': far_dock_match,
            'far_com_docket_ausente': far_dock_miss,
        },
        'aresta_herda_de': {
            'overrides_manuais': n_herda_over,
            'automaticos_confiantes': n_herda_conf,
            'candidatos': n_herda_cand,
        },
        'nprm_nao_viraram_regra': {
            'qtd_dockets': len(nprm_nao_regra),
            'com_withdrawal': sum(1 for x in nprm_nao_regra if x['has_withdrawal']),
            'lista': nprm_nao_regra,
        },
    }
    with open(F_REL, 'w', encoding='utf-8') as f:
        json.dump(relatorio, f, ensure_ascii=False, indent=2)

    # ── Resumo ────────────────────────────────────────────────────────
    print("\n" + "=" * 70)
    print("RESUMO")
    print("=" * 70)
    print(f"  arestas total:         {len(relacoes)}")
    print(f"  [motivada_por]         {far_motiv_match} casados | {far_motiv_miss} ausentes")
    print(f"  [no_processo]          {far_dock_match} casados | {far_dock_miss} ausentes")
    print(f"  [herda_de]             {n_herda_over} override + {n_herda_conf} auto-confiante + {n_herda_cand} candidato")
    print(f"  NPRM sem virar regra:  {len(nprm_nao_regra)}")

    print("\n--- Amostra: arestas da 25.571@Initial ---")
    for r in relacoes:
        if r.get('origem_id', '').startswith('25.571@Initial'):
            extra = f" [{r.get('doc_tipo', r.get('confianca', ''))}]"
            print(f"  --{r['relacao']}--> {r['destino_tipo']}:{r.get('destino_notice') or r.get('destino_id')}{extra}")

    print(f"\nFim: {datetime.now():%Y-%m-%d %H:%M:%S}")


if __name__ == '__main__':
    main()
