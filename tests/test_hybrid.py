from unittest.mock import Mock

import pytest

from src.retrieval.hybrid import history, query_bodies, reciprocal_rank_fusion, search


def test_rrf_formula_and_filters_on_both_branches():
    ranked = reciprocal_rank_fusion([[{'_id': 'a'}, {'_id': 'b'}], [{'_id': 'b'}, {'_id': 'a'}]])
    assert ranked[0]['_score'] == pytest.approx(1 / 61 + 1 / 62)
    for body in query_bodies('query'):
        assert body['query']['bool']['filter'] == [{'term': {'status': 'Current'}}]
    for body in query_bodies('25.571', current=False):
        assert body['query']['bool']['filter'] == []


def test_search_uses_semantic_chunk_to_return_position():
    source = {'doc_type': 'FAR', 'doc_number': '25.571', 'amendment': '25-1',
              'passages': [{'position': 'a', 'text': 'First text.'}, {'position': 'b', 'text': 'Matching text.'}]}
    lexical = {'_id': 'ID', '_source': source}
    semantic = {**lexical, 'highlight': {'semantic_content': ['Matching text.']}}
    client = Mock()
    client.search.side_effect = [{'hits': {'hits': [lexical]}}, {'hits': {'hits': [semantic]}}]
    result = search(client, {'elasticsearch': {'index': 'idx'}, 'retrieval': {'rrf_rank_constant': 60}}, 'query')
    assert result[0]['position'] == 'b' and result[0]['position_source'] == 'semantic_highlight'
    assert result[0]['score'] == pytest.approx(2 / 61)
    assert 'semantic_content' in client.search.call_args.kwargs['body']['query']['bool']['must'][0]['match']


def test_history_preserves_all_versions_and_walks_to_car():
    client = Mock()
    versions = [{'_id': 'old', '_source': {'doc_type': 'FAR', 'doc_number': '25.571', 'amendment': 'Initial', 'status': 'Historical'}},
                {'_id': 'new', '_source': {'doc_type': 'FAR', 'doc_number': '25.571', 'amendment': '25-1', 'status': 'Current'}}]
    edges = [{'_source': {'relation_type': 'supersedes', 'source_id': 'new', 'target_id': 'old', 'target_type': 'FAR'}},
             {'_source': {'relation_type': 'derived_from', 'source_id': 'old', 'target_id': 'car', 'target_type': 'CAR_4B'}}]
    client.search.side_effect = [{'hits': {'hits': versions}}, {'hits': {'hits': edges}}]
    client.mget.return_value = {'docs': [{'_id': 'car', 'found': True, '_source': {'doc_number': '4b.270'}}]}
    result = history(client, {'elasticsearch': {'index': 'idx', 'relations_index': 'graph'}})
    assert [r['id'] for r in result['chains'][0]] == ['new', 'old', 'car']
    assert len(result['versions']) == 2
