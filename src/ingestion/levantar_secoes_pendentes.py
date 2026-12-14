"""Levantamento somente leitura no DRS; nunca captura seções no corpus.

Varre todas as Parts/status, cruza sectionNumber/documentNumber e procura palavras
nos metadados/textos retornados. --apply grava apenas o relatório em processed.
"""
import argparse
from collections import Counter
from datetime import datetime, timezone
import json
import re
from requests import HTTPError

from src.ingestion.drs_client import DRSClient
from src.ingestion.diagnosticar_relacoes_drs import compact
from utils.config import get_config


def run(cfg, *, limit=None, apply=False, client=None):
    mapping = json.loads((cfg['paths']['car_dir'] / 'mapa_canonico_4b_para_25.json').read_text(encoding='utf-8-sig'))
    keys = ['4b.156', '4b.171', '4b.742']
    sections = list(dict.fromkeys(['25.329', '25.122', '25.131', '25.137'] + [mapping[k] for k in keys]))
    patterns = {s: re.compile(r'(?<![\d.])' + re.escape(s) + r'(?![\d.])') for s in sections}
    report = {'mode': 'read_only_drs', 'queried_at': datetime.now(timezone.utc).isoformat(),
              'raw_map': {k: mapping[k] for k in keys}, 'exact': {s: [] for s in sections},
              'keyword': {s: [] for s in sections}, 'queries': [], 'statuses': {}, 'complete': False}
    own = client is None; client = client or DRSClient(cfg)
    try:
        # No status filter: Current, Historical, removed/reserved entries are included.
        offset = 0; expected = None; statuses = Counter(); seen = set()
        while True:
            print(f'DRS FAR global: offset={offset}', flush=True)
            page = client.list_page('FAR', offset=offset, filters=None)
            total = page['summary']['totalItems']
            if expected is None: expected = total
            if expected != total: raise ValueError('DRS total changed during scan')
            batch = page['documents']
            for doc in batch:
                guid = doc.get('documentGuid')
                if guid in seen: raise ValueError('Duplicate DRS GUID during pagination')
                seen.add(guid)
                statuses[str(doc.get('drs:status'))] += 1
                metadata = str(doc.get('drs:sectionNumber') or '')
                text = json.dumps({k:v for k,v in doc.items()
                                   if re.search(r'rule|text|title|summary|supplement|citation|action', k, re.I)},
                                  ensure_ascii=False)
                for section, pattern in patterns.items():
                    if pattern.search(metadata):
                        report['exact'][section].append(compact(doc))
                    elif pattern.search(text):
                        hit = compact(doc)
                        match = pattern.search(text)
                        hit['keyword_context'] = text[max(0, match.start()-100):match.end()+140]
                        report['keyword'][section].append(hit)
            offset += len(batch)
            print(f'DRS FAR global: {offset}/{expected}', flush=True)
            if not page['summary']['hasMoreItems']:
                if offset != expected: raise ValueError('Incomplete pagination')
                report['complete'] = True; break
            if not batch: raise ValueError('Empty page')
            if limit is not None and len(seen) >= limit: break
        report['documents_scanned'] = offset; report['total_drs'] = expected
        report['statuses'] = dict(statuses)
        def save():
            path = cfg['paths']['processed_dir'] / 'levantamento_secoes_drs.json'
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(report, ensure_ascii=False, indent=2)+'\n', encoding='utf-8')
        if apply:
            save()  # Preserve completed scan even if an alternative filter is rejected.
        if limit is None:
            for filters in [ {'drs:documentNumber': ['25']},
                             {'drs:documentNumber': sections},
                             {'drs:sectionNumber': [v for s in sections for v in
                                  (s, 'Sec. '+s, 'Sec '+s, '§ '+s, s+' [Reserved]')]} ]:
                try:
                    page = client.list_page('FAR', filters=filters)
                    report['queries'].append({'filters': filters, 'summary': page['summary']})
                except HTTPError as exc:
                    status = exc.response.status_code if exc.response is not None else None
                    report['queries'].append({'filters': filters, 'http_status': status, 'error': 'filter_rejected'})
                if apply:
                    save()
        if apply:
            save()
        print(json.dumps({'scanned': offset, 'complete': report['complete'],
                          'exact': {s: len(v) for s, v in report['exact'].items()},
                          'keyword': {s: len(v) for s, v in report['keyword'].items()}}, indent=2), flush=True)
        return report
    finally:
        if own: client.session.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--apply', action='store_true'); parser.add_argument('--limit', type=int)
    args = parser.parse_args()
    if args.limit is not None and args.limit < 1: parser.error('limit deve ser positivo')
    return run(get_config(), limit=args.limit, apply=args.apply)


if __name__ == '__main__': main()
