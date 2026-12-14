import csv
from copy import deepcopy
import json
from unittest.mock import Mock

import pytest

from src.ingestion import correcoes_referencias as importer
from src.vectordb.relations import build_relations
from src.vectordb.sync_manual_relations import plan_changes
from tests.test_relations_fixes import item


@pytest.fixture
def cfg(tmp_path):
    paths = {k: tmp_path / k for k in ('corpus_dir', 'car_dir', 'processed_dir', 'reviews_dir')}
    for p in paths.values(): p.mkdir()
    return {'paths': paths}


def save_decisions(cfg, rows):
    path = importer.corrections_path(cfg); path.parent.mkdir(exist_ok=True)
    path.write_text(json.dumps(rows), encoding='utf-8')


def decision(source, raw, targets, action='correct_reference', task=1):
    return {'origem': source, 'source_id': source, 'referencia_bruta': raw, 'alvo_corrigido': targets,
            'acao': action, 'item': task, 'motivo': 'Decisão do especialista', 'fonte': 'decisoes.xlsx Casos!E12'}


def test_import_preserves_raw_numeric_reference_and_xlsx_provenance(cfg, monkeypatch):
    workbook_path = cfg['paths']['reviews_dir'] / 'revisao_manual_relacoes_decisoes.xlsx'
    workbook_path.write_bytes(b'fixture')
    queue = cfg['paths']['processed_dir'] / 'revisao_manual_relacoes.csv'
    with queue.open('w', newline='', encoding='utf-8-sig') as f:
        writer = csv.DictWriter(f, fieldnames=['origem', 'referencia_bruta']); writer.writeheader()
        writer.writerows([{'origem': 'EXEMPTION 23894 [EX]', 'referencia_bruta': '25.00'},
                         {'origem': 'EXEMPTION 38 [OLD]', 'referencia_bruta': '25.80'}])
    workbook = Mock()
    workbook.__getitem__ = Mock(return_value=Mock())
    workbook.__getitem__.return_value.iter_rows.return_value = iter([
        ('Origem', 'Referência', 'Decisão'), ('EXEMPTION 23894', 25, 'CAR 4b.362(c) Amdt 4b-5'),
        ('EXEMPTION 38', 25.8, 'Antigo CAR; descartar')])
    monkeypatch.setattr(importer, 'load_workbook', lambda *a, **kw: workbook)
    result = importer.compile_corrections(cfg)['correcoes']
    assert result[0]['referencia_bruta'] == '25.00'
    assert result[0]['alvo_corrigido'][0]['note'] == '4b.362(c) Amdt 4b-5'
    assert result[1]['referencia_bruta'] == '25.80' and result[1]['acao'] == 'exclude_document'
    assert result[0]['fonte'].endswith('Casos!E2')
    assert not importer.corrections_path(cfg).exists()


def test_manual_reference_promotes_existing_edge_without_changing_raw_metadata(cfg):
    source = item('E', 'ELOS', 'finding', raw={'cfr_section': '25.9333(a) | 25.933'})
    records = [source, item('F', 'FAR', '25.933')]; before = deepcopy(records)
    save_decisions(cfg, [decision('E', 'Sec. 25.9333(a)', [{'doc_type': 'FAR', 'section': '25.933'}])])
    edges, missing = build_relations(records, cfg)
    assert len(edges) == 1 and not missing
    assert edges[0]['evidence'] == 'manual' and edges[0]['source_file'].endswith('Casos!E12')
    assert records == before
    old = dict(edges[0], evidence='derived', source_file='old')
    changes = plan_changes(edges, [{'_id': old['relation_id'], '_source': old}], importer.load_corrections(cfg))
    assert [r['action'] for r in changes] == ['index']
    assert plan_changes(edges, [{'_id': edges[0]['relation_id'], '_source': edges[0]}], importer.load_corrections(cfg)) == []


