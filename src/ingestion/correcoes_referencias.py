"""Importa a coluna Decisão sem modificar o XLSX ou os metadados canônicos."""
from __future__ import annotations

import argparse
import csv
from decimal import Decimal
import hashlib
import json
import re

from openpyxl import load_workbook

from utils.config import get_config


FAR_TARGETS = {
    'ELOS ST7065LA-T-P-2': '25.933', 'EXEMPTION 10213': '25.901',
    'EXEMPTION 10213A': '25.901', 'EXEMPTION 10849': '25.571',
    'EXEMPTION 10849A': '25.571', 'EXEMPTION 22020': '25.791',
    'EXEMPTION 8599': '25.562', 'EXEMPTION 8600': '25.562',
    'EXEMPTION 8601': '25.562', 'EXEMPTION 8602': '25.562',
    'EXEMPTION 9856': '25.1415', 'AC 25-7B': '25.107',
    'ELOS TD0764IB-T-P-1': '25.981', 'SC 25-03-04-SC': '25.121',
    'SC 25-359-SC': '25.863',
}
EXCLUDED_NUMBERS = ('38', '67', '108', '138', '160', '165')


def corrections_path(cfg):
    return cfg['paths']['corpus_dir'] / 'inputs' / 'correcoes_referencias_manuais.json'


def load_corrections(cfg):
    path = corrections_path(cfg)
    if not path.exists():
        return []
    value = json.loads(path.read_text(encoding='utf-8'))
    return value['correcoes'] if isinstance(value, dict) else value


def friendly(origin):
    text = origin.split(' [', 1)[0].replace('CAR_4B ', 'CAR ')
    return re.sub(r'^AC AC ', 'AC ', text)


def reference_key(value):
    text = str(value)
    number = re.search(r'25(?:\.\d+)?', text)
    return str(Decimal(number.group()).normalize()) if number else text.strip()


def compile_corrections(cfg):
    path = cfg['paths']['reviews_dir'] / 'revisao_manual_relacoes_decisoes.xlsx'
    previous = load_corrections(cfg)
    seed = [{'origem': r['origem'], 'referencia_bruta': r['referencia_bruta']} for r in previous]
    review = cfg['paths']['processed_dir'] / 'revisao_manual_relacoes.csv'
    if review.exists():
        seed.extend(csv.DictReader(review.open(encoding='utf-8-sig')))
    unique = {(r['origem'], r['referencia_bruta']): r for r in seed}
    workbook = load_workbook(path, read_only=True, data_only=True)
    result = []
    try:
        rows = workbook['Casos'].iter_rows(values_only=True)
        headers = next(rows)
        columns = {v: i for i, v in enumerate(headers)}
        for number, values in enumerate(rows, 2):
            label, ref, reason = (values[columns[k]] for k in ('Origem', 'Referência', 'Decisão'))
            if label is None:
                continue
            if not isinstance(reason, str) or not reason.strip():
                raise ValueError(f'Casos!E{number}: decisão ausente')
            label = re.sub(r' \(emenda .*\)$', '', label)
            matches = [r for r in unique.values() if friendly(r['origem']) == label
                       and reference_key(r['referencia_bruta']) == reference_key(ref)]
            if len(matches) != 1:
                raise ValueError(f'{label}/{ref}: origem/referência não única na fila/arquivo anterior')
            origin, raw = matches[0]['origem'], matches[0]['referencia_bruta']
            source_id = re.search(r'\[([^\]]+)\]', origin).group(1)
            approved_override = next((r for r in previous if r['source_id'] == source_id
                                      and r['referencia_bruta'] == raw and r.get('manual_override')), None)
            if approved_override:
                result.append(approved_override)
                continue
            row = {'origem': origin, 'source_id': source_id, 'referencia_bruta': raw,
                   'alvo_corrigido': [], 'motivo': reason.strip(),
                   'fonte': f'docs/xlsx/{path.name} Casos!E{number}'}
            if label in FAR_TARGETS:
                if FAR_TARGETS[label] not in reason:
                    raise ValueError(f'Casos!E{number}: decisão diverge do alvo autorizado')
                row.update(acao='correct_reference', item=1)
                target = {'doc_type': 'FAR', 'section': FAR_TARGETS[label]}
                if label == 'ELOS TD0764IB-T-P-1':
                    target['amendment'] = '25-102'
                row['alvo_corrigido'] = [target]
            elif label in ('EXEMPTION 23894', 'EXEMPTION 23894A'):
                row.update(acao='correct_reference', item=2)
                row['alvo_corrigido'] = [
                    {'doc_type': 'CAR_4B', 'section': '4b.362', 'note': '4b.362(c) Amdt 4b-5'},
                    {'doc_type': 'CAR_4B', 'section': '4b.383', 'note': '4b.383(e) Amdt 4b-10'},
                    {'doc_type': 'CAR_4B', 'section': '4b.651', 'note': '4b.651(d)(3)(i) Amdt 4b-9'}]
            elif label in ['EXEMPTION ' + n for n in EXCLUDED_NUMBERS]:
                row.update(acao='exclude_document', item=3)
            elif label == 'FAR 25.1415':
                row.update(acao='replace_nprm', item=4,
                           alvo_corrigido=[{'doc_type': 'NPRM', 'notice': '71-7', 'docket': '10915'}])
            elif label in ('AIR_POLICY PS-ANM-99-2', 'AC 20-136'):
                row.update(acao='ignore_reference', item=5)
            elif label.startswith('CAR '):
                mapping = json.loads((cfg['paths']['car_dir'] / 'mapa_canonico_4b_para_25.json').read_text(encoding='utf-8-sig'))
                row.update(acao='canonical_map', item=6,
                    alvo_corrigido=[{'doc_type': 'FAR', 'section': mapping[label[4:]]}],
                    fonte_mapa='data/car/mapa_canonico_4b_para_25.json')
            else:
                row.update(acao='investigate', item=7)
            result.append(row)
    finally:
        workbook.close()
    return {'version': 1, 'workbook_sha256': hashlib.sha256(path.read_bytes()).hexdigest(), 'correcoes': result}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--apply', action='store_true')
    parser.add_argument('--limit', type=int)
    args = parser.parse_args()
    if args.limit is not None and args.limit < 1:
        parser.error('limit deve ser positivo')
    cfg = get_config()
    data = compile_corrections(cfg)
    if args.limit is not None:
        data['correcoes'] = data['correcoes'][:args.limit]
    if args.apply:
        path = corrections_path(cfg)
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_suffix('.json.tmp')
        temporary.write_text(json.dumps(data, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
        temporary.replace(path)
    print(json.dumps({'mode': 'apply' if args.apply else 'dry_run', 'decisions': len(data['correcoes']),
                      'items': {str(i): sum(r['item'] == i for r in data['correcoes']) for i in range(1, 8)}}, indent=2))


if __name__ == '__main__':
    main()
