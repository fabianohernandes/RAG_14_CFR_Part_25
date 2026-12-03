"""Tarefa 5c: somente dry-run local, sem cliente Elasticsearch ou chamadas de rede.

python -m src.vectordb.prepare_indices --limit 1
python -m src.vectordb.prepare_indices
"""

from __future__ import annotations

import argparse
from collections import Counter,defaultdict
import csv
import json

from src.vectordb.corpus_documents import SOURCES,build_documents
from src.vectordb.index_schema import build_mapping,build_relations_mapping
from src.vectordb.relations import RELATION_TYPES,build_relations
from utils.config import get_config


def describe(values):
    return {'mean':round(sum(values)/len(values),2) if values else 0,'max':max(values,default=0)}


def statistics(records,counter):
    groups=defaultdict(list)
    for record in records:groups[record['_source']['doc_type']].append(record['_source'])
    results={}
    for kind,docs in groups.items():
        passages=[p for doc in docs for p in doc.get('passages',[])]
        with_text=sum(doc['has_text'] for doc in docs)
        fallback=sum(doc['structure_fallback'] for doc in docs)
        results[kind]={'docs':len(docs),'with_text':with_text,'passages':len(passages),
            'words_per_passage':describe([len(p['text'].split()) for p in passages]),
            'tokens_per_passage':describe([counter(p['text']) for p in passages]),
            'words_per_document':describe([sum(len(p['text'].split()) for p in doc.get('passages',[])) for doc in docs]),
            'tokens_per_document':describe([sum(counter(p['text']) for p in doc.get('passages',[])) for doc in docs]),
            'fallback_docs':fallback,'fallback_percent_of_with_text':round(100*fallback/with_text,2) if with_text else 0}
    return results


def examples(records):
    chosen={}
    for kind in ('FAR','CAR_4B','SC'):
        candidates=[r for r in records if r['_source']['doc_type']==kind and r['_source']['has_text']]
        preferred=[r for r in candidates if (kind=='FAR' and r['_source']['section']=='25.571' and r['_source']['is_current'])
                   or (kind=='CAR_4B' and r['_source']['section']=='4b.270' and r['_source']['doc_subtype']=='regulation')]
        if kind=='SC':
            preferred=[r for r in candidates if {'header','body'} <= {p['kind'] for p in r['_source']['passages']}]
            preferred=[r for r in preferred if 'correction' not in str(r['record'].get('action') or '').lower()
                       and not r['_source']['title'].upper().startswith('CORRECTION:')
                       and r['_source']['doc_number'].startswith('25-')]
            preferred=sorted(preferred,key=lambda r:(len(r['_source']['passages']),r['_id']))
        if not candidates:continue
        item=(preferred or candidates)[0]
        chosen[kind]={'id':item['_id'],'doc_number':item['_source']['doc_number'],
                      'passages':[{'position':p['position'],'kind':p['kind'],'preview':p['text'][:80]} for p in item['_source']['passages']]}
    return chosen


def run(cfg, *, types=None,limit=None,counter=None):
    records,collisions,counter=build_documents(cfg,types=types,limit=limit,counter=counter)
    edges,unresolved=build_relations(records,cfg)
    created=Counter(r['relation_type'] for r in edges);missing=Counter(r['relation_type'] for r in unresolved)
    report={'mode':'dry_run','token_estimator':counter.method,'documents':statistics(records,counter),
            'relations':{kind:{'edges':created[kind],'unresolved':missing[kind]} for kind in RELATION_TYPES},
            'car_4b_collisions':collisions,'examples':examples(records),
            'mappings':{cfg['elasticsearch']['index']:build_mapping(cfg),
                        cfg['elasticsearch']['relations_index']:build_relations_mapping()}}
    # Validação local contra o mapping estrito antes de emitir o relatório.
    properties=build_mapping(cfg)['properties']
    for item in records:
        doc=item['_source']
        if set(doc)-set(properties):raise ValueError(f'Unmapped fields: {set(doc)-set(properties)}')
        if doc.get('semantic_content',[]) != [p['text'] for p in doc.get('passages',[])]:
            raise ValueError('Passages and semantic_content are not aligned')
    return report,unresolved


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--limit',type=int)
    parser.add_argument('--types',default=','.join(SOURCES))
    parser.add_argument('--dry-run',action='store_true',help='Sempre dry-run nesta etapa')
    args=parser.parse_args(argv)
    types=list(dict.fromkeys(s.strip().upper() for s in args.types.split(',')))
    if any(kind not in SOURCES for kind in types):parser.error('Tipo desconhecido')
    if args.limit is not None and args.limit<1:parser.error('--limit deve ser positivo')
    cfg=get_config()
    report,unresolved=run(cfg,types=types,limit=args.limit)
    output=cfg['paths']['processed_dir'];output.mkdir(parents=True,exist_ok=True)
    # Um teste limitado não substitui os resultados do dry-run completo.
    suffix='_sample' if args.limit is not None else ''
    report_path=output/f'index_dry_run{suffix}.json'
    report_path.write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    unresolved_path=output/f'relations_unresolved{suffix}.csv'
    with unresolved_path.open('w',encoding='utf-8-sig',newline='') as stream:
        writer=csv.DictWriter(stream,fieldnames=['relation_type','source_id','source_type','target_reference','target_type','reason','source_file'])
        writer.writeheader();writer.writerows(unresolved)
    print(json.dumps({k:v for k,v in report.items() if k!='mappings'},ensure_ascii=True,indent=2))
    print(f'Report: {report_path.name}; unresolved: {unresolved_path.name}')
    return report


if __name__=='__main__':main()
