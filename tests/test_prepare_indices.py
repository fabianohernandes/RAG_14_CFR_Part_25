import csv
import json
from unittest.mock import Mock

from src.chunking.chunker import TokenCounter
from src.vectordb.corpus_documents import build_documents
from src.vectordb import index_schema
from src.vectordb.prepare_indices import run
from src.vectordb.relations import build_relations


def write_rows(path,rows):
    path.write_text(''.join(json.dumps(row)+'\n' for row in rows),encoding='utf-8')


def setup(tmp_path):
    corpus,car=tmp_path/'part25',tmp_path/'car';corpus.mkdir();car.mkdir()
    cfg={'paths':{'corpus_dir':corpus,'car_dir':car},'elasticsearch':{'index':'pda_rag_part25','relations_index':'pda_rag_part25_relations'},
         'embeddings':{'inference_id':'.elser-2-elasticsearch'}}
    write_rows(corpus/'far_sections.jsonl',[
        {'_id':'25.571@Initial','doc_guid':'F0','section':'25.571','rule_text':'(a) Old rule.','is_initial':True,'effective_date':'1965-02-01','status':'Historical'},
        {'_id':'25.571@25-1','doc_guid':'F1','section':'25.571','rule_text':'(a) New rule.','effective_date':'2000-01-01','is_current':True,'status':'Current'},
        {'_id':'25.59@25-1','doc_guid':'EMPTY','section':'25.59','rule_text':None,'is_current':True}])
    write_rows(car/'cam4b_sections.jsonl',[{'_id':'4b.270','section':'4b.270','type':'regulation','source':'CAM_4b_September_1962','rule_text':'(a) First.'},
                                        {'_id':'4b.270','section':'4b.270','type':'policy','source':'CAM_4b_September_1962','rule_text':'(a) Second.'}])
    (car/'mapa_canonico_4b_para_25.json').write_text(json.dumps({'4b.270':'25.571'}),encoding='utf-8')
    write_rows(corpus/'nprm.jsonl',[{'_id':'N','doc_guid':'N','notice_number':'64-28','summary':'Preamble','regulatory_text':'Sec. 25.571 Proposed rule.'}])
    write_rows(corpus/'sc_sections.jsonl',[{'_id':'SC:1','doc_guid':'SC1','sc_number':'25-1-SC','rule_text':'Condition.','issue_date':'1990-01-01',
                                           'ref_cfr_section':['25.571','25.99999'],'full_text_corrections':[{'fr_document_number':'2020-12345','text':'Correction.'}]}])
    write_rows(corpus/'relacoes_far_nprm.jsonl',[{'relacao':'motivada_por','origem_id':'25.571@Initial','destino_id':'N'},
                                              {'relacao':'no_processo','origem_id':'25.571@Initial','destino_id':'N'}])
    return cfg


def test_ids_collision_translation_empty_and_semantic_alignment(tmp_path):
    cfg=setup(tmp_path)
    records,collisions,_=build_documents(cfg,types=['FAR','CAR_4B','NPRM','SC'],counter=TokenCounter(offline=False))
    assert collisions==[{'source_record_id':'4b.270','count':2,'resolved_ids':['CAR_4B:4b.270:1','CAR_4B:4b.270:2']}]
    assert len({r['_id'] for r in records})==len(records)==7
    empty=next(r['_source'] for r in records if r['_id']=='EMPTY')
    assert empty['has_text'] is False and 'passages' not in empty and 'semantic_content' not in empty
    for item in records:
        doc=item['_source']
        assert doc.get('semantic_content',[])==[p['text'] for p in doc.get('passages',[])]
        assert 'conteudo_ac' not in doc and len(doc['content_hash'])==64
    car=next(r['_source'] for r in records if r['_id']=='CAR_4B:4b.270:1')
    assert car['doc_subtype']=='regulation' and car['source_record_id']=='4b.270'
    assert car['source']=='CAM_4b_September_1962' and 'doc_guid' not in car


def test_relations_ids_date_resolution_dedup_and_missing_correction(tmp_path):
    cfg=setup(tmp_path)
    records,_,_=build_documents(cfg,types=['FAR','CAR_4B','NPRM','SC'],counter=TokenCounter(offline=False))
    edges,missing=build_relations(records,cfg)
    assert len([r for r in edges if r['relation_type']=='proposed_by'])==2
    assert any(r['relation_type']=='supersedes' and r['source_id']=='F1' and r['target_id']=='F0' for r in edges)
    assert any(r['relation_type']=='references_section' and r['source_id']=='SC1' and r['target_id']=='F0' for r in edges)
    assert any(r['relation_type']=='references_section' and r['target_reference']=='25.99999' for r in missing)
    assert any(r['relation_type']=='corrects' and r['reason']=='correction_is_embedded_without_document_id' for r in missing)
    ids={r['_id'] for r in records}
    assert all(r['source_id'] in ids and r['target_id'] in ids for r in edges)


def test_dry_run_has_no_elasticsearch_and_no_corpus_mutations(tmp_path,monkeypatch):
    cfg=setup(tmp_path)
    before={p:p.read_bytes() for p in tmp_path.rglob('*') if p.is_file()}
    client=Mock(side_effect=AssertionError('No network in dry-run'))
    monkeypatch.setattr(index_schema,'get_client',client)
    report,missing=run(cfg,types=['FAR','CAR_4B','NPRM','SC'],counter=TokenCounter(offline=False))
    assert report['documents']['FAR']['docs']==3 and report['documents']['FAR']['with_text']==2
    assert report['mappings']['pda_rag_part25_relations']['properties']['source_id']=={'type':'keyword'}
    assert report['mode']=='dry_run' and missing
    client.assert_not_called()
    assert all(p.read_bytes()==content for p,content in before.items())


def test_current_fallback_and_corrects_existing_node(tmp_path):
    cfg=setup(tmp_path)
    write_rows(cfg['paths']['corpus_dir']/'sc_sections.jsonl',[
        {'_id':'SC:1','doc_guid':'ORIGINAL','sc_number':'25-1-SC','rule_text':'Original.','ref_cfr_section':['25.571'],
         'full_text_corrections':[{'fr_document_number':'2020-12345','text':'Correction.'}]},
        {'_id':'SC:1','doc_guid':'CORRECTION','sc_number':'25-1-SC','full_text':'Correction.',
         'fr_document_number':'2020-12345','title':'CORRECTION: rule','action':'Final special conditions; correction.'}])
    records,_,_=build_documents(cfg,types=['FAR','SC'],counter=TokenCounter(offline=False))
    edges,_=build_relations(records,cfg)
    assert any(r['relation_type']=='corrects' and r['source_id']=='CORRECTION' and r['target_id']=='ORIGINAL' for r in edges)
    assert any(r['relation_type']=='references_section' and r['source_id']=='ORIGINAL' and r['target_id']=='F1' for r in edges)
