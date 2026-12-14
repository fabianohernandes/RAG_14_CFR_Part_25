"""Completa apenas arestas ausentes, sem reindexar documentos.

python -m src.vectordb.reconcile_relations --limit 1 --apply
python -m src.vectordb.reconcile_relations --apply
"""
from __future__ import annotations

import argparse
from collections import Counter
import csv
import json
import re

from src.vectordb.corpus_documents import build_documents
from src.vectordb.es_client import get_client
from src.vectordb.load_remaining import atomic_json, new_run, now, upload_resumable
from src.vectordb.relations import build_relations, reference_texts, policy_review_exclusions
from src.vectordb.review_suggestions import read_suggestions
from utils.config import get_config


UNRESOLVED_FIELDS = ('relation_type', 'source_id', 'source_type', 'target_reference',
                     'target_type', 'reason', 'source_file')
REVIEW_FIELDS = ('origem', 'referencia_bruta', 'causa', 'link_drs',
                 'sugestao_automatica', 'fonte_sugestao', 'link_drs_fr')


def far_car_unresolved(row):
    return row['relation_type']=='derived_from' or (row['relation_type']=='supersedes' and row['source_type']=='FAR')


def write_csv(path, fields, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('w', encoding='utf-8-sig', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def review_rows(records, unresolved, cfg):
    by_id = {r['_id']: r for r in records}
    mapping_path = cfg['paths']['car_dir'] / 'mapa_canonico_4b_para_25.json'
    mapping = json.loads(mapping_path.read_text(encoding='utf-8-sig')) if mapping_path.exists() else {}
    old_path = cfg['paths']['corpus_dir'] / 'relacoes_far_nprm.jsonl'
    from src.vectordb.corpus_documents import read_jsonl
    original = read_jsonl(old_path) if old_path.exists() else []
    diagnostic_path = cfg['paths']['processed_dir'] / 'diagnostico_relacoes_drs.json'
    diagnostic = json.loads(diagnostic_path.read_text(encoding='utf-8')) if diagnostic_path.exists() else {}
    drs = {(r['type'], r['reference']): r for r in diagnostic.get('queries', [])}
    suggestions = read_suggestions(cfg['paths'].get('reviews_dir'))
    excluded = {r['id'] for r in policy_review_exclusions(records)}
    rows = []
    for missing in unresolved:
        if missing['reason'] == 'correction_is_embedded_without_document_id':
            continue
        if missing['relation_type'] == 'supersedes' and missing['source_type'] == 'AC':
            continue
        if missing['relation_type'] == 'derived_from' and missing['target_reference'] in excluded:
            continue
        item = by_id.get(missing['source_id'])
        reference, reason = missing['target_reference'], missing['reason']
        if missing['relation_type'] == 'derived_from':
            item = by_id.get(reference)
            reference = mapping.get(item['_source']['source_record_id'], '') if item else ''
            reason = ('Correspondência CAR→FAR não cadastrada' if not reference else
                      f'Mapa CAR→FAR aponta para seção ausente/ambígua: {reference}')
            if missing['reason'].startswith('capture_required:'):
                reason = f'Seção indicada no mapa canônico: {reference}; localizar/capturar somente após OK'
            if not reference:
                reference = '<sem correspondência>'
        elif missing['relation_type'] == 'proposed_by' and item:
            old_id = item['_source']['source_record_id']
            notices = sorted({str(r['destino_notice']) for r in original
                if r.get('origem_id') == old_id and r.get('destino_id') is None
                and r.get('destino_notice')})
            reference = ' | '.join(notices) or reference
            reason = 'NPRM ausente do corpus; consultar diagnóstico DRS'
            findings = [drs[('NPRM', n)] for n in notices if ('NPRM', n) in drs]
            if findings:
                parts = sorted({p for finding in findings for doc in finding['documents']
                                for p in doc.get('drs:partNumber') or []})
                reason = 'NPRM encontrado no DRS sob ' + ', '.join(parts) + '; excluído pelo filtro Part 25'
                if any(not finding.get('docket_matches_reference') for finding in findings):
                    reason += '; docket DRS diverge do FAR: identidade exige conferência'
        elif item and missing['relation_type'] == 'references_section':
            values = [part.strip() for text in reference_texts(item['record'])
                      for part in text.split('|')
                      if re.search(r'(?<![\d.])' + re.escape(reference) + r'(?![\d.])', part)]
            reference = ' | '.join(dict.fromkeys(values)) or reference
            section = missing['target_reference']
            reason = ('Antigo CAR Part 25 (paraquedistas), não FAR Part 25' if section == '25.80'
                      else 'Referência 25.00 sem seção identificável' if section == '25.00'
                      else 'Número inconsistente na origem; conferir texto original' if section in
                      {'25.9333', '25.526', '25.141', '25.902', '25.517', '25.761'}
                      else 'Seção ausente do corpus; consultar diagnóstico DRS')
        search_reference = reference if missing['relation_type'] == 'derived_from' else missing['target_reference']
        finding = drs.get(('FAR', search_reference))
        if finding is not None and not finding['exists']:
            reason += '; não encontrada no DRS em consulta sem filtro de status'
        if item:
            doc, raw = item['_source'], item['record']
            origin = f"{doc['doc_type']} {doc['doc_number']} [{item['_id']}]"
            url = next((raw.get(k) for k in ('document_url', 'source_url')
                        if str(raw.get(k) or '').startswith('https://drs.faa.gov/')), '')
            if not url and doc.get('doc_guid') and re.match(r'^[A-Fa-f0-9]{32}(?:\.\d+)?$', doc['doc_guid']):
                guid = doc['doc_guid']
                url = 'https://drs.faa.gov/browse/excelExternalWindow/' + guid + ('' if '.' in guid else '.0001')
            if not url:
                reason += '; registro sem URL/GUID DRS de origem'
        else:
            origin, url = missing['source_id'], ''
        proposals = suggestions.get(item['_source']['source_record_id'], []) if item else []
        links = [url] if url else []
        if item:
            for key in ('document_url', 'source_url', 'rule_text', 'regulatory_text'):
                for value in re.findall(r'https?://[^\s<>"\[\]]+', str(item['record'].get(key) or '')):
                    value = value.rstrip('.,);')
                    if 'federalregister.gov/' in value or 'govinfo.gov/content/' in value:
                        links.append(value)
        for proposal in proposals:
            candidates = [r for r in records if r['_source']['doc_type'] == 'FAR'
                          and r['_source']['section'] == proposal['section']]
            candidates.sort(key=lambda r: (not r['record'].get('is_initial'),
                                           r['_source'].get('effective_date', '9999'), r['_id']))
            if candidates:
                candidate_url = candidates[0]['_source'].get('source_url', '')
                if candidate_url.startswith(('https://drs.faa.gov/', 'https://www.federalregister.gov/')):
                    links.append(candidate_url)
        rows.append(dict(zip(REVIEW_FIELDS, (origin, reference, reason, url,
            ' | '.join(dict.fromkeys(p['section'] for p in proposals)),
            ' | '.join(dict.fromkeys(p['source'] for p in proposals)),
            ' | '.join(dict.fromkeys(links))))))
    return sorted(rows, key=lambda row: (row['causa'].split(':', 1)[0].split(';', 1)[0].casefold(),
                                         row['origem'], row['referencia_bruta']))


def run(cfg, *, apply=False, limit=None, client=None):
    records, _, _ = build_documents(cfg)
    edges, unresolved = build_relations(records, cfg)
    report = {'mode': 'apply' if apply else 'dry_run', 'limit': limit,
              'relations': dict(Counter(e['relation_type'] for e in edges)),
              'unresolved': dict(Counter(e['relation_type'] for e in unresolved)),
              'manual_review': len(review_rows(records, unresolved, cfg)),
              'review_exclusions': policy_review_exclusions(records)}
    if not apply:
        print(json.dumps(report, ensure_ascii=True, indent=2))
        return report
    own = client is None
    client = client or get_client(cfg)
    try:
        index = cfg['elasticsearch']['relations_index']
        if not client.indices.exists(index=index):
            raise ValueError('Relations index must already exist')
        pending = []
        for offset in range(0, len(edges), 500):
            batch = edges[offset:offset + 500]
            found = {r['_id']: r for r in client.mget(index=index,
                     ids=[e['relation_id'] for e in batch], source_includes=['relation_id'])['docs']}
            for edge in batch:
                old = found.get(edge['relation_id'])
                if old is None or old.get('error'):
                    raise ValueError('Incomplete/error mget of existing relations')
                if old.get('found'):
                    if old.get('_source', {}).get('relation_id') != edge['relation_id']:
                        raise ValueError('Existing relation ID conflict')
                else:
                    pending.append({'_id': edge['relation_id'], '_source': edge})
        report['new_relations'] = dict(Counter(r['_source']['relation_type'] for r in pending))
        report['already_present'] = len(edges) - len(pending)
        selected = pending if limit is None else pending[:limit]
        endpoints = sorted({r['_source'][key] for r in selected for key in ('source_id', 'target_id')})
        found = set()
        for offset in range(0, len(endpoints), 500):
            batch = endpoints[offset:offset + 500]
            found.update(r['_id'] for r in client.mget(index=cfg['elasticsearch']['index'],
                ids=batch, source=False)['docs'] if r.get('found'))
        if found != set(endpoints):
            raise ValueError('Relation endpoint not indexed; no writes performed')
        stats = new_run('reconcile_relations', limit)
        report['run'] = stats
        output = cfg['paths']['processed_dir'] / 'relations_reconciliation.json'
        def checkpoint():
            atomic_json(output, report)
        upload_resumable(client, index, selected, stats, checkpoint, bulk_size=50, label='RELATIONS/FIX')
        client.indices.refresh(index=index)
        report['cluster'] = {kind: client.count(index=index, query={'term': {'relation_type': kind}})['count']
                             for kind in report['relations']}
        if limit is None and stats['errors'] == 0:
            if report['cluster'] != report['relations']:
                raise ValueError('Cluster relation counts differ from prepared graph')
            write_csv(cfg['paths']['processed_dir'] / 'relations_unresolved_far_car.csv', UNRESOLVED_FIELDS,
                      [r for r in unresolved if far_car_unresolved(r)])
            write_csv(cfg['paths']['processed_dir'] / 'relations_unresolved_remaining.csv', UNRESOLVED_FIELDS,
                      [r for r in unresolved if not far_car_unresolved(r)])
            write_csv(cfg['paths']['processed_dir'] / 'revisao_manual_relacoes.csv', REVIEW_FIELDS,
                      review_rows(records, unresolved, cfg))
        stats['finished_at'] = now()
        stats['status'] = ('finished_with_errors' if stats['errors'] else
                           'sample_complete' if limit is not None else 'complete')
        checkpoint()
        print(json.dumps(report, ensure_ascii=True, indent=2))
        return report
    finally:
        if own:
            client.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--limit', type=int)
    parser.add_argument('--apply', action='store_true')
    args = parser.parse_args()
    if args.limit is not None and args.limit < 1:
        parser.error('limit must be positive')
    return run(get_config(), apply=args.apply, limit=args.limit)


if __name__ == '__main__':
    main()
