"""Grafo em memória. Endpoints sempre pertencem aos documentos preparados."""

from __future__ import annotations

from collections import defaultdict
import hashlib
import json
import re

from src.vectordb.corpus_documents import date_value, read_jsonl


RELATION_TYPES=('derived_from','proposed_by','supersedes','references_section','corrects')


def build_relations(records,cfg):
    by_id={r['_id']:r for r in records}
    by_source=defaultdict(list);far_sections=defaultdict(list);fr_documents=defaultdict(list)
    for item in records:
        doc=item['_source'];kind=doc['doc_type']
        by_source[(kind,doc['source_record_id'])].append(item)
        if kind=='FAR':far_sections[doc['section']].append(item)
        if doc.get('fr_document_number'):fr_documents[doc['fr_document_number']].append(item)
    edges={}; unresolved={}

    def missing(kind,source,source_type,target,target_type,reason,source_file):
        row={'relation_type':kind,'source_id':source or '', 'source_type':source_type,
             'target_reference':str(target or ''),'target_type':target_type,'reason':reason,'source_file':source_file}
        unresolved[tuple(row.values())]=row

    def edge(kind,source,target,evidence,source_file):
        if source not in by_id or target not in by_id:
            missing(kind,source,by_id.get(source,{}).get('_source',{}).get('doc_type',''),target,'',
                    'endpoint_not_in_documents',source_file);return
        key=(kind,source,target)
        if key in edges:
            priority={'derived':0,'official':1,'manual':2}
            if priority[evidence]<=priority[edges[key]['evidence']]:return
        relation_id=hashlib.sha256(json.dumps(key,separators=(',',':')).encode()).hexdigest()
        edges[key]={'relation_id':relation_id,'relation_type':kind,'source_id':source,
                    'source_type':by_id[source]['_source']['doc_type'],'target_id':target,
                    'target_type':by_id[target]['_source']['doc_type'],'evidence':evidence,'source_file':source_file}

    def resolve_source(kind,identifier):
        candidates=by_source.get((kind,str(identifier)),[])
        return candidates[0] if len(candidates)==1 else None

    path=cfg['paths']['corpus_dir']/'relacoes_far_nprm.jsonl'
    for relation in read_jsonl(path) if path.exists() else []:
        old=relation.get('relacao')
        if old not in ('herda_de','motivada_por','no_processo'):continue
        kind='derived_from' if old=='herda_de' else 'proposed_by'
        source=resolve_source('FAR',relation.get('origem_id'))
        target_type='CAR_4B' if old=='herda_de' else 'NPRM'
        candidates=by_source.get((target_type,str(relation.get('destino_id'))),[])
        if old=='herda_de':
            candidates=[r for r in candidates if r['_source']['doc_subtype']=='regulation'
                        and (not relation.get('destino_titulo') or r['_source']['title']==relation['destino_titulo'])]
        if source is None or len(candidates)!=1:
            missing(kind,source['_id'] if source else relation.get('origem_id'),'FAR',relation.get('destino_id'),
                    target_type,'source_missing_or_ambiguous' if source is None else
                    ('target_missing' if not candidates else 'target_ambiguous'),path.name)
            continue
        target=candidates[0]
        evidence=('manual' if relation.get('confianca')=='override_manual' else
                  'official' if old=='herda_de' else 'derived')
        edge(kind,source['_id'],target['_id'],evidence,path.name)
        if kind=='proposed_by':edge(kind,target['_id'],source['_id'],evidence,path.name)

    map_path=cfg['paths']['car_dir']/'mapa_canonico_4b_para_25.json'
    correspondence=json.loads(map_path.read_text(encoding='utf-8-sig')) if map_path.exists() else {}
    for item in records:
        doc=item['_source']
        if doc['doc_type']!='CAR_4B':continue
        section=correspondence.get(doc['source_record_id'])
        if section=='NOT_A_RULE':continue
        candidates=far_sections.get(section,[])
        initial=[r for r in candidates if r['record'].get('is_initial')]
        if len(initial)==1:source=initial[0]
        elif len(initial)>1:source=None
        else:
            dated=[r for r in candidates if r['_source'].get('effective_date')]
            source=min(dated,key=lambda r:(r['_source']['effective_date'],r['_id'])) if dated else None
        if source is None:
            missing('derived_from','','FAR',item['_id'],'CAR_4B',
                    'correspondence_missing' if section is None else f'far_section_missing_or_ambiguous:{section}',map_path.name)
        else:edge('derived_from',source['_id'],item['_id'],'manual' if doc['section']=='4b.270' else 'official',map_path.name)

    for section,versions in far_sections.items():
        dated=sorted((r for r in versions if r['_source'].get('effective_date')),
                     key=lambda r:(r['_source']['effective_date'],r['record'].get('amendment_seq',0),r['_id']))
        for item in versions:
            if not item['_source'].get('effective_date'):
                missing('supersedes',item['_id'],'FAR',section,'FAR','effective_date_missing',item['source_file'])
        for previous,current in zip(dated,dated[1:]):
            if current['_source']['effective_date']==previous['_source']['effective_date']:
                missing('supersedes',current['_id'],'FAR',section,'FAR','same_effective_date_ambiguous',current['source_file'])
            else:edge('supersedes',current['_id'],previous['_id'],'derived',current['source_file'])

    for item in records:
        doc=item['_source'];kind=doc['doc_type']
        if kind not in ('SC','ELOS','EXEMPTION','AC','AIR_POLICY'):continue
        raw=item['record']
        date=next((date_value(raw.get(k)) for k in ('issue_date','publish_date','effective_date','petition_date')
                   if date_value(raw.get(k))),None)
        for section in doc['section_refs']:
            versions=far_sections.get(section,[])
            eligible=[r for r in versions if date and r['_source'].get('effective_date')
                      and r['_source']['effective_date']<=date]
            if eligible:
                latest=max(r['_source']['effective_date'] for r in eligible)
                targets=[r for r in eligible if r['_source']['effective_date']==latest]
            else:targets=[r for r in versions if r['_source']['is_current']]
            if len(targets)==1:edge('references_section',item['_id'],targets[0]['_id'],'derived',item['source_file'])
            else:missing('references_section',item['_id'],kind,section,'FAR',
                         'section_missing' if not versions else 'version_missing_or_ambiguous',item['source_file'])

    corrects_seen=set()
    for item in records:
        if item['_source']['doc_type']!='SC':continue
        for correction in item['record'].get('full_text_corrections') or []:
            number=correction['fr_document_number']
            candidates=[r for r in fr_documents.get(number,[]) if r['_source']['doc_type']=='SC' and r['_id']!=item['_id']]
            if len(candidates)==1:
                edge('corrects',candidates[0]['_id'],item['_id'],'official',item['source_file'])
                corrects_seen.add(candidates[0]['_id'])
            else:missing('corrects',number,'SC',item['_id'],'SC',
                         'correction_is_embedded_without_document_id' if not candidates else 'correction_document_ambiguous',item['source_file'])
    for item in records:
        doc=item['_source']
        if doc['doc_type']!='SC' or item['_id'] in corrects_seen:continue
        if item['record'].get('full_text_corrections'):continue
        if not re.search(r'\bcorrection\b',str(item['record'].get('action') or '')+' '+doc['title'],re.I):continue
        targets=[r for r in records if r['_source']['doc_type']=='SC' and r['_id']!=item['_id']
                 and r['_source']['doc_number']==doc['doc_number'] and not r['_source']['title'].upper().startswith('CORRECTION:')]
        if len(targets)==1:edge('corrects',item['_id'],targets[0]['_id'],'official',item['source_file'])
        else:missing('corrects',item['_id'],'SC',doc['doc_number'],'SC','original_sc_missing_or_ambiguous',item['source_file'])
    result=sorted(edges.values(),key=lambda r:(r['relation_type'],r['source_id'],r['target_id']))
    assert all(r['source_id'] in by_id and r['target_id'] in by_id for r in result)
    return result,sorted(unresolved.values(),key=lambda r:tuple(str(v) for v in r.values()))
