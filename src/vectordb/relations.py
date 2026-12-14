"""Grafo em memória. Endpoints sempre pertencem aos documentos preparados."""

from __future__ import annotations

from collections import defaultdict
import hashlib
import json
import re
from difflib import SequenceMatcher

from src.vectordb.corpus_documents import SECTION_REF, date_value, read_jsonl, strings
from src.ingestion.correcoes_referencias import load_corrections


RELATION_TYPES=('derived_from','proposed_by','supersedes','references_section','references_document','corrects')

SC_REFERENCE = re.compile(r'(?<![A-Za-z0-9.])25\.(\d+)-SC\b', re.I)
SC_NUMBER = re.compile(r'(?<![A-Za-z0-9])25\s*[-–]\s*(?:\d+\s*[-–]\s*){1,3}SC\b', re.I)
MANUAL_CORRESPONDENCE = {
    '4b.182': ('25.239', 'revisao_herda_v2.xlsx Revisão!G9:J9'),
}
POLICY_REVIEW_EXCLUSIONS = frozenset(('4b.171-1', '4b.171-2', '4b.171-3', '4b.362-7'))
POLICY_EXCLUSION_REASON = 'policy — sem herda_de por regra do build_relacoes.py'


def policy_review_exclusions(records):
    return [{'id': r['_id'], 'section': r['_source']['source_record_id'],
             'reason': POLICY_EXCLUSION_REASON, 'source_file': 'build_relacoes.py'}
            for r in records if r['_source']['doc_type'] == 'CAR_4B'
            and r['_source'].get('doc_subtype') == 'policy'
            and r['_source']['source_record_id'] in POLICY_REVIEW_EXCLUSIONS]


def reference_texts(raw):
    return [text for key, value in raw.items() if key.startswith(('ref_', 'cfr_'))
            for text in strings(value)]


def normalize_ac_number(value):
    value = re.sub(r'\s+', ' ', str(value).upper().replace('–', '-').replace('—', '-')).strip()
    value = re.sub(r'^AC\s*', '', value)
    if not re.match(r'^\d', value):
        return None
    value = re.sub(r'\bCHG\s*(\d+)', r'CHG \1', value)
    return 'AC ' + value


def ac_supersedes(records):
    """Resolve explicit cancellation links only; never infer a predecessor from dates."""
    acs = [r for r in records if r['_source']['doc_type'] == 'AC']
    by_number = defaultdict(list)
    for row in acs:
        by_number[normalize_ac_number(row['_source']['doc_number'])].append(row)
    links, unresolved = {}, []
    for row in acs:
        for field in ('cancels', 'cancelled_by'):
            for raw in strings(row['record'].get(field) or (row['record'].get('cancelledBy') if field=='cancelled_by' else None)):
                number = normalize_ac_number(raw)
                candidates = by_number.get(number, []) if number else []
                reason = None
                if not number: reason = 'non_ac_cancellation_reference'
                elif not candidates: reason = 'cancelled_ac_not_in_corpus'
                elif len(candidates) != 1: reason = 'cancelled_ac_number_ambiguous'
                elif candidates[0]['_id'] == row['_id']: reason = 'self_cancellation'
                if reason:
                    unresolved.append((row, raw, reason)); continue
                newer, older = (row, candidates[0]) if field=='cancels' else (candidates[0], row)
                new_date = date_value(newer['record'].get('issue_date'))
                old_date = date_value(older['record'].get('issue_date'))
                if new_date and old_date and new_date < old_date:
                    unresolved.append((row, raw, 'cancellation_date_conflict')); continue
                links[(newer['_id'], older['_id'])] = (newer, older)
    # Reject cycles in explicit source metadata rather than materializing a cyclic chain.
    graph = defaultdict(set)
    for source, target in links: graph[source].add(target)
    def reaches(start, target, visited=None):
        visited = set() if visited is None else visited
        if start == target: return True
        if start in visited: return False
        visited.add(start)
        return any(reaches(child, target, visited) for child in graph[start])
    valid = []
    for (source, target), (newer, older) in links.items():
        if reaches(target, source): unresolved.append((newer, older['_source']['doc_number'], 'cancellation_cycle'))
        else: valid.append((newer, older))
    return valid, unresolved


def relation_references(item):
    """Normalize only graph references; canonical/ES document fields stay unchanged."""
    texts = reference_texts(item['record'])
    if not texts:
        return set(item['_source']['section_refs']), set()
    sections, documents = set(), set()
    for text in texts:
        documents.update('25-' + m.group(1) + '-SC' for m in SC_REFERENCE.finditer(text))
        text = SC_REFERENCE.sub(' ', text)
        text = re.sub(r'(?<![A-Za-z0-9.])(25\.\d+);(\d)(?![\d.])', r'\1\2', text)
        sections.update(SECTION_REF.findall(text))
    return sections, documents


def is_correction(item):
    return bool(re.search(r'\bcorrection\b', str(item['record'].get('action') or '')
                          + ' ' + item['_source']['title'], re.I))


