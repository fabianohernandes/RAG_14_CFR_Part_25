"""Aplica as cinco decisões finais; padrão dry-run, backup antes de gravar."""
import argparse
from copy import deepcopy
from datetime import datetime, timezone
import json
import shutil

from src.ingestion.correcoes_referencias import corrections_path
from utils.config import get_config


NOTE = 'corrigido pelo fac-símile FR64-13261 de 24/12/1964; transcrição HTML errada'
MAP_CHANGES = {'4b.171': ('25.238', '25.233'), '4b.742': ('25.1586', '25.1585')}
SC_IDS = {'164140278388D8E186256BE30066C71F', '8E0391ECE39456ED86256BDE00707822'}


def finalize(data, mapping, limit=None):
    data, mapping = deepcopy(data), deepcopy(mapping)
    changed, map_events = [], []
    for row in data['correcoes']:
        identifier, raw = row['source_id'], row['referencia_bruta']
        section = next((k for k in MAP_CHANGES if identifier == f'CAR_4B:{k}:1'), None)
        event = None
        if identifier in SC_IDS and raw == '25.329':
            updates = {'acao': 'correct_reference', 'alvo_corrigido': [{'doc_type': 'FAR', 'section': '25.1329'}],
                       'motivo': 'Correção manual de Fabiano: 25.329 → 25.1329 (autopilot).',
                       'fonte': 'Decisão manual de Fabiano; FR64-13261, 24/12/1964, §25.1329'}
        elif section:
            old, new = MAP_CHANGES[section]
            if mapping.get(section) not in (old, new):
                raise ValueError(f'{section}: valor do mapa diverge dos valores aprovados')
            updates = {'acao': 'canonical_map', 'alvo_corrigido': [{'doc_type': 'FAR', 'section': new}],
                       'motivo': NOTE, 'nota': NOTE, 'valor_anterior': old,
                       'fonte': 'data/car/mapa_canonico_4b_para_25.json',
                       'fonte_mapa': 'data/car/mapa_canonico_4b_para_25.json'}
            event = {'secao': section, 'valor_anterior': old, 'valor_corrigido': new, 'nota': NOTE,
                     'fonte': 'FR64-13261, 24/12/1964; decisão manual de Fabiano'}
        elif identifier == 'CAR_4B:4b.156:1':
            updates = {'acao': 'closed_without_edge', 'status': 'fechado sem aresta', 'alvo_corrigido': [],
                       'motivo': '25.187 não existe; sem derived_from por decisão de Fabiano.',
                       'fonte': 'Decisão manual de Fabiano'}
        else:
            continue
        if all(row.get(k) == v for k, v in updates.items()) and (not section or mapping[section] == MAP_CHANGES[section][1]):
            continue
        if limit is not None and len(changed) >= limit:
            break
        row.setdefault('historico', []).append({k: deepcopy(row.get(k)) for k in updates})
        row.update(updates, manual_override=True)
        if section:
            mapping[section] = MAP_CHANGES[section][1]
            map_events.append(event)
        changed.append({'source_id': identifier, 'referencia_bruta': raw, 'acao': row['acao']})
    return data, mapping, changed, map_events


def run(cfg, *, apply=False, limit=None):
    path = corrections_path(cfg)
    map_path = cfg['paths']['car_dir'] / 'mapa_canonico_4b_para_25.json'
    history_path = cfg['paths']['car_dir'] / 'mapa_canonico_4b_para_25_historico.json'
    data, mapping, changed, events = finalize(json.loads(path.read_text(encoding='utf-8')),
        json.loads(map_path.read_text(encoding='utf-8-sig')), limit)
    report = {'mode': 'apply' if apply else 'dry_run', 'changed': changed, 'map_changes': events}
    if apply and changed:
        stamp = datetime.now(timezone.utc).strftime('%Y%m%d_%H%M%S_%f')
        backup = cfg['paths']['processed_dir'] / f'backup_fim_revisao_{stamp}'; backup.mkdir(parents=True)
        for original in (path, map_path, history_path):
            if original.exists(): shutil.copy2(original, backup / original.name)
        history = json.loads(history_path.read_text(encoding='utf-8')) if history_path.exists() else []
        for event in events:
            if event not in history: history.append(event)
        outputs = [(path, data), (map_path, mapping)] + ([(history_path, history)] if events else [])
        for target, value in outputs:
            tmp = target.with_suffix('.json.tmp'); tmp.write_text(json.dumps(value, ensure_ascii=False, indent=2)+'\n', encoding='utf-8')
            assert json.loads(tmp.read_text(encoding='utf-8')) == value
            tmp.replace(target)
        report['backup'] = backup.name
        (cfg['paths']['processed_dir'] / 'fechamento_revisao_relacoes.json').write_text(
            json.dumps(report, ensure_ascii=False, indent=2)+'\n', encoding='utf-8')
    print(json.dumps(report, ensure_ascii=True, indent=2), flush=True)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--apply', action='store_true'); parser.add_argument('--limit', type=int)
    args = parser.parse_args()
    if args.limit is not None and args.limit < 1: parser.error('limit deve ser positivo')
    return run(get_config(), apply=args.apply, limit=args.limit)


if __name__ == '__main__': main()
