"""Acrescenta NPRMs referidos pelo FAR, inclusive de outras Parts, por notice+docket.

python -m src.ingestion.capture_referenced_nprm --limit 1
python -m src.ingestion.capture_referenced_nprm --limit 1 --apply
python -m src.ingestion.capture_referenced_nprm --apply
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json

from src.ingestion.atualizar_corpus import append_records, build_record, load_records, nprm_changes
from src.ingestion.drs_client import DRSClient
from src.ingestion.inventario_drs import normalize_guid
from utils.config import get_config


NOTICES = ('79-15', '64-21')


def run(cfg, *, notices=NOTICES, limit=None, apply=False, client=None):
    notices = list(dict.fromkeys(notices))
    if limit is not None:
        notices = notices[:limit]
    corpus, processed = cfg['paths']['corpus_dir'], cfg['paths']['processed_dir']
    path, docket_path = corpus / 'nprm.jsonl', corpus / 'nprm_dockets.jsonl'
    existing, dockets = load_records(path), load_records(docket_path)
    far = load_records(corpus / 'far_sections.jsonl')
    by_guid = {normalize_guid(r['doc_guid']): r for r in existing}
    stamp = datetime.now(timezone.utc).strftime('%Y%m%d_%H%M%S_%f')
    backup = processed / f'backup_{stamp}'
    report = {'mode': 'apply' if apply else 'dry_run', 'captured': 0, 'skipped': 0,
              'errors': [], 'avisos': [], 'records': [], 'before': len(existing)}
    own = client is None
    client = client or DRSClient(cfg)
    try:
        for notice in notices:
            try:
                references = [r for r in far if r.get('nprm_notice') == notice]
                docket_ids = {str(r['final_rule_docket']).strip() for r in references if r.get('final_rule_docket')}
                if not docket_ids:
                    raise ValueError('Notice sem referência FAR com docket; captura recusada')
                print(f'NPRM {notice}: buscando sem filtro de Part; dockets FAR={sorted(docket_ids)}', flush=True)
                candidates = [r for r in client.iter_documents('NPRM', filters={'drs:documentNumber': [notice]})
                              if r.get('drs:documentNumber') == notice
                              and str(r.get('drs:nprmDocket') or '').strip() in docket_ids]
                if len(candidates) != 1:
                    raise ValueError(f'Notice+docket sem candidato único no DRS ({len(candidates)})')
                raw = candidates[0]
                guid = normalize_guid(raw.get('documentGuid'))
                if guid in by_guid:
                    old = by_guid[guid]
                    if old.get('notice_number') != notice or str(old.get('docket')) not in docket_ids:
                        raise ValueError('GUID existente tem notice/docket divergente')
                    report['skipped'] += 1
                    report['records'].append({'notice': notice, 'guid': guid, 'status': 'already_present'})
                    continue
                record = build_record('NPRM', raw, existing)
                text_chars = sum(len(str(record.get(k) or '')) for k in
                                 ('summary', 'regulatory_text', 'supplementary_info'))
                if text_chars < 500 or str(record.get('regulatory_text') or '').lstrip().startswith('http'):
                    raise ValueError('Texto ausente/curto ou somente URL; captura recusada')
                additions = nprm_changes(existing, [record], dockets, report)
                if apply:
                    append_records(path, [record], backup)
                    append_records(docket_path, additions, backup)
                    report['captured'] += 1
                existing.append(record)
                by_guid[guid] = record
                dockets.extend(additions)
                report['records'].append({'notice': notice, 'guid': guid, 'docket': record['docket'],
                    'parts': record['parts'], 'text_chars': text_chars,
                    'regulatory_text_chars': len(record['regulatory_text']),
                    'is_followup': record['is_followup'], 'new_dockets': [r['_id'] for r in additions],
                    'status': 'captured' if apply else 'planned'})
            except Exception as exc:
                report['errors'].append({'notice': notice, 'reason': str(exc)})
                break
        report['after'] = len(load_records(path)) if apply else report['before']
        if apply:
            processed.mkdir(parents=True, exist_ok=True)
            report['backup'] = str(backup.relative_to(processed)) if backup.exists() else None
            (processed / f'capture_referenced_nprm_{stamp}.json').write_text(
                json.dumps(report, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
        print(json.dumps(report, ensure_ascii=True, indent=2), flush=True)
        return report
    finally:
        if own:
            client.session.close()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--notices', default=','.join(NOTICES))
    parser.add_argument('--limit', type=int)
    parser.add_argument('--apply', action='store_true')
    args = parser.parse_args(argv)
    if args.limit is not None and args.limit < 1:
        parser.error('limit must be positive')
    notices = [s.strip() for s in args.notices.split(',') if s.strip()]
    if not notices:
        parser.error('notices cannot be empty')
    report = run(get_config(), notices=notices, limit=args.limit, apply=args.apply)
    if report['errors']:
        raise SystemExit(1)
    return report


if __name__ == '__main__':
    main()