def correction_targets(item, records):
    """Old SC number plus docket/title prevents collisions between reused numbers."""
    doc = item['_source']
    text = ' '.join(str(item['record'].get(k) or '') for k in
                    ('full_text', 'rule_text', 'supplementary', 'summary'))
    numbers = {doc['doc_number']}
    numbers.update(re.sub(r'\s+', '', m.group()).replace('–', '-').upper()
                   for m in SC_NUMBER.finditer(text))
    def docket(value):
        value = re.sub(r'^\s*Docket\s+No\.?\s*', '', str(value or ''), flags=re.I)
        return re.sub(r'[^A-Z0-9]', '', value.upper())
    def title(value):
        value = str(value or '').replace('\\n', ' ')
        value = re.sub(r'\bcorrection\b', '', value, flags=re.I)
        return ' '.join(re.findall(r'[a-z0-9]+', value.lower()))
    result = []
    for candidate in records:
        target = candidate['_source']
        if (target['doc_type'] != 'SC' or candidate['_id'] == item['_id']
                or target['doc_number'] not in numbers or is_correction(candidate)):
            continue
        local_docket, target_docket = docket(doc.get('docket')), docket(target.get('docket'))
        if local_docket and target_docket and local_docket != target_docket:
            continue
        local_title, target_title = title(doc['title']), title(target['title'])
        if not local_title or not target_title:
            continue
        if SequenceMatcher(None, local_title, target_title).ratio() >= .85:
            result.append(candidate)
    return result