def test_manual_amendment_overrides_date_selection(cfg):
    old, new = item('old', 'FAR', '25.981'), item('new', 'FAR', '25.981', date='2020-01-01')
    old['_source']['amendment'] = '25-102'; new['_source']['amendment'] = '25-125'
    save_decisions(cfg, [decision('E', '25.102', [{'doc_type':'FAR','section':'25.981','amendment':'25-102'}])])
    edges, _ = build_relations([item('E','ELOS','finding',raw={'cfr_section':'25.102','issue_date':'2024-01-01'}), old, new], cfg)
    assert next(r for r in edges if r['relation_type']=='references_section')['target_id'] == 'old'


def test_car_targets_are_regulations_and_notes_are_preserved(cfg):
    targets = []
    for section in ['4b.362','4b.383','4b.651']:
        for kind in ['regulation', 'policy']:
            row = item(section+kind, 'CAR_4B', section)
            row['_source'].update(source_record_id=section, section=section, doc_subtype=kind)
            targets.append(row)
    # Policies lack maps in this fixture; only references_section edges are relevant.
    correction = decision('E','25.00',[{'doc_type':'CAR_4B','section':s,'note':s+' note'} for s in ['4b.362','4b.383','4b.651']],task=2)
    save_decisions(cfg,[correction])
    edges, missing = build_relations([item('E','EXEMPTION','23894',raw={'cfr_reference':'25.00'})]+targets,cfg)
    refs = [r for r in edges if r['relation_type']=='references_section']
    assert len(refs)==3 and all(r['target_id'].endswith('regulation') for r in refs)
    assert all(r['note'].endswith(' note') and r['evidence']=='manual' for r in refs)
    assert not [r for r in missing if r['relation_type']=='references_section']


def test_ignored_reference_keeps_other_valid_references(cfg):
    save_decisions(cfg,[decision('P','25.15',[],action='ignore_reference',task=5)])
    edges, missing=build_relations([item('P','AIR_POLICY','policy',raw={'cfr_section':'25.15 | 25.773'}),item('F','FAR','25.773')],cfg)
    assert len(edges)==1 and not missing


def test_nprm_71_7_replaces_68_4_without_altering_far_record(cfg):
    path=cfg['paths']['corpus_dir']/'relacoes_far_nprm.jsonl'
    path.write_text(json.dumps({'relacao':'motivada_por','origem_id':'F','destino_id':None,'destino_notice':'68-4'})+'\n')
    save_decisions(cfg,[decision('F','68-4',[{'doc_type':'NPRM','notice':'71-7','docket':'10915'}],action='replace_nprm',task=4)])
    records=[item('F','FAR','25.1415',raw={'final_rule_docket':'10915'}),
             item('N71','NPRM','71-7',raw={'docket':'10915'}),item('N68','NPRM','68-4',raw={'docket':'8744'})]
    edges,missing=build_relations(records,cfg)
    assert {(e['source_id'],e['target_id']) for e in edges}=={('F','N71'),('N71','F')}
    assert all(e['evidence']=='manual' for e in edges) and not missing


def test_canonical_map_is_authoritative_over_automatic_suggestion(cfg):
    (cfg['paths']['car_dir']/'mapa_canonico_4b_para_25.json').write_text(json.dumps({'4b.156':'25.187'}))
    car=item('C','CAR_4B','4b.156');car['_source'].update(source_record_id='4b.156',section='4b.156',doc_subtype='regulation')
    save_decisions(cfg,[decision('C','25.187',[],action='canonical_map',task=6)])
    edges,missing=build_relations([car,item('F','FAR','25.173')],cfg)
    assert not edges and missing[0]['reason']=='capture_required:25.187'


def test_unrelated_graph_deletion_is_rejected():
    old={'relation_id':'unrelated','source_id':'A','target_id':'B'}
    with pytest.raises(ValueError,match='outside manual scope'):
        plan_changes([], [{'_id':'unrelated','_source':old}], [decision('C','25.1',[])])
