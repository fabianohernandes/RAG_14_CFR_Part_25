"""Carga limitada a FAR/CAR_4B e derived_from/supersedes; padrao dry-run.

python -m src.vectordb.load_corpus --limit 1 --apply
python -m src.vectordb.load_corpus --bulk-size 50 --apply
"""
from __future__ import annotations

import argparse
import csv
from datetime import datetime, timezone
import json
from time import perf_counter

from src.vectordb.corpus_documents import build_documents
from src.vectordb.es_client import get_client
from src.vectordb.index_schema import build_mapping, build_relations_mapping
from src.vectordb.relations import build_relations
from utils.config import get_config


ALLOWED_TYPES = ('FAR', 'CAR_4B')
ALLOWED_RELATIONS = ('derived_from', 'supersedes')


def contains_mapping(actual, expected):
    if isinstance(expected, dict):
        # ES omite o formato padrao de date no GET _mapping.
        if (isinstance(actual, dict) and expected.get('type') == 'date'
                and expected.get('format') == 'strict_date_optional_time||epoch_millis'
                and 'format' not in actual):
            actual = {**actual, 'format': 'strict_date_optional_time||epoch_millis'}
        return isinstance(actual, dict) and all(k in actual and contains_mapping(actual[k], v)
                                                 for k, v in expected.items())
    return actual == expected


def ensure_index(client, index, mapping):
    if client.indices.exists(index=index):
        current = client.indices.get_mapping(index=index)[index]['mappings']
        if contains_mapping(current, mapping):
            return 'existing'
        if client.count(index=index)['count'] != 0:
            raise RuntimeError(f'{index}: incompatible mapping on nonempty index; nothing deleted')
        client.indices.delete(index=index)
        client.indices.create(index=index, mappings=mapping)
        return 'recreated_empty'
    client.indices.create(index=index, mappings=mapping)
    return 'created'


def batches(items, size, max_passages=500):
    batch, passages = [], 0
    for item in items:
        count = len(item['_source'].get('passages', []))
        if batch and (len(batch) >= size or passages + count > max_passages):
            yield batch
            batch, passages = [], 0
        batch.append(item)
        passages += count
    if batch:
        yield batch


def upload(client, index, items, size, progress, checkpoint=None):
    started = perf_counter()
    for number, batch in enumerate(batches(items, size), 1):
        existing = client.mget(index=index, ids=[r['_id'] for r in batch],
                               source_includes=['content_hash', 'relation_id', 'doc_type'])['docs']
        existing = {r['_id']: r for r in existing}
        pending = []
        for item in batch:
            old = existing.get(item['_id'], {})
            if old.get('error'):
                raise RuntimeError(f'{index}: mget failed: {old["error"]}')
            if old.get('found'):
                source = old.get('_source', {})
                key = 'content_hash' if 'content_hash' in item['_source'] else 'relation_id'
                if source.get(key) != item['_source'][key]:
                    raise RuntimeError(f'{index}: existing ID differs: {item["_id"]}')
                progress['skipped'] += 1
            else:
                pending.append(item)
        if pending:
            print(f'{index}: submitting batch {number}; docs={len(pending)}; '
                  f'passages={sum(len(r["_source"].get("passages", [])) for r in pending)}', flush=True)
            operations = []
            for item in pending:
                operations.extend([{'create': {'_index': index, '_id': item['_id']}}, item['_source']])
            try:
                response = client.options(request_timeout=300, max_retries=0).bulk(operations=operations)
                if not isinstance(response.body if hasattr(response, 'body') else response, dict):
                    raise RuntimeError('Unexpected non-JSON bulk response from gateway')
            except Exception:
                progress['request_errors'] = progress.get('request_errors', 0) + 1
                progress['elapsed_s'] = round(perf_counter() - started, 3)
                progress['docs_per_min'] = round(60 * progress['indexed'] / max(progress['elapsed_s'], .001), 2)
                if checkpoint:
                    checkpoint()
                raise
            errors = []
            for operation in response['items']:
                item = next(iter(operation.values()))
                if 200 <= item['status'] < 300:
                    progress['indexed'] += 1
                else:
                    progress['errors'] += 1
                    errors.append({'id': item.get('_id'), 'status': item['status'], 'error': item.get('error')})
            if errors:
                progress['error_details'] = errors
                if checkpoint:
                    checkpoint()
                raise RuntimeError(f'{index}: bulk failed: {json.dumps(errors[:2], ensure_ascii=True)}')
        progress['elapsed_s'] = round(perf_counter() - started, 3)
        progress['docs_per_min'] = round(60 * progress['indexed'] / max(progress['elapsed_s'], .001), 2)
        print(f'{index}: batch {number}; indexed={progress["indexed"]}; skipped={progress["skipped"]}; '
              f'errors={progress["errors"]}; seconds={progress["elapsed_s"]}; docs/min={progress["docs_per_min"]}', flush=True)
        if checkpoint:
            checkpoint()


