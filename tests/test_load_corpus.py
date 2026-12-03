from unittest.mock import Mock

import pytest

from src.vectordb import load_corpus
from tests.test_prepare_indices import setup


def test_dry_run_does_not_connect_and_restricts_types(tmp_path, monkeypatch):
    cfg = setup(tmp_path)
    client = Mock(side_effect=AssertionError('No network'))
    monkeypatch.setattr(load_corpus, 'get_client', client)
    report = load_corpus.run(cfg)
    assert report['planned_documents'] == {'FAR': 3, 'CAR_4B': 2}
    assert report['planned_relations'] == {'derived_from': 2, 'supersedes': 1}
    client.assert_not_called()
    with pytest.raises(ValueError):
        load_corpus.run(cfg, types=['AC'], apply=True)


def test_recreates_incompatible_empty_index_and_preserves_nonempty():
    client = Mock()
    client.indices.exists.return_value = True
    client.indices.get_mapping.return_value = {'idx': {'mappings': {'properties': {'old': {'type': 'keyword'}}}}}
    client.count.return_value = {'count': 0}
    mapping = {'properties': {'new': {'type': 'keyword'}}}
    assert load_corpus.ensure_index(client, 'idx', mapping) == 'recreated_empty'
    client.indices.create.assert_called_once_with(index='idx', mappings=mapping)
    client.indices.delete.reset_mock()
    client.count.return_value = {'count': 1}
    with pytest.raises(RuntimeError, match='nothing deleted'):
        load_corpus.ensure_index(client, 'idx', mapping)
    client.indices.delete.assert_not_called()


def test_existing_mapping_accepts_omitted_default_date_format_without_recreation():
    client = Mock()
    client.indices.exists.return_value = True
    actual = {'properties': {'effective_date': {'type': 'date'}}}
    expected = {'properties': {'effective_date': {'type': 'date', 'format': 'strict_date_optional_time||epoch_millis'}}}
    client.indices.get_mapping.return_value = {'idx': {'mappings': actual}}
    assert load_corpus.ensure_index(client, 'idx', expected) == 'existing'
    client.count.assert_not_called()
    client.indices.delete.assert_not_called()
    assert 'format' not in actual['properties']['effective_date']
    assert not load_corpus.contains_mapping(actual, {'properties': {'effective_date': {'type': 'date', 'format': 'yyyy'}}})


def test_upload_is_create_only_idempotent_and_stops_on_error():
    client = Mock()
    client.options.return_value = client
    item = {'_id': 'ID', '_source': {'content_hash': 'hash', 'doc_type': 'FAR'}}
    client.mget.return_value = {'docs': [{'_id': 'ID', 'found': False}]}
    client.bulk.return_value = {'items': [{'create': {'_id': 'ID', 'status': 201}}]}
    progress = {'indexed': 0, 'skipped': 0, 'errors': 0}
    load_corpus.upload(client, 'idx', [item], 50, progress)
    assert progress['indexed'] == 1
    assert client.bulk.call_args.kwargs['operations'][0] == {'create': {'_index': 'idx', '_id': 'ID'}}
    client.bulk.reset_mock()
    client.mget.return_value = {'docs': [{'_id': 'ID', 'found': True, '_source': item['_source']}]}
    load_corpus.upload(client, 'idx', [item], 50, progress)
    client.bulk.assert_not_called()
    assert progress['skipped'] == 1
    client.mget.return_value = {'docs': [{'_id': 'ID', 'found': False}]}
    client.bulk.return_value = {'items': [{'create': {'_id': 'ID', 'status': 429, 'error': {'type': 'busy'}}}]}
    with pytest.raises(RuntimeError, match='bulk failed'):
        load_corpus.upload(client, 'idx', [item], 50, progress)
    assert progress['errors'] == 1


def test_bulk_size_and_passage_budget():
    rows = [{'_id': str(i), '_source': {'passages': [{}] * 200}} for i in range(7)]
    assert [len(b) for b in load_corpus.batches(rows, 50)] == [2, 2, 2, 1]
    assert [len(b) for b in load_corpus.batches(rows, 1)] == [1] * 7


def test_transport_failure_is_reported_and_does_not_retry():
    client = Mock()
    client.options.return_value = client
    client.mget.return_value = {'docs': [{'_id': 'ID', 'found': False}]}
    client.bulk.side_effect = TimeoutError('timeout')
    checkpoint = Mock()
    progress = {'indexed': 0, 'skipped': 0, 'errors': 0}
    with pytest.raises(TimeoutError):
        load_corpus.upload(client, 'idx', [{'_id': 'ID', '_source': {'content_hash': 'hash'}}], 50, progress, checkpoint)
    assert progress['request_errors'] == 1 and progress['docs_per_min'] == 0
    client.bulk.assert_called_once()
    checkpoint.assert_called_once()
