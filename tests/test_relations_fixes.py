from unittest.mock import Mock

import pytest

from src.vectordb.relations import build_relations


@pytest.fixture
def cfg(tmp_path):
    corpus, car = tmp_path / 'part25', tmp_path / 'car'
    corpus.mkdir(); car.mkdir()
    return {'paths': {'corpus_dir': corpus, 'car_dir': car, 'processed_dir': tmp_path / 'processed'}}


def item(identifier, kind, number, *, raw=None, date=None, current=True, title='Rule', docket=''):
    if kind == 'FAR' and date is None:
        date = '1965-01-01'
    doc = {'doc_type': kind, 'doc_number': number, 'source_record_id': identifier,
           'section': number if kind == 'FAR' else '', 'section_refs': [],
           'is_current': current, 'title': title, 'docket': docket}
    if date:
        doc['effective_date'] = date
    return {'_id': identifier, '_source': doc, 'record': raw or {}, 'source_file': 'test.jsonl'}


def test_appendix_subitems_resolve_to_whole_appendix_at_document_date(cfg):
    records = [item('old', 'FAR', 'K25', date='1965-01-01', current=False),
               item('new', 'FAR', 'K25', date='2020-01-01'),
               item('elos', 'ELOS', 'finding', raw={'cfr_section': ['K25.2.2(d)(1)', 'K25.1'],
                                                 'issue_date': '2010-01-01'})]
    edges, unresolved = build_relations(records, cfg)
    refs = [e for e in edges if e['relation_type'] == 'references_section']
    assert [(e['source_id'], e['target_id']) for e in refs] == [('elos', 'old')]
    assert not unresolved


def test_exact_appendix_section_takes_priority_and_missing_parent_stays_unresolved(cfg):
    records = [item('parent', 'FAR', 'K25'), item('exact', 'FAR', 'K25.2'),
               item('elos', 'ELOS', 'finding', raw={'cfr_section': ['K25.2.2', 'Z25.1']})]
    edges, unresolved = build_relations(records, cfg)
    assert any(e['target_id'] == 'exact' for e in edges)
    assert [e['target_reference'] for e in unresolved] == ['Z25.1']


def test_semicolon_joins_digits_without_leaving_truncated_references(cfg):
    raw = {'cfr_section': ['Sec. 25.150;1 03/01/78', 'Sec. 25.150;3 02/01/65',
                           'Sec. 25.154;1 02/01/65', 'Sec. 25.158;7 08/20/90']}
    source = item('policy', 'AIR_POLICY', 'PS', raw=raw)
    source['_source']['section_refs'] = ['25.150', '25.154', '25.158']
    records = [source] + [item(n, 'FAR', n) for n in ['25.1501', '25.1503', '25.1541', '25.1587']]
    edges, unresolved = build_relations(records, cfg)
    assert {e['target_id'] for e in edges} == {'25.1501', '25.1503', '25.1541', '25.1587'}
    assert not unresolved
    assert source['record'] == raw and source['_source']['section_refs'] == ['25.150', '25.154', '25.158']


def test_semicolon_between_complete_section_numbers_is_not_joined(cfg):
    records = [item('policy', 'AIR_POLICY', 'PS', raw={'cfr_section': '25.1301;25.1309'}),
               item('one', 'FAR', '25.1301'), item('two', 'FAR', '25.1309')]
    edges, unresolved = build_relations(records, cfg)
    assert {e['target_id'] for e in edges} == {'one', 'two'}
    assert not unresolved


def test_sc_number_is_document_reference_without_phantom_far(cfg):
    records = [item('elos', 'ELOS', 'finding', raw={'cfr_section': 'Sec. 25.336-SC | 25.571(a)'}),
               item('sc', 'SC', '25-336-SC'), item('far', 'FAR', '25.571')]
    edges, unresolved = build_relations(records, cfg)
    assert {(e['relation_type'], e['target_id']) for e in edges} == {
        ('references_document', 'sc'), ('references_section', 'far')}
    assert not unresolved


@pytest.mark.parametrize('old,new', [('25-12-482-SC', '25-482-SC'),
                                   ('25-283-SC', '25-394-SC'), ('25-871-SC', '25-870-SC')])
def test_correction_old_number_docket_and_title_disambiguate(cfg, old, new):
    records = [item('correction', 'SC', new, title='Special Conditions: Airbus seats; Correction', docket='FAA-2024-2387',
                    raw={'action': 'Final special conditions; correction.',
                         'full_text': f'Correct Special Conditions No. {old.replace("-SC", "- SC")} to {new}.'}),
               item('original', 'SC', old, title='Special Conditions: Airbus seats', docket='FAA-2024-2387'),
               item('wrong-docket', 'SC', old, title='Special Conditions: Airbus seats', docket='FAA-2024-2388'),
               item('wrong-title', 'SC', old, title='Special Conditions: Gulfstream oxygen system', docket='FAA-2024-2387')]
    edges, unresolved = build_relations(records, cfg)
    assert [(e['source_id'], e['target_id']) for e in edges] == [('correction', 'original')]
    assert not unresolved


