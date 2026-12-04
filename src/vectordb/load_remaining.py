"""Carga retomavel dos tipos restantes, na ordem acordada, sem alterar o corpus.

python -m src.vectordb.load_remaining --types NPRM --limit 1 --apply
python -m src.vectordb.load_remaining --apply
python -m src.vectordb.load_remaining --relations-only --apply

Sem --limit, cada tipo passa pela amostra de um registro antes da carga completa.
"""
from __future__ import annotations

import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeout
import csv
from datetime import datetime, timezone
import json
from time import perf_counter

from src.vectordb.corpus_documents import SOURCES, build_documents
from src.vectordb.es_client import get_client
from src.vectordb.index_schema import build_mapping, build_relations_mapping
from src.vectordb.load_corpus import batches, ensure_index
from src.vectordb.relations import build_relations
from utils.config import get_config


ORDER = ('NPRM', 'SC', 'AIR_POLICY', 'AC', 'EXEMPTION', 'ELOS')
EXPECTED = dict(zip(ORDER, (185, 946, 230, 416, 928, 1482)))
RELATIONS = ('proposed_by', 'references_section', 'references_document', 'corrects')


def now():
    return datetime.now(timezone.utc).isoformat()


def atomic_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + '.tmp')
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    temporary.replace(path)


def open_progress(cfg):
    path = cfg['paths']['processed_dir'] / 'load_progress.json'
    if path.exists():
        result = json.loads(path.read_text(encoding='utf-8'))
        if (result['index'] != cfg['elasticsearch']['index']
                or result['inference_id'] != cfg['embeddings']['inference_id']):
            raise ValueError('Progress belongs to another index/inference endpoint')
        return result
    return {'version': 1, 'created_at': now(), 'index': cfg['elasticsearch']['index'],
            'inference_id': cfg['embeddings']['inference_id'], 'order': list(ORDER),
            'types': {}, 'relations': {}}


def save_progress(cfg, progress):
    progress['updated_at'] = now()
    atomic_json(cfg['paths']['processed_dir'] / 'load_progress.json', progress)


def same_record(existing, item):
    if not existing.get('found'):
        return False
    source = existing.get('_source', {})
    desired = item['_source']
    key = 'content_hash' if 'content_hash' in desired else 'relation_id'
    return (source.get(key) == desired[key]
            and (key != 'content_hash' or source.get('doc_type') == desired['doc_type']))


def lookup(client, index, items):
    docs = client.mget(index=index, ids=[r['_id'] for r in items],
                       source_includes=['content_hash', 'doc_type', 'relation_id'])['docs']
    return {r['_id']: r for r in docs}


def reconcile_errors(client, index, records, stats):
    """A disconnected bulk can finish on ES after the client records an error."""
    by_id = {r['_id']: r for r in records}
    pending = [by_id[key] for key, error in stats['error_details'].items()
               if key in by_id and not error.get('resolved')]
    for batch in batches(pending, 50):
        existing = lookup(client, index, batch)
        for item in batch:
            if same_record(existing.get(item['_id'], {}), item):
                stats['error_details'][item['_id']].update(resolved=True,
                    resolution='confirmed_same_content_hash', resolved_at=now())
    stats['recovered_errors'] = sum(bool(e.get('resolved')) for e in stats['error_details'].values())
    stats['errors'] = sum(not e.get('resolved', False) for e in stats['error_details'].values())


