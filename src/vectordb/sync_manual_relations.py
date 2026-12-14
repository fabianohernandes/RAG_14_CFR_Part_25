"""Sincroniza somente relações afetadas pelas decisões manuais, sem carregar textos."""
from __future__ import annotations

import argparse
from collections import Counter
import json
import hashlib

from elasticsearch.helpers import scan

from src.ingestion.correcoes_referencias import load_corrections
from src.vectordb.corpus_documents import build_documents
from src.vectordb.es_client import get_client
from src.vectordb.reconcile_relations import review_rows, write_csv, far_car_unresolved, UNRESOLVED_FIELDS, REVIEW_FIELDS
from src.vectordb.relations import build_relations
from utils.config import get_config


def plan_changes(edges, existing, corrections):
    desired = {r['relation_id']: r for r in edges}
    previous = {r['_id']: r['_source'] for r in existing}
    changes = []
    affected = {r['source_id'] for r in corrections}
    for identifier, edge in desired.items():
        if identifier not in previous:
            changes.append({'action': 'create', 'id': identifier, 'edge': edge})
        elif previous[identifier] != edge:
            if not ({edge['source_id'], edge['target_id']} & affected):
                raise ValueError('Update outside manual scope')
            changes.append({'action': 'index', 'id': identifier, 'edge': edge})
    for identifier, edge in previous.items():
        if identifier not in desired:
            if not ({edge['source_id'], edge['target_id']} & affected):
                raise ValueError('Deletion outside manual scope')
            changes.append({'action': 'delete', 'id': identifier, 'edge': edge})
    for change in changes:
        edge = change['edge']
        if edge.get('relation_type') == 'supersedes' and edge.get('source_type') == edge.get('target_type') == 'AC':
            change['item'] = 'ac_supersedes'
            continue
        decision = next((r for r in corrections if r['source_id'] == edge['source_id']), None)
        if decision is None:
            decision = next((r for r in corrections if r['source_id'] == edge['target_id']), None)
        change['item'] = decision['item'] if decision else 'other'
    return changes


def run(cfg, *, apply=False, limit=None, client=None, existing=None):
    records, _, _ = build_documents(cfg)
    edges, missing = build_relations(records, cfg)
    corrections = load_corrections(cfg)
    own = client is None
    client = client or get_client(cfg)
    try:
        index = cfg['elasticsearch']['relations_index']
        existing = list(scan(client, index=index, query={'query': {'match_all': {}}}, size=500)) if existing is None else existing
        changes = plan_changes(edges, existing, corrections)
        selected = changes[:limit] if limit is not None else changes
        report = {'mode': 'apply' if apply else 'dry_run', 'limit': limit,
                  'planned': dict(Counter(r['action'] for r in changes)),
                  'by_item': {str(i): dict(Counter(r['action'] for r in changes if r['item']==i))
                              for i in sorted({r['item'] for r in changes}, key=str)},
                  'manual_review': len(review_rows(records, missing, cfg)), 'errors': []}
        if apply:
            processed = cfg['paths']['processed_dir']; processed.mkdir(parents=True, exist_ok=True)
            fingerprint = hashlib.sha256(json.dumps(corrections, sort_keys=True).encode()).hexdigest()[:12]
            plan_path = processed / f'plano_decisoes_relacoes_{fingerprint}.json'
            if not plan_path.exists():
                plan_path.write_text(json.dumps(report, ensure_ascii=False, indent=2)+'\n', encoding='utf-8')
            report['initial_plan'] = json.loads(plan_path.read_text(encoding='utf-8'))
            client.indices.put_mapping(index=index, properties={'note': {'type': 'keyword'}})
            endpoint_ids = sorted({r['edge'][k] for r in selected if r['action'] != 'delete'
                                   for k in ('source_id', 'target_id')})
            for offset in range(0, len(endpoint_ids), 500):
                found = client.mget(index=cfg['elasticsearch']['index'], ids=endpoint_ids[offset:offset+500], source=False)['docs']
                if len(found) != len(endpoint_ids[offset:offset+500]) or any(not r.get('found') for r in found):
                    raise ValueError('Manual edge endpoint not indexed')
            for offset in range(0, len(selected), 50):
                batch = selected[offset:offset+50]; operations = []
                for change in batch:
                    operations.append({change['action']: {'_index': index, '_id': change['id']}})
                    if change['action'] != 'delete':
                        operations.append(change['edge'])
                body = client.bulk(operations=operations)
                if len(body['items']) != len(batch):
                    raise ValueError('Incomplete bulk response')
                for change, result in zip(batch, body['items']):
                    result = next(iter(result.values()))
                    if not 200 <= result['status'] < 300:
                        report['errors'].append({'id': change['id'], 'error': result})
            client.indices.refresh(index=index)
            report['applied'] = dict(Counter(r['action'] for r in selected))
            report['cluster_relations'] = client.count(index=index)['count']
            report['expected_relations'] = len(edges)
            if limit is None and not report['errors']:
                if report['cluster_relations'] != len(edges):
                    raise ValueError('Unexpected final relation count')
                processed = cfg['paths']['processed_dir']
                write_csv(processed / 'relations_unresolved_far_car.csv', UNRESOLVED_FIELDS,
                          [r for r in missing if far_car_unresolved(r)])
                write_csv(processed / 'relations_unresolved_remaining.csv', UNRESOLVED_FIELDS,
                          [r for r in missing if not far_car_unresolved(r)])
                write_csv(processed / 'revisao_manual_relacoes.csv', REVIEW_FIELDS, review_rows(records, missing, cfg))
                write_csv(processed / 'ac_supersedes_unresolved.csv', UNRESOLVED_FIELDS,
                          [r for r in missing if r['relation_type']=='supersedes' and r['source_type']=='AC'])
            cfg['paths']['processed_dir'].mkdir(parents=True, exist_ok=True)
            (cfg['paths']['processed_dir'] / 'aplicacao_decisoes_relacoes.json').write_text(
                json.dumps(report, ensure_ascii=False, indent=2)+'\n', encoding='utf-8')
        print(json.dumps(report, ensure_ascii=True, indent=2), flush=True)
        if report['errors']:
            raise RuntimeError('Bulk failures recorded')
        return report
    finally:
        if own:
            client.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--apply', action='store_true'); parser.add_argument('--limit', type=int)
    args = parser.parse_args()
    if args.limit is not None and args.limit < 1:
        parser.error('limit deve ser positivo')
    return run(get_config(), apply=args.apply, limit=args.limit)


if __name__ == '__main__':
    main()
