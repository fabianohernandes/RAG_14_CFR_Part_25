"""Busca BM25 + semantic_text com RRF local; consultas somente leitura."""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import html
import json
import re

from src.vectordb.es_client import get_client
from utils.config import get_config


QUERIES = ('damage tolerance evaluation of structure', 'fatigue strength fail safe', '25.571')
FIELDS = ['doc_type', 'doc_number', 'amendment', 'effective_date', 'status', 'passages', 'doc_subtype']


def reciprocal_rank_fusion(rankings, rank_constant=60):
    scores, hits = {}, {}
    for ranking in rankings:
        seen = set()
        for rank, hit in enumerate(ranking, 1):
            identifier = hit['_id']
            if identifier in seen:
                continue
            seen.add(identifier)
            scores[identifier] = scores.get(identifier, 0) + 1 / (rank_constant + rank)
            hits.setdefault(identifier, hit)
    return [{**hits[key], '_score': scores[key]} for key in sorted(scores, key=lambda k: (-scores[k], k))]


def query_bodies(text, current=True, window=50):
    filters = [{'term': {'status': 'Current'}}] if current else []
    lexical = {'bool': {'filter': filters, 'must': [{'bool': {'should': [
        {'term': {'doc_number': {'value': text, 'boost': 10}}},
        {'match': {'title': {'query': text, 'boost': 2}}},
        {'nested': {'path': 'passages', 'score_mode': 'max',
                    'query': {'match': {'passages.text': text}},
                    'inner_hits': {'name': 'best_passage', 'size': 1}}}], 'minimum_should_match': 1}}]}}
    semantic = {'bool': {'filter': filters, 'must': [{'match': {'semantic_content': text}}]}}
    common = {'size': window, '_source': FIELDS}
    return ({**common, 'query': lexical},
            {**common, 'query': semantic, 'highlight': {'fields': {'semantic_content': {
                'type': 'semantic', 'number_of_fragments': 1, 'order': 'score'}}}})


def norm(text):
    return re.sub(r'\s+', ' ', html.unescape(re.sub(r'</?em>', '', text))).strip()


def passage_position(lexical, semantic):
    source = (semantic or lexical)['_source']
    passages = source.get('passages', [])
    fragments = (semantic or {}).get('highlight', {}).get('semantic_content', [])
    if fragments:
        fragment = norm(fragments[0])
        for passage in passages:
            if fragment and fragment == norm(passage['text']):
                return passage['position'], 'semantic_highlight'
    inner = (lexical or {}).get('inner_hits', {}).get('best_passage', {}).get('hits', {}).get('hits', [])
    if inner:
        return inner[0]['_source']['position'], 'bm25_inner_hit'
    return (passages[0]['position'], 'first_passage_metadata_match') if passages else (None, 'metadata_only')


def search(client, cfg, text, *, current=True, top_k=3, window=50):
    bm25, semantic = query_bodies(text, current=current, window=window)
    index = cfg['elasticsearch']['index']
    lexical_hits = client.search(index=index, body=bm25)['hits']['hits']
    semantic_hits = client.search(index=index, body=semantic)['hits']['hits']
    lex = {r['_id']: r for r in lexical_hits}
    sem = {r['_id']: r for r in semantic_hits}
    result = []
    for item in reciprocal_rank_fusion([lexical_hits, semantic_hits], cfg['retrieval']['rrf_rank_constant'])[:top_k]:
        source = item['_source']
        position, method = passage_position(lex.get(item['_id']), sem.get(item['_id']))
        result.append({'id': item['_id'], 'doc_type': source['doc_type'], 'doc_number': source['doc_number'],
                       'amendment': source.get('amendment'), 'effective_date': source.get('effective_date'),
                       'position': position, 'position_source': method, 'score': item['_score']})
    return result


def history(client, cfg, section='25.571'):
    index, graph = cfg['elasticsearch']['index'], cfg['elasticsearch']['relations_index']
    result = client.search(index=index, body={'size': 10000, '_source': FIELDS,
        'query': {'bool': {'filter': [{'term': {'doc_type': 'FAR'}}, {'term': {'section': section}}]}},
        'sort': [{'effective_date': 'asc'}, {'amendment': 'asc'}]})
    versions = [{'id': r['_id'], **{k: v for k, v in r['_source'].items() if k != 'passages'}} for r in result['hits']['hits']]
    relations = client.search(index=graph, body={'size': 10000, 'query': {'bool': {'filter': [
        {'terms': {'source_id': [r['id'] for r in versions]}},
        {'terms': {'relation_type': ['supersedes', 'derived_from']}}]}}})['hits']['hits']
    edges = [r['_source'] for r in relations]
    target_ids = sorted({r['target_id'] for r in edges if r['target_type'] == 'CAR_4B'})
    ancestors = client.mget(index=index, ids=target_ids, source_includes=FIELDS)['docs'] if target_ids else []
    ancestors = [{'id': r['_id'], **{k: v for k, v in r['_source'].items() if k != 'passages'}} for r in ancestors if r.get('found')]
    by_source = {}
    for edge in edges:
        by_source.setdefault(edge['source_id'], []).append(edge)
    def walk(identifier, seen):
        if identifier in seen:
            raise RuntimeError('Cycle in supersedes/derived_from chain')
        outgoing = by_source.get(identifier, [])
        if not outgoing:
            return [[{'id': identifier}]]
        return [[{'id': identifier, 'relation': edge['relation_type']}] + suffix
                for edge in sorted(outgoing, key=lambda e: (e['relation_type'], e['target_id']))
                for suffix in walk(edge['target_id'], seen | {identifier})]
    chains = [chain for row in versions if row.get('status') == 'Current' for chain in walk(row['id'], set())]
    return {'versions': versions, 'car_4b_ancestors': ancestors, 'edges': edges, 'chains': chains}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--limit', type=int, default=3)
    args = parser.parse_args(argv)
    if args.limit < 1:
        parser.error('--limit deve ser positivo')
    cfg = get_config()
    client = get_client(cfg)
    try:
        report = {'executed_at': datetime.now(timezone.utc).isoformat(), 'rrf_rank_constant': cfg['retrieval']['rrf_rank_constant'],
                  'rank_window_size': 50, 'current': {q: search(client, cfg, q) for q in QUERIES[:args.limit]},
                  'historical_search': search(client, cfg, '25.571', current=False, top_k=100),
                  'history': history(client, cfg)}
    finally:
        client.close()
    path = cfg['paths']['processed_dir'] / 'hybrid_far_car_results.json'
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print(json.dumps(report, ensure_ascii=True, indent=2))
    return report


if __name__ == '__main__':
    main()