def upload_resumable(client, index, items, stats, checkpoint, *, bulk_size=50, label='', heartbeat_s=30):
    """Item errors are recorded; transport errors are reconciled without blind retries."""
    started = perf_counter()
    def touch():
        stats['elapsed_s'] = round(perf_counter() - started, 3)
        stats['docs_per_min'] = round(60 * stats['indexed'] / max(stats['elapsed_s'], .001), 2)
        checkpoint()
    def fail(item, reason, status=None):
        identifier = item['_id']
        stats['error_details'][identifier] = {'id': identifier,
            'doc_number': item['_source'].get('doc_number'), 'status': status,
            'reason': str(reason), 'recorded_at': now()}
        stats['errors'] = len(stats['error_details'])
    with ThreadPoolExecutor(max_workers=1) as executor:
        for number, batch in enumerate(batches(items, bulk_size), 1):
            stats['batch'] = number
            try:
                existing = lookup(client, index, batch)
            except Exception as exc:
                stats['request_errors'] += 1
                for item in batch:
                    fail(item, f'mget_failed: {type(exc).__name__}: {exc}')
                touch()
                continue
            pending = []
            for item in batch:
                old = existing.get(item['_id'])
                if old is None or old.get('error'):
                    fail(item, f'mget_failed: {old}')
                elif same_record(old, item):
                    stats['skipped'] += 1
                elif old.get('found'):
                    fail(item, 'existing_id_has_different_content_hash_or_type')
                else:
                    pending.append(item)
            if pending:
                passages = sum(len(r['_source'].get('passages', [])) for r in pending)
                stats['pending_ids'] = [r['_id'] for r in pending]
                stats['pending_passages'] = passages
                touch()
                print(f'{label}: batch {number}; submitting={len(pending)}; passages={passages}', flush=True)
                operations = []
                for item in pending:
                    operations.extend([{'create': {'_index': index, '_id': item['_id']}}, item['_source']])
                accounted = set()
                try:
                    # Large canonical documents remain whole; allow their inference to finish.
                    timeout = max(300, min(1800, int(passages * .8) + 120))
                    future = executor.submit(client.options(request_timeout=timeout, max_retries=0).bulk,
                                             operations=operations)
                    while True:
                        try:
                            response = future.result(timeout=heartbeat_s)
                            break
                        except FutureTimeout:
                            if future.done():
                                raise
                            touch()
                            print(f'{label}: batch {number} waiting; elapsed={stats["elapsed_s"]}s; '
                                  f'indexed={stats["indexed"]}; errors={stats["errors"]}', flush=True)
                    body = response.body if hasattr(response, 'body') else response
                    if not isinstance(body, dict) or len(body.get('items', [])) != len(pending):
                        raise RuntimeError('Unexpected bulk response')
                    for item, result in zip(pending, body['items']):
                        result = next(iter(result.values()))
                        status = result['status']
                        if 200 <= status < 300:
                            stats['indexed'] += 1
                        elif status == 409 and same_record(lookup(client, index, [item]).get(item['_id'], {}), item):
                            stats['skipped'] += 1
                        else:
                            fail(item, result.get('error', 'bulk_item_failed'), status)
                        accounted.add(item['_id'])
                except Exception as exc:
                    stats['request_errors'] += 1
                    try:
                        reconciled = lookup(client, index, pending)
                    except Exception:
                        reconciled = {}
                    for item in pending:
                        if item['_id'] in accounted:
                            continue
                        if same_record(reconciled.get(item['_id'], {}), item):
                            stats['indexed'] += 1
                        else:
                            fail(item, f'bulk_request_failed_or_outcome_unknown: {type(exc).__name__}: {exc}')
                stats['pending_ids'] = []
                stats['pending_passages'] = 0
            touch()
            print(f'{label}: batch {number}; indexed={stats["indexed"]}; skipped={stats["skipped"]}; '
                  f'errors={stats["errors"]}; elapsed={stats["elapsed_s"]}s', flush=True)
    touch()


def new_run(phase, limit=None):
    return {'phase': phase, 'limit': limit, 'started_at': now(), 'status': 'running',
            'indexed': 0, 'skipped': 0, 'errors': 0, 'request_errors': 0,
            'error_details': {}, 'elapsed_s': 0}


def check_type(client, index, kind):
    response = client.search(index=index, body={'size': 0, 'track_total_hits': True,
        'query': {'term': {'doc_type': kind}}, 'aggs': {
            'passages': {'nested': {'path': 'passages'}},
            'with_text': {'filter': {'term': {'has_text': True}}}}})
    return {'docs': response['hits']['total']['value'],
            'passages': response['aggregations']['passages']['doc_count'],
            'with_text': response['aggregations']['with_text']['doc_count']}


