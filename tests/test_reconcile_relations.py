from collections import Counter
from unittest.mock import Mock

import pytest

from src.vectordb import reconcile_relations as module
from tests.test_relations_fixes import item


def setup(tmp_path, monkeypatch):
    corpus, car = tmp_path / 'corpus', tmp_path / 'car'
    corpus.mkdir(); car.mkdir()
    cfg = {'paths': {'corpus_dir': corpus, 'car_dir': car, 'processed_dir': tmp_path / 'processed'},
           'elasticsearch': {'index': 'docs', 'relations_index': 'edges'}}
    records = [item('a', 'ELOS', 'finding', raw={'cfr_section': 'Sec. 25.999(a)',
               'source_url': 'https://drs.faa.gov/browse/excelExternalWindow/a'}), item('b', 'SC', '25-1-SC')]
    edges = [{'relation_id': 'ab', 'relation_type': 'references_document', 'source_id': 'a', 'target_id': 'b'}]
    unresolved = [{'relation_type': 'references_section', 'source_id': 'a', 'source_type': 'ELOS',
                   'target_reference': '25.999', 'target_type': 'FAR', 'reason': 'section_missing', 'source_file': 'test'}]
    monkeypatch.setattr(module, 'build_documents', lambda cfg: (records, [], None))
    monkeypatch.setattr(module, 'build_relations', lambda rows, cfg: (edges, unresolved))
    return cfg, records, edges, unresolved


def fake_client():
    client, stored = Mock(), {}
    client.options.return_value = client
    def mget(**kwargs):
        if kwargs['index'] == 'docs':
            return {'docs': [{'_id': key, 'found': True} for key in kwargs['ids']]}
        return {'docs': [{'_id': key, 'found': key in stored, '_source': stored.get(key, {})} for key in kwargs['ids']]}
    def bulk(**kwargs):
        operations = kwargs['operations']
        for action, doc in zip(operations[::2], operations[1::2]):
            stored[action['create']['_id']] = doc
        return {'items': [{'create': {'status': 201}} for _ in operations[::2]]}
    client.mget.side_effect = mget
    client.bulk.side_effect = bulk
    client.count.side_effect = lambda **kw: {'count': sum(
        d['relation_type'] == kw['query']['term']['relation_type'] for d in stored.values())}
    return client


def test_dry_run_has_no_cluster_or_file_writes(tmp_path, monkeypatch):
    cfg, *_ = setup(tmp_path, monkeypatch)
    get_client = Mock(side_effect=AssertionError('network'))
    monkeypatch.setattr(module, 'get_client', get_client)
    assert module.run(cfg)['manual_review'] == 1
    get_client.assert_not_called()
    assert not cfg['paths']['processed_dir'].exists()


def test_sample_then_full_is_idempotent_writes_review_and_never_writes_docs(tmp_path, monkeypatch):
    cfg, records, _, missing = setup(tmp_path, monkeypatch)
    client = fake_client()
    result = module.run(cfg, apply=True, limit=1, client=client)
    assert result['run']['indexed'] == 1
    assert not (cfg['paths']['processed_dir'] / 'revisao_manual_relacoes.csv').exists()
    result = module.run(cfg, apply=True, client=client)
    assert result['run']['indexed'] == 0 and result['already_present'] == 1
    assert client.bulk.call_count == 1
    assert all(action['create']['_index'] == 'edges'
               for call in client.bulk.call_args_list for action in call.kwargs['operations'][::2])
    assert (cfg['paths']['processed_dir'] / 'revisao_manual_relacoes.csv').exists()
    embedded = dict(missing[0], reason='correction_is_embedded_without_document_id')
    review = module.review_rows(records, missing + [embedded], cfg)
    assert len(review) == 1 and review[0]['referencia_bruta'] == 'Sec. 25.999(a)'
    assert review[0]['link_drs'].startswith('https://drs.faa.gov/')


def test_missing_endpoint_prevents_write(tmp_path, monkeypatch):
    cfg, *_ = setup(tmp_path, monkeypatch)
    client = fake_client()
    client.mget.side_effect = [
        {'docs': [{'_id': 'ab', 'found': False}]},
        {'docs': [{'_id': 'a', 'found': True}, {'_id': 'b', 'found': False}]}]
    with pytest.raises(ValueError, match='endpoint not indexed'):
        module.run(cfg, apply=True, client=client)
    client.bulk.assert_not_called()


def test_review_appends_suggestions_and_links_and_sorts_by_cause(tmp_path, monkeypatch):
    cfg, records, _, missing = setup(tmp_path, monkeypatch)
    car = item('CAR_4B:4b.156:1', 'CAR_4B', '4b.156')
    car['_source'].update(source_record_id='4b.156', doc_subtype='regulation')
    far = item('far', 'FAR', '25.173', raw={'is_initial': True})
    far['_source']['source_url'] = 'https://drs.faa.gov/browse/excelExternalWindow/far'
    records.extend([car, far])
    missing.append({'relation_type': 'derived_from', 'source_id': '', 'source_type': 'FAR',
                    'target_reference': car['_id'], 'target_type': 'CAR_4B',
                    'reason': 'correspondence_missing', 'source_file': 'map'})
    monkeypatch.setattr(module, 'read_suggestions', lambda _: {'4b.156': [
        {'section': '25.173', 'source': 'revisao_herda_v2.xlsx Confiantes!C31:I31'}]})
    before = [dict(r) for r in missing]
    result = module.review_rows(records, list(reversed(missing)), cfg)
    assert [r['origem'].split()[0] for r in result] == ['CAR_4B', 'ELOS']
    assert result[0]['sugestao_automatica'] == '25.173'
    assert 'Confiantes!C31:I31' in result[0]['fonte_sugestao']
    assert result[0]['link_drs_fr'] == far['_source']['source_url']
    assert result[1]['link_drs_fr'].startswith('https://drs.faa.gov/')
    assert missing == before