def run(cfg, *, apply=False, types=ALLOWED_TYPES, limit=None, bulk_size=50, client=None, checkpoint=None):
    if not types or set(types) - set(ALLOWED_TYPES):
        raise ValueError('Only FAR and CAR_4B are authorized for this load')
    if bulk_size < 1 or bulk_size > 50 or (limit is not None and limit < 1):
        raise ValueError('bulk_size must be 1..50 and limit positive')
    started = perf_counter()
    records, _, _ = build_documents(cfg, types=types, limit=limit)
    edges, unresolved = build_relations(records, cfg)
    edges = [r for r in edges if r['relation_type'] in ALLOWED_RELATIONS]
    unresolved = [r for r in unresolved if r['relation_type'] in ALLOWED_RELATIONS]
    report = {'mode': 'apply' if apply else 'dry_run', 'started_at': datetime.now(timezone.utc).isoformat(),
              'types': list(types), 'limit': limit, 'bulk_size': bulk_size,
              'planned_documents': {kind: sum(r['_source']['doc_type'] == kind for r in records) for kind in types},
              'planned_relations': {kind: sum(r['relation_type'] == kind for r in edges) for kind in ALLOWED_RELATIONS},
              'unresolved_relations': len(unresolved),
              'documents': {'indexed': 0, 'skipped': 0, 'errors': 0, 'request_errors': 0},
              'relations': {'indexed': 0, 'skipped': 0, 'errors': 0, 'request_errors': 0}}
    def save():
        report['total_elapsed_s'] = round(perf_counter() - started, 3)
        if checkpoint:
            checkpoint(report, unresolved)
    if not apply:
        save()
        return report
    own_client = client is None
    client = client or get_client(cfg)
    try:
        index, graph = cfg['elasticsearch']['index'], cfg['elasticsearch']['relations_index']
        report['indices'] = {index: ensure_index(client, index, build_mapping(cfg)),
                             graph: ensure_index(client, graph, build_relations_mapping())}
        save()
        upload(client, index, records, bulk_size, report['documents'], save)
        client.indices.refresh(index=index)
        report['cluster_document_counts'] = {
            kind: client.count(index=index, query={'term': {'doc_type': kind}})['count'] for kind in types}
        if report['cluster_document_counts'] != report['planned_documents'] and limit is None:
            raise RuntimeError('Cluster document counts differ from canonical corpus')
        edge_items = [{'_id': r['relation_id'], '_source': r} for r in edges]
        upload(client, graph, edge_items, bulk_size, report['relations'], save)
        client.indices.refresh(index=graph)
        report['cluster_relation_counts'] = {
            kind: client.count(index=graph, query={'term': {'relation_type': kind}})['count'] for kind in ALLOWED_RELATIONS}
        report['finished_at'] = datetime.now(timezone.utc).isoformat()
        save()
        return report
    except Exception as exc:
        report['failure'] = f'{type(exc).__name__}: {exc}'
        save()
        raise
    finally:
        if own_client:
            client.close()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--types', default=','.join(ALLOWED_TYPES))
    parser.add_argument('--limit', type=int)
    parser.add_argument('--bulk-size', type=int, default=50)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--apply', action='store_true')
    mode.add_argument('--dry-run', action='store_true')
    args = parser.parse_args(argv)
    types = list(dict.fromkeys(s.strip().upper() for s in args.types.split(',')))
    if not types or set(types) - set(ALLOWED_TYPES):
        parser.error('Somente FAR,CAR_4B nesta carga')
    if not 1 <= args.bulk_size <= 50 or (args.limit is not None and args.limit < 1):
        parser.error('--bulk-size: 1..50; --limit: positivo')
    cfg = get_config()
    output = cfg['paths']['processed_dir']
    output.mkdir(parents=True, exist_ok=True)
    suffix = '_sample' if args.limit is not None else ''
    path = output / f'load_far_car{suffix}.json'
    def checkpoint(report, unresolved):
        path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
        with (output / f'relations_unresolved_far_car{suffix}.csv').open('w', encoding='utf-8-sig', newline='') as stream:
            writer = csv.DictWriter(stream, fieldnames=['relation_type', 'source_id', 'source_type', 'target_reference', 'target_type', 'reason', 'source_file'])
            writer.writeheader()
            writer.writerows(unresolved)
    report = run(cfg, apply=args.apply, types=types, limit=args.limit, bulk_size=args.bulk_size, checkpoint=checkpoint)
    print(json.dumps(report, ensure_ascii=True, indent=2))
    return report


if __name__ == '__main__':
    main()