def load_type(client, cfg, progress, kind, *, limit=None, bulk_size=50, expected=None):
    entry = progress['types'].setdefault(kind, {'runs': []})
    entry.pop('failure', None)
    entry['expected_docs'] = EXPECTED[kind] if expected is None else expected
    entry['status'] = 'running'
    stats = new_run('sample' if limit is not None else 'full', limit)
    entry['runs'].append(stats)
    started = perf_counter()
    def checkpoint():
        stats['total_elapsed_s'] = round(perf_counter() - started, 3)
        entry['elapsed_s'] = round(sum(r.get('total_elapsed_s', 0) for r in entry['runs']), 3)
        save_progress(cfg, progress)
    checkpoint()
    def conversion_error(_, row, exc):
        identifier = str(row.get('doc_guid') or row.get('guid') or row.get('_id') or '<missing_id>')
        stats['error_details'][identifier] = {'id': identifier, 'reason': f'conversion_failed: {type(exc).__name__}: {exc}'}
        stats['errors'] = len(stats['error_details'])
        checkpoint()
    records, _, _ = build_documents(cfg, types=[kind], limit=limit, on_error=conversion_error)
    stats['planned_docs'] = len(records) + stats['errors']
    stats['planned_passages'] = sum(len(r['_source'].get('passages', [])) for r in records)
    upload_resumable(client, cfg['elasticsearch']['index'], records, stats, checkpoint,
                     bulk_size=bulk_size, label=f'{kind}/{stats["phase"]}')
    client.indices.refresh(index=cfg['elasticsearch']['index'])
    reconcile_errors(client, cfg['elasticsearch']['index'], records, stats)
    entry['cluster'] = check_type(client, cfg['elasticsearch']['index'], kind)
    entry['count_matches_expected'] = entry['cluster']['docs'] == entry['expected_docs']
    stats['finished_at'] = now()
    stats['status'] = 'complete' if stats['errors'] == 0 else 'finished_with_errors'
    if limit is not None:
        entry['sample_ok'] = stats['errors'] == 0 and stats['indexed'] + stats['skipped'] == len(records) and len(records) > 0
        entry['status'] = 'sample_complete' if entry['sample_ok'] else 'sample_failed'
    else:
        entry['status'] = 'complete' if entry['count_matches_expected'] and not stats['errors'] else 'needs_attention'
    checkpoint()
    print(f'{kind}: {entry["status"]}; cluster={entry["cluster"]}; expected={entry["expected_docs"]}', flush=True)
    return entry


def reconcile_progress(client, cfg, progress):
    """Read-only on ES; archive recovered failures without repeating inference."""
    for kind, entry in progress['types'].items():
        if kind not in ORDER:
            continue
        pending = any(any(not e.get('resolved') for e in run['error_details'].values())
                      for run in entry.get('runs', []))
        if pending:
            records, _, _ = build_documents(cfg, types=[kind])
            for run in entry['runs']:
                reconcile_errors(client, cfg['elasticsearch']['index'], records, run)
        entry['cluster'] = check_type(client, cfg['elasticsearch']['index'], kind)
        entry['count_matches_expected'] = entry['cluster']['docs'] == entry['expected_docs']
        full = [r for r in entry.get('runs', []) if r['phase'] == 'full']
        if full:
            entry['status'] = 'complete' if entry['count_matches_expected'] and not full[-1]['errors'] else 'needs_attention'
        save_progress(cfg, progress)
    return progress


def load_relations(client, cfg, progress, *, bulk_size=50):
    entry = progress['relations']
    entry['status'] = 'preparing'
    entry.setdefault('runs', [])
    stats = new_run('relations')
    entry['runs'].append(stats)
    def checkpoint():
        save_progress(cfg, progress)
    checkpoint()
    preparation_errors = []
    records, _, _ = build_documents(cfg, on_error=lambda k, r, e: preparation_errors.append({
        'doc_type': k, 'id': r.get('doc_guid') or r.get('guid') or r.get('_id'), 'reason': str(e)}))
    edges, unresolved = build_relations(records, cfg)
    edges = [r for r in edges if r['relation_type'] in RELATIONS]
    unresolved = [r for r in unresolved if r['relation_type'] in RELATIONS]
    entry['preparation_errors'] = preparation_errors
    # Resolve against actual ES documents, including failed/unloaded records.
    endpoint_ids = sorted({r[key] for r in edges for key in ('source_id', 'target_id')})
    found = set()
    for offset in range(0, len(endpoint_ids), 500):
        found.update(r['_id'] for r in client.mget(index=cfg['elasticsearch']['index'],
            ids=endpoint_ids[offset:offset+500], source=False)['docs'] if r.get('found'))
    valid = []
    for edge in edges:
        if edge['source_id'] in found and edge['target_id'] in found:
            valid.append(edge)
        else:
            unresolved.append({'relation_type': edge['relation_type'], 'source_id': edge['source_id'],
                'source_type': edge['source_type'], 'target_reference': edge['target_id'],
                'target_type': edge['target_type'], 'reason': 'source_or_target_not_indexed', 'source_file': edge['source_file']})
    counts = Counter(r['relation_type'] for r in valid)
    missing = Counter(r['relation_type'] for r in unresolved)
    entry['planned'] = dict(counts)
    entry['unresolved'] = {kind: missing[kind] for kind in RELATIONS}
    output = cfg['paths']['processed_dir'] / 'relations_unresolved_remaining.csv'
    with output.open('w', encoding='utf-8-sig', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=['relation_type', 'source_id', 'source_type', 'target_reference', 'target_type', 'reason', 'source_file'])
        writer.writeheader()
        writer.writerows(unresolved)
    items = [{'_id': r['relation_id'], '_source': r} for r in valid]
    entry['status'] = 'running'
    upload_resumable(client, cfg['elasticsearch']['relations_index'], items, stats, checkpoint,
                     bulk_size=bulk_size, label='RELATIONS')
    client.indices.refresh(index=cfg['elasticsearch']['relations_index'])
    entry['cluster'] = {kind: client.count(index=cfg['elasticsearch']['relations_index'],
                       query={'term': {'relation_type': kind}})['count'] for kind in RELATIONS}
    entry['count_matches_expected'] = all(entry['cluster'][kind] == counts[kind] for kind in RELATIONS)
    entry['status'] = 'complete' if entry['count_matches_expected'] and not stats['errors'] else 'needs_attention'
    stats['finished_at'] = now()
    stats['status'] = entry['status']
    checkpoint()
    return entry


