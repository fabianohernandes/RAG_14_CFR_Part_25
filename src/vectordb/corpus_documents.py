"""Leitura canônica e conversão para documentos ES, exclusivamente em memória."""

from __future__ import annotations

from collections import Counter, defaultdict
from datetime import datetime
import hashlib
import json
import re

from src.chunking.chunker import TokenCounter, chunk_record
from src.ingestion.descartes_drs import excluded_guids, normalized_guid


SOURCES = {
    'FAR':('corpus_dir','far_sections.jsonl'), 'CAR_4B':('car_dir','cam4b_sections.jsonl'),
    'NPRM':('corpus_dir','nprm.jsonl'), 'SC':('corpus_dir','sc_sections.jsonl'),
    'ELOS':('corpus_dir','elos_index.jsonl'), 'EXEMPTION':('corpus_dir','exemptions_index.jsonl'),
    'AC':('corpus_dir','ac_index.jsonl'), 'AIR_POLICY':('corpus_dir','policies_index.jsonl'),
}


def read_jsonl(path):
    return [json.loads(line) for line in path.read_text(encoding='utf-8-sig').splitlines() if line.strip()]


def date_value(value):
    if not isinstance(value,str) or not value.strip() or value=='_EMPTY_': return None
    value=value.strip()
    try: return datetime.fromisoformat(value.replace('Z','+00:00')).date().isoformat()
    except ValueError: pass
    for fmt in ('%m/%d/%Y','%m-%d-%Y','%B %d, %Y','%b %d, %Y','%m/%d/%Y %H:%M:%S'):
        try:return datetime.strptime(value,fmt).date().isoformat()
        except ValueError:pass
    return None


def strings(value):
    if isinstance(value,list):return [s for item in value for s in strings(item)]
    if value is None or isinstance(value,dict):return []
    value=str(value).strip()
    return [value] if value and value!='_EMPTY_' else []


SECTION_REF = re.compile(r'(?<![A-Za-z0-9.])(?:[A-Z]25(?:\.\d+)?|25\.\d+)(?!\d)')


def section_references(row):
    refs=set()
    for key,value in row.items():
        if key.startswith(('ref_','cfr_')):
            for text in strings(value): refs.update(SECTION_REF.findall(text))
    return sorted(refs)


def build_documents(cfg, *, types=None, limit=None, counter=None, on_error=None):
    counter=counter or TokenCounter()
    types=list(SOURCES) if types is None else types
    records, collisions=[],[]
    for kind in types:
        directory,filename=SOURCES[kind]
        rows=read_jsonl(cfg['paths'][directory]/filename)
        excluded = excluded_guids(cfg, kind)
        rows = [r for r in rows if normalized_guid(r.get('doc_guid') or r.get('guid')) not in excluded]
        counts=Counter(str(row.get('section')) for row in rows) if kind=='CAR_4B' else {}
        sequence=Counter(); assigned=defaultdict(list)
        for ordinal,row in enumerate(rows):
            if limit is not None and ordinal>=limit: break
            try:
                original=row.get('_id') or row.get('doc_guid') or row.get('guid')
                if kind=='CAR_4B':
                    section=str(row['section']);sequence[section]+=1
                    identifier=f'CAR_4B:{section}:{sequence[section]}'
                    assigned[section].append(identifier)
                else:
                    identifier=row.get('doc_guid') or row.get('guid')
                    if not identifier:raise ValueError(f'{kind}: missing document GUID at record {ordinal+1}')
                result=chunk_record(kind,row,counter,cfg.get('chunking'))
                number=(row.get('section') if kind in ('FAR','CAR_4B') else row.get({
                    'NPRM':'notice_number','SC':'sc_number','ELOS':'finding_number','EXEMPTION':'exemption_number',
                    'AC':'ac_number','AIR_POLICY':'policy_number'}[kind]))
                related=[c['fr_document_number'] for c in row.get('full_text_corrections') or []]
                related += [d['fr_document_number'] for d in row.get('fr_related_documents') or []]
                document={
                    'doc_type':kind,'doc_number':str(number or ''),'source_record_id':str(original or ''),
                    'title':row.get('title') or row.get('subject') or '',
                    'status':row.get('status') or ('Historical' if kind=='CAR_4B' else ''),
                    'part':'4b' if kind=='CAR_4B' else str(row.get('part') or '25'),
                    'section':row.get('section') or '', 'section_refs':section_references(row),
                    'amendment':row.get('amendment') or '',
                    'is_current':bool(row.get('is_current')) if kind=='FAR' else row.get('status')=='Current',
                    'has_text':bool(result.passages),'doc_subtype':row.get('type') if kind=='CAR_4B' else '',
                    'source':row.get('source') or filename,
                    'source_url':row.get('document_url') or row.get('source_url') or row.get('download_url') or '',
                    'docket':row.get('docket_fr') or row.get('docket') or row.get('docket_number') or row.get('final_rule_docket') or '',
                    'fr_document_number':row.get('fr_document_number') or '',
                    'applicant':row.get('applicant') or row.get('petitioner_name') or row.get('company_name') or '',
                    'aircraft_models':strings(row.get('model') or row.get('model_series') or row.get('equipment')),
                    'related_fr_documents':sorted(set(related)),
                    'has_corrections':bool(row.get('full_text_corrections')) or str(row.get('title','')).upper().startswith('CORRECTION:'),
                    'correction_supersedes_rule':bool(row.get('correction_supersedes_rule')),
                    'source_format':result.source_format,'structure_fallback':result.structure_fallback,
                    'full_text':result.full_text,
                    'content_hash':hashlib.sha256(json.dumps(result.passages,ensure_ascii=False,sort_keys=True,
                                                             separators=(',',':')).encode('utf-8')).hexdigest(),
                }
                if kind!='CAR_4B':document['doc_guid']=identifier
                for target,keys in [('publication_date',('publish_date','publication_date','issue_date','petition_date')),
                                    ('effective_date',('effective_date',))]:
                    value=next((date_value(row.get(key)) for key in keys if date_value(row.get(key))),None)
                    if value:document[target]=value
                if result.passages:
                    document['passages']=result.passages
                    document['semantic_content']=[p['text'] for p in result.passages]
                records.append({'_id':identifier,'_source':document,'record':row,'source_file':filename})
            except Exception as exc:
                if on_error is None:
                    raise
                on_error(kind, row, exc)
        if kind=='CAR_4B':
            collisions=[{'source_record_id':section,'count':counts[section],'resolved_ids':ids}
                        for section,ids in assigned.items() if counts[section]>1]
    ids=[r['_id'] for r in records]
    if len(ids)!=len(set(ids)):raise ValueError('Duplicate Elasticsearch document IDs')
    return records,collisions,counter