def test_embedded_correction_remains_without_edge(cfg):
    records = [item('sc', 'SC', '25-1-SC', raw={'full_text_corrections': [
        {'fr_document_number': 'C1-2020-03475', 'text': 'Correction'}]})]
    edges, unresolved = build_relations(records, cfg)
    assert not edges
    assert unresolved[0]['reason'] == 'correction_is_embedded_without_document_id'


def test_existing_correction_with_docket_prefix_is_preserved(cfg):
    records = [item('correction', 'SC', '25-760-SC', title='CORRECTION: Boeing interior design',
                    docket='Docket No. FAA-2019-0329', raw={'action': 'Correction'}),
               item('original', 'SC', '25-760-SC', title='Boeing interior design', docket='FAA-2019-0329')]
    edges, unresolved = build_relations(records, cfg)
    assert len(edges) == 1 and edges[0]['target_id'] == 'original'
    assert not unresolved


def test_correction_without_title_or_docket_match_stays_unresolved(cfg):
    records = [item('correction', 'SC', '25-2-SC', title='Airbus seats Correction', docket='NM1',
                    raw={'action': 'Correction', 'rule_text': 'Correct 25-1-SC'}),
               item('original', 'SC', '25-1-SC', title='Airbus seats', docket='NM2')]
    edges, unresolved = build_relations(records, cfg)
    assert not edges
    assert unresolved[0]['reason'] == 'original_sc_missing_or_ambiguous'


def test_missing_nprm_target_resolves_only_by_notice_and_far_docket(cfg):
    import json
    path = cfg['paths']['corpus_dir'] / 'relacoes_far_nprm.jsonl'
    path.write_text(json.dumps({'relacao': 'motivada_por', 'origem_id': 'far',
                               'destino_id': None, 'destino_notice': '79-15'}) + '\n')
    records = [item('far', 'FAR', '25.1415', raw={'final_rule_docket': '19589'}),
               item('nprm', 'NPRM', '79-15', raw={'docket': '19589'}),
               item('wrong', 'NPRM', '79-15', raw={'docket': '8744'})]
    edges, unresolved = build_relations(records, cfg)
    assert {(e['source_id'], e['target_id']) for e in edges} == {('far', 'nprm'), ('nprm', 'far')}
    assert not unresolved
    records = [r for r in records if r['_id'] != 'nprm']
    edges, unresolved = build_relations(records, cfg)
    assert not edges and unresolved[0]['reason'] == 'target_missing'


def test_manual_4b182_precedes_map_and_targets_initial_far(cfg):
    import json
    (cfg['paths']['car_dir'] / 'mapa_canonico_4b_para_25.json').write_text(json.dumps({'4b.182': '25.289'}))
    car = item('CAR_4B:4b.182:1', 'CAR_4B', '4b.182')
    car['_source'].update(source_record_id='4b.182', section='4b.182', doc_subtype='regulation')
    records = [car, item('initial', 'FAR', '25.239', raw={'is_initial': True}, date='1965-02-01', current=False),
               item('latest', 'FAR', '25.239', date='2000-01-01'), item('wrong', 'FAR', '25.289')]
    edges, missing = build_relations(records, cfg)
    derived = [e for e in edges if e['relation_type'] == 'derived_from']
    assert len(derived) == 1
    assert derived[0]['source_id'] == 'initial' and derived[0]['target_id'] == car['_id']
    assert derived[0]['evidence'] == 'manual'
    assert derived[0]['source_file'] == 'revisao_herda_v2.xlsx Revisão!G9:J9'
    assert not [r for r in missing if r['relation_type'] == 'derived_from']


def test_only_authorized_policies_are_excluded_with_recorded_reason(cfg):
    from src.vectordb.relations import policy_review_exclusions, POLICY_EXCLUSION_REASON
    records = []
    for number in ('4b.171-1', '4b.171-2', '4b.171-3', '4b.362-7', '4b.999-1'):
        row = item('CAR_4B:' + number, 'CAR_4B', number)
        row['_source'].update(source_record_id=number, section=number, doc_subtype='policy')
        records.append(row)
    edges, missing = build_relations(records, cfg)
    assert not edges
    assert [r['target_reference'] for r in missing] == ['CAR_4B:4b.999-1']
    excluded = policy_review_exclusions(records)
    assert len(excluded) == 4 and all(r['reason'] == POLICY_EXCLUSION_REASON for r in excluded)