def build_relations(records,cfg):
    corrections = load_corrections(cfg)
    manual_by_source = defaultdict(list)
    for correction in corrections:
        manual_by_source[correction['source_id']].append(correction)
    by_id={r['_id']:r for r in records}
    by_source=defaultdict(list);far_sections=defaultdict(list);fr_documents=defaultdict(list)
    for item in records:
        doc=item['_source'];kind=doc['doc_type']
        by_source[(kind,doc['source_record_id'])].append(item)
        if kind=='FAR':far_sections[doc['section']].append(item)
        if doc.get('fr_document_number'):fr_documents[doc['fr_document_number']].append(item)
    closed_ids = {r['source_id'] for r in corrections if r['acao']=='closed_without_edge'}
    closed_car_records = {by_id[k]['_source']['source_record_id'] for k in closed_ids
                          if k in by_id and by_id[k]['_source']['doc_type']=='CAR_4B'}
    edges={}; unresolved={}

    def missing(kind,source,source_type,target,target_type,reason,source_file):
        row={'relation_type':kind,'source_id':source or '', 'source_type':source_type,
             'target_reference':str(target or ''),'target_type':target_type,'reason':reason,'source_file':source_file}
        unresolved[tuple(row.values())]=row

    def edge(kind,source,target,evidence,source_file,note=None):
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
        if note:
            edges[key]['note'] = note

    def resolve_source(kind,identifier):
        candidates=by_source.get((kind,str(identifier)),[])
        return candidates[0] if len(candidates)==1 else None

    path=cfg['paths']['corpus_dir']/'relacoes_far_nprm.jsonl'
    for relation in read_jsonl(path) if path.exists() else []:
        old=relation.get('relacao')
        if old not in ('herda_de','motivada_por','no_processo'):continue
        if old=='herda_de' and relation.get('destino_id') in closed_car_records:continue
        kind='derived_from' if old=='herda_de' else 'proposed_by'
        source=resolve_source('FAR',relation.get('origem_id'))
        replacement = next((r for r in manual_by_source.get(source['_id'] if source else '', [])
                            if r['acao'] == 'replace_nprm' and old == 'motivada_por'
                            and r['referencia_bruta'] == relation.get('destino_notice')), None)
        target_type='CAR_4B' if old=='herda_de' else 'NPRM'
        candidates=by_source.get((target_type,str(relation.get('destino_id'))),[])
        # Historical graph rows keep destino_id=null for formerly absent NPRMs.
        # Resolve a newly captured notice only with the FAR docket as confirmation.
        if target_type == 'NPRM' and not relation.get('destino_id') and source is not None:
            notice = relation.get('destino_notice')
            docket = str(source['record'].get('final_rule_docket') or '').strip()
            if notice and docket:
                candidates = [r for r in records if r['_source']['doc_type'] == 'NPRM'
                              and r['_source']['doc_number'] == notice
                              and str(r['record'].get('docket') or '').strip() == docket]
        if replacement:
            target = replacement['alvo_corrigido'][0]
            candidates = [r for r in records if r['_source']['doc_type'] == 'NPRM'
                          and r['_source']['doc_number'] == target['notice']
                          and str(r['record'].get('docket')) == target['docket']
                          and str(source['record'].get('final_rule_docket')) == target['docket']]
        if old=='herda_de':
            candidates=[r for r in candidates if r['_source']['doc_subtype']=='regulation'
                        and (not relation.get('destino_titulo') or r['_source']['title']==relation['destino_titulo'])]
        if source is None or len(candidates)!=1:
            missing(kind,source['_id'] if source else relation.get('origem_id'),'FAR',relation.get('destino_id'),
                    target_type,'source_missing_or_ambiguous' if source is None else
                    ('target_missing' if not candidates else 'target_ambiguous'),path.name)
            continue
        target=candidates[0]
        evidence=('manual' if replacement or relation.get('confianca')=='override_manual' else
                  'official' if old=='herda_de' else 'derived')
        provenance = replacement['fonte'] if replacement else path.name
        edge(kind,source['_id'],target['_id'],evidence,provenance)
        if kind=='proposed_by':edge(kind,target['_id'],source['_id'],evidence,provenance)

    map_path=cfg['paths']['car_dir']/'mapa_canonico_4b_para_25.json'
    correspondence=json.loads(map_path.read_text(encoding='utf-8-sig')) if map_path.exists() else {}
    excluded_policies = {r['id'] for r in policy_review_exclusions(records)}
    for item in records:
        doc=item['_source']
        if doc['doc_type']!='CAR_4B':continue
        if item['_id'] in excluded_policies:continue
        if item['_id'] in closed_ids:continue
        override = MANUAL_CORRESPONDENCE.get(doc['source_record_id']) if doc.get('doc_subtype') == 'regulation' else None
        controlled = next((r for r in manual_by_source.get(item['_id'], []) if r['acao']=='canonical_map'), None)
        section=override[0] if override else correspondence.get(doc['source_record_id'])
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
                    f'capture_required:{section}' if controlled else
                    'correspondence_missing' if section is None else f'far_section_missing_or_ambiguous:{section}',map_path.name)
        else:edge('derived_from',source['_id'],item['_id'],
                  'manual' if override or controlled or doc['section']=='4b.270' else 'official',
                  override[1] if override else controlled.get('fonte_mapa', map_path.name) if controlled else map_path.name)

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

    ac_links, ac_missing = ac_supersedes(records)
    for newer, older in ac_links:
        edge('supersedes', newer['_id'], older['_id'], 'official', newer['source_file'])
    for row, raw, reason in ac_missing:
        missing('supersedes', row['_id'], 'AC', raw, 'AC', reason, row['source_file'])

    for item in records:
        doc=item['_source'];kind=doc['doc_type']
        if kind not in ('SC','ELOS','EXEMPTION','AC','AIR_POLICY'):continue
        raw=item['record']
        date=next((date_value(raw.get(k)) for k in ('issue_date','publish_date','effective_date','petition_date')
                   if date_value(raw.get(k))),None)
        sections, document_numbers = relation_references(item)
        for correction in manual_by_source.get(item['_id'], []):
            if correction['acao'] not in ('correct_reference', 'ignore_reference'):
                continue
            sections.difference_update(SECTION_REF.findall(correction['referencia_bruta']))
            for target in correction['alvo_corrigido']:
                if target['doc_type'] == 'FAR':
                    sections.discard(target['section'])
                if target['doc_type'] == 'CAR_4B':
                    targets = [r for r in by_source.get(('CAR_4B', target['section']), [])
                               if r['_source']['doc_subtype'] == 'regulation']
                else:
                    versions = far_sections.get(target['section'], [])
                    if target.get('amendment'):
                        targets = [r for r in versions if r['_source'].get('amendment') == target['amendment']]
                    else:
                        eligible = [r for r in versions if date and r['_source'].get('effective_date')
                                    and r['_source']['effective_date'] <= date]
                        latest = max((r['_source']['effective_date'] for r in eligible), default=None)
                        targets = ([r for r in eligible if r['_source']['effective_date']==latest] if eligible
                                   else [r for r in versions if r['_source']['is_current']])
                if len(targets) == 1:
                    edge('references_section', item['_id'], targets[0]['_id'], 'manual',
                         correction['fonte'], target.get('note'))
                else:
                    missing('references_section', item['_id'], kind, target['section'], target['doc_type'],
                            'manual_target_missing_or_ambiguous', correction['fonte'])
        for number in sorted(document_numbers):
            targets = [r for r in records if r['_source']['doc_type'] == 'SC'
                       and r['_source']['doc_number'] == number]
            if len(targets) == 1:
                edge('references_document', item['_id'], targets[0]['_id'], 'derived', item['source_file'])
            else:
                missing('references_document', item['_id'], kind, number, 'SC',
                        'document_missing_or_ambiguous', item['source_file'])
        for section in sorted(sections):
            versions=far_sections.get(section,[])
            if not versions and re.fullmatch(r'[A-Z]25(?:\.\d+)+', section):
                versions=far_sections.get(section.split('.')[0],[])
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
        if not is_correction(item):continue
        targets=correction_targets(item,records)
        if len(targets)==1:edge('corrects',item['_id'],targets[0]['_id'],'official',item['source_file'])
        else:missing('corrects',item['_id'],'SC',doc['doc_number'],'SC','original_sc_missing_or_ambiguous',item['source_file'])
    result=sorted(edges.values(),key=lambda r:(r['relation_type'],r['source_id'],r['target_id']))
    assert all(r['source_id'] in by_id and r['target_id'] in by_id for r in result)
    return result,sorted(unresolved.values(),key=lambda r:tuple(str(v) for v in r.values()))