def run(cfg, *, apply=False, types=ORDER, limit=None, bulk_size=50, relations_only=False, reconcile_only=False, client=None):
    if set(types) - set(ORDER) or not types or not 1 <= bulk_size <= 50 or (limit is not None and limit < 1):
        raise ValueError('Invalid types, limit or bulk_size')
    types = [kind for kind in ORDER if kind in types]
    if not apply:
        documents, _, counter = build_documents(cfg, types=types, limit=limit)
        report = {'mode': 'dry_run', 'order': types, 'token_estimator': counter.method,
            'documents': {kind: {'docs': sum(r['_source']['doc_type'] == kind for r in documents),
                'passages': sum(len(r['_source'].get('passages', [])) for r in documents if r['_source']['doc_type'] == kind)} for kind in types}}
        atomic_json(cfg['paths']['processed_dir'] / 'load_remaining_dry_run.json', report)
        return report
    progress = open_progress(cfg)
    own = client is None
    client = client or get_client(cfg)
    try:
        if reconcile_only:
            return reconcile_progress(client, cfg, progress)
        progress['indices'] = {cfg['elasticsearch']['index']: ensure_index(client, cfg['elasticsearch']['index'], build_mapping(cfg)),
            cfg['elasticsearch']['relations_index']: ensure_index(client, cfg['elasticsearch']['relations_index'], build_relations_mapping())}
        save_progress(cfg, progress)
        if not relations_only:
            for kind in types:
                try:
                    load_type(client, cfg, progress, kind, limit=limit if limit is not None else 1, bulk_size=bulk_size)
                    if limit is None and progress['types'][kind]['sample_ok']:
                        load_type(client, cfg, progress, kind, bulk_size=bulk_size)
                except Exception as exc:
                    entry = progress['types'].setdefault(kind, {'runs': []})
                    entry['status'] = 'needs_attention'
                    entry['failure'] = f'{type(exc).__name__}: {exc}'
                    save_progress(cfg, progress)
                    print(f'{kind}: error recorded; continuing: {entry["failure"]}', flush=True)
        if relations_only or (limit is None and types == list(ORDER)):
            load_relations(client, cfg, progress, bulk_size=bulk_size)
        save_progress(cfg, progress)
        return progress
    finally:
        if own:
            client.close()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--types', default=','.join(ORDER))
    parser.add_argument('--limit', type=int)
    parser.add_argument('--bulk-size', type=int, default=50)
    parser.add_argument('--relations-only', action='store_true')
    parser.add_argument('--reconcile-only', action='store_true', help='Confere falhas por hash, sem repetir cargas/inferencia')
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--apply', action='store_true')
    mode.add_argument('--dry-run', action='store_true')
    args = parser.parse_args(argv)
    types = [s.strip().upper() for s in args.types.split(',')]
    if not types or set(types) - set(ORDER) or not 1 <= args.bulk_size <= 50 or (args.limit is not None and args.limit < 1):
        parser.error('Tipos invalidos; bulk-size: 1..50; limit: positivo')
    if args.relations_only and args.limit is not None:
        parser.error('--relations-only nao aceita --limit')
    if args.reconcile_only and (args.relations_only or args.limit is not None):
        parser.error('--reconcile-only nao aceita --relations-only/--limit')
    result = run(get_config(), apply=args.apply, types=types, limit=args.limit,
                 bulk_size=args.bulk_size, relations_only=args.relations_only, reconcile_only=args.reconcile_only)
    if args.apply:
        summary = {'types': {k: {f: v for f, v in entry.items() if f != 'runs'} for k, entry in result['types'].items()},
                   'relations': {k: v for k, v in result['relations'].items() if k != 'runs'}}
        print(json.dumps(summary, ensure_ascii=True, indent=2))
    else:
        print(json.dumps(result, ensure_ascii=True, indent=2))
    return result


if __name__ == '__main__':
    main()
