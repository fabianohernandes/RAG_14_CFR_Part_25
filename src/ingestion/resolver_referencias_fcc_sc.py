"""Registra decisões posteriores ao XLSX; padrão dry-run, sem editar registros brutos."""
import argparse
from copy import deepcopy
from datetime import datetime, timezone
import json
import shutil

from src.ingestion.correcoes_referencias import corrections_path
from utils.config import get_config


def apply_resolutions(data, limit=None):
    result = deepcopy(data); changed = []
    for row in result['correcoes']:
        identifier, reference = row['source_id'], row['referencia_bruta']
        if identifier == '87BEE4061F1C8D4086257CAF006B0C2C' and reference in ('Sec. 25.131', 'Sec. 25.137'):
            updates = {'acao': 'ignore_reference', 'alvo_corrigido': [],
                       'motivo': 'AC 20-138D cita Title 47 CFR/FCC, não 14 CFR; resolvido sem aresta.',
                       'fonte': 'Decisão manual do usuário; AC 20-138D, p. 248/261'}
        elif identifier == 'F4CEC8C3BE014D9B86256BD800640CF1' and reference == '25.122':
            updates = {'acao': 'correct_reference', 'alvo_corrigido': [{'doc_type': 'FAR', 'section': '25.121'}],
                       'motivo': 'Correção manual: FR 25-62 cita 25.121(d); 25.122 na SC é referência incorreta.',
                       'fonte': 'Decisão manual do usuário; FR 25-62; https://drs.faa.gov/browse/excelExternalWindow/A547FEF8079E8B89862568E7005B51CA.0001'}
        else:
            continue
        if all(row.get(k) == v for k, v in updates.items()):
            continue
        if limit is not None and len(changed) >= limit:
            break
        row.setdefault('historico', []).append({k: deepcopy(row.get(k)) for k in updates})
        row.update(updates, manual_override=True)
        changed.append({'source_id': identifier, 'referencia_bruta': reference, 'acao': row['acao']})
    return result, changed


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--apply', action='store_true'); parser.add_argument('--limit', type=int)
    args = parser.parse_args()
    if args.limit is not None and args.limit < 1: parser.error('limit deve ser positivo')
    cfg = get_config(); path = corrections_path(cfg)
    data, changed = apply_resolutions(json.loads(path.read_text(encoding='utf-8')), args.limit)
    if args.apply and changed:
        stamp = datetime.now(timezone.utc).strftime('%Y%m%d_%H%M%S_%f')
        backup = cfg['paths']['processed_dir'] / f'backup_referencias_{stamp}'
        backup.mkdir(parents=True); shutil.copy2(path, backup / path.name)
        tmp = path.with_suffix('.json.tmp'); tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2)+'\n', encoding='utf-8'); tmp.replace(path)
    print(json.dumps({'mode': 'apply' if args.apply else 'dry_run', 'changed': changed}, ensure_ascii=True, indent=2))


if __name__ == '__main__': main()
