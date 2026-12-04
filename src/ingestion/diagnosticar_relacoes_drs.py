"""Consulta metadados DRS sem capturar documentos nem alterar o corpus.

python -m src.ingestion.diagnosticar_relacoes_drs --limit 1
python -m src.ingestion.diagnosticar_relacoes_drs --apply
--apply grava somente o relatório local, nunca escreve no DRS.
"""
from __future__ import annotations

import argparse
from collections import Counter
from datetime import datetime, timezone
import json
import re

from src.ingestion.drs_client import DRSClient
from src.ingestion.inventario_drs import FAR_PART_25
from src.vectordb.corpus_documents import read_jsonl, strings
from utils.config import get_config


SECTIONS = ('25.187', '25.1586', '25.329', '25.610', '25.102', '25.12',
            '25.131', '25.137', '25.108', '25.15', '25.283', '25.122', '25.1315')
NOTICES = ('79-15', '64-21', '68-4')


def fetch(client, kind, filters):
    documents, offset, expected = [], 0, None
    while True:
        print(f'DRS {kind}: offset={offset}; filters={filters}', flush=True)
        page = client.list_page(kind, offset=offset, filters=filters)
        total = page['summary']['totalItems']
        if expected is None:
            expected = total
        if total != expected:
            raise ValueError('DRS total changed during pagination')
        batch = page['documents']
        documents.extend(batch)
        if not page['summary']['hasMoreItems']:
            if len(documents) != expected:
                raise ValueError('Incomplete DRS pagination')
            return documents
        if not batch:
            raise ValueError('Empty DRS page with hasMoreItems')
        offset += len(batch)


def identifiers(kind, doc):
    if kind == 'NPRM':
        return set(strings(doc.get('drs:documentNumber')))
    return {m for s in strings(doc.get('drs:sectionNumber'))
            for m in re.findall(r'(?<![\d.])25\.\d+(?![\d.])', s)}


def compact(doc):
    return {k: v for k, v in doc.items() if k in (
        'documentGuid', 'mainDocumentDownloadURL', 'drs:documentNumber',
        'drs:sectionNumber', 'drs:status', 'drs:title', 'drs:farSectionTitle',
        'drs:partNumber', 'drs:partNumberDescription', 'drs:nprmDocket',
        'drs:farAmendmentNumber', 'drs:sectionName')}


def run(cfg, *, client=None, limit=None, apply=False):
    own = client is None
    client = client or DRSClient(cfg)
    queries = [('FAR', s) for s in SECTIONS] + [('NPRM', n) for n in NOTICES]
    if limit is not None:
        queries = queries[:limit]
    report = {'mode': 'read_only_drs', 'queried_at': datetime.now(timezone.utc).isoformat(),
              'queries': [], 'controls': {}}
    try:
        for kind in dict.fromkeys(k for k, _ in queries):
            field = 'drs:sectionNumber' if kind == 'FAR' else 'drs:documentNumber'
            control = '25.571' if kind == 'FAR' else '64-28'
            value = 'Sec. ' + control if kind == 'FAR' else control
            docs = fetch(client, kind, {field: [value]})
            if not any(control in identifiers(kind, d) for d in docs):
                raise ValueError(f'{kind}: positive control failed; cannot assert absence')
            report['controls'][kind] = len(docs)
        for kind, reference in queries:
            field = 'drs:sectionNumber' if kind == 'FAR' else 'drs:documentNumber'
            values = ['Sec. ' + reference, reference] if kind == 'FAR' else [reference]
            docs = fetch(client, kind, {field: values})
            matches = [d for d in docs if reference in identifiers(kind, d)]
            local_path = cfg['paths']['corpus_dir'] / ('far_sections.jsonl' if kind == 'FAR' else 'nprm.jsonl')
            local_key = 'section' if kind == 'FAR' else 'notice_number'
            local = [r for r in read_jsonl(local_path) if r.get(local_key) == reference]
            parts = [v for d in matches for v in strings(d.get(
                'drs:partNumberDescription' if kind == 'FAR' else 'drs:partNumber'))]
            in_scope = FAR_PART_25 in parts if kind == 'FAR' else 'Part 25' in parts
            reason = ('present_in_corpus' if local else 'not_found_in_drs_exact_metadata_queries'
                      if not matches else 'drs_part25_metadata_missing_or_other_part'
                      if not in_scope else 'present_in_drs_part25_but_absent_locally')
            result = {'type': kind, 'reference': reference, 'exists': bool(matches),
                      'statuses': dict(Counter(str(d.get('drs:status') or '<missing>') for d in matches)),
                      'local_records': len(local), 'reason': reason,
                      'documents': [compact(d) for d in matches]}
            if kind == 'NPRM':
                result['referenced_by'] = [{k: r.get(k) for k in
                    ('_id', 'doc_guid', 'final_rule_docket')} for r in
                    read_jsonl(cfg['paths']['corpus_dir'] / 'far_sections.jsonl')
                    if r.get('nprm_notice') == reference]
                result['docket_matches_reference'] = any(
                    str(d.get('drs:nprmDocket')) == str(r.get('final_rule_docket'))
                    for d in matches for r in result['referenced_by'])
            report['queries'].append(result)
            print(json.dumps(result, ensure_ascii=True), flush=True)
        if limit is None:
            # Cross-check complete Part 25, including reserved sections and all statuses.
            docs = fetch(client, 'FAR', {'drs:partNumberDescription': [FAR_PART_25]})
            report['far_part25_crosscheck'] = {'documents': len(docs),
                'statuses': dict(Counter(str(d.get('drs:status')) for d in docs)),
                'matches': {section: [compact(d) for d in docs if section in identifiers('FAR', d)]
                            for section in SECTIONS}}
            for result in report['queries']:
                if result['type'] == 'FAR' and not result['exists']:
                    if report['far_part25_crosscheck']['matches'][result['reference']]:
                        raise ValueError('Exact DRS filter disagrees with full Part 25 scan; inspect report')
            print('DRS FAR Part 25 cross-check: ' + str(len(docs)) + ' records', flush=True)
        if apply:
            output = cfg['paths']['processed_dir'] / 'diagnostico_relacoes_drs.json'
            output.parent.mkdir(parents=True, exist_ok=True)
            output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
        return report
    finally:
        if own:
            client.session.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--limit', type=int)
    parser.add_argument('--apply', action='store_true', help='Grava apenas o relatório local')
    args = parser.parse_args()
    if args.limit is not None and args.limit < 1:
        parser.error('limit must be positive')
    return run(get_config(), limit=args.limit, apply=args.apply)


if __name__ == '__main__':
    main()
