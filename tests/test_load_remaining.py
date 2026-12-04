import csv
import json
from unittest.mock import Mock

import pytest

from src.chunking.chunker import TokenCounter
from src.vectordb import corpus_documents, load_remaining as loader
from tests.test_prepare_indices import setup, write_rows


def stats():
    return loader.new_run('test')


def item(identifier):
    return {'_id': identifier, '_source': {'doc_type': 'NPRM', 'doc_number': identifier,
                                         'content_hash': 'hash-' + identifier}}


def client_mock():
    client = Mock()
    client.options.return_value = client
    return client


def cfg_fixture(tmp_path):
    cfg = setup(tmp_path)
    cfg['paths']['processed_dir'] = tmp_path / 'processed'
    return cfg


def test_bulk_errors_continue_and_rerun_skips_identical_successes():
    client = client_mock()
    records = [item('old'), item('bad'), item('good')]
    client.mget.return_value = {'docs': [{'_id': 'old', 'found': True, '_source': item('old')['_source']},
        {'_id': 'bad', 'found': False}, {'_id': 'good', 'found': False}]}
    client.bulk.return_value = {'items': [{'create': {'status': 400, 'error': 'bad_document'}}, {'create': {'status': 201}}]}
    first = stats()
    loader.upload_resumable(client, 'idx', records, first, Mock())
    assert (first['indexed'], first['skipped'], first['errors']) == (1, 1, 1)
    assert first['error_details']['bad']['reason'] == 'bad_document'
    client.mget.return_value['docs'][2] = {'_id': 'good', 'found': True, '_source': item('good')['_source']}
    client.bulk.return_value = {'items': [{'create': {'status': 201}}]}
    second = stats()
    loader.upload_resumable(client, 'idx', records, second, Mock())
    assert (second['indexed'], second['skipped'], second['errors']) == (1, 2, 0)
    assert client.bulk.call_args.kwargs['operations'][0]['create']['_id'] == 'bad'


def test_hash_conflict_does_not_overwrite_or_block_neighbor():
    client = client_mock()
    client.mget.return_value = {'docs': [{'_id': 'changed', 'found': True,
        '_source': {'doc_type': 'NPRM', 'content_hash': 'different'}}, {'_id': 'new', 'found': False}]}
    client.bulk.return_value = {'items': [{'create': {'status': 201}}]}
    progress = stats()
    loader.upload_resumable(client, 'idx', [item('changed'), item('new')], progress, Mock())
    assert progress['indexed'] == 1 and progress['errors'] == 1
    assert client.bulk.call_args.kwargs['operations'][0]['create']['_id'] == 'new'


def test_transport_partial_success_reconciles_then_continues_next_batch():
    client = client_mock()
    client.mget.side_effect = [
        {'docs': [{'_id': 'a', 'found': False}, {'_id': 'b', 'found': False}]},
        {'docs': [{'_id': 'a', 'found': True, '_source': item('a')['_source']}, {'_id': 'b', 'found': False}]},
        {'docs': [{'_id': 'c', 'found': False}]}]
    client.bulk.side_effect = [TimeoutError('timeout'), {'items': [{'create': {'status': 201}}]}]
    progress = stats()
    loader.upload_resumable(client, 'idx', [item('a'), item('b'), item('c')], progress, Mock(), bulk_size=2)
    assert progress['indexed'] == 2 and progress['errors'] == 1 and progress['request_errors'] == 1
    assert 'b' in progress['error_details']


def test_conversion_failure_skips_only_bad_record_and_default_still_raises(tmp_path, monkeypatch):
    cfg = cfg_fixture(tmp_path)
    path = cfg['paths']['corpus_dir'] / 'nprm.jsonl'
    write_rows(path, [{'doc_guid': 'bad', 'notice_number': '1'}, {'doc_guid': 'good', 'notice_number': '2', 'summary': 'Text.'}])
    original = corpus_documents.chunk_record
    def transform(kind, row, *args):
        if row['doc_guid'] == 'bad':
            raise ValueError('invalid document')
        return original(kind, row, *args)
    monkeypatch.setattr(corpus_documents, 'chunk_record', transform)
    failed = Mock()
    rows, _, _ = corpus_documents.build_documents(cfg, types=['NPRM'], counter=TokenCounter(offline=False), on_error=failed)
    assert [r['_id'] for r in rows] == ['good']
    failed.assert_called_once()
    with pytest.raises(ValueError, match='invalid document'):
        corpus_documents.build_documents(cfg, types=['NPRM'], counter=TokenCounter(offline=False))


def test_type_checkpoint_and_expected_count(tmp_path):
    cfg = cfg_fixture(tmp_path)
    client = client_mock()
    client.mget.return_value = {'docs': [{'_id': 'N', 'found': False}]}
    client.bulk.return_value = {'items': [{'create': {'status': 201}}]}
    client.search.return_value = {'hits': {'total': {'value': 1}}, 'aggregations': {
        'passages': {'doc_count': 2}, 'with_text': {'doc_count': 1}}}
    progress = loader.open_progress(cfg)
    entry = loader.load_type(client, cfg, progress, 'NPRM', expected=1)
    saved = json.loads((cfg['paths']['processed_dir'] / 'load_progress.json').read_text(encoding='utf-8'))
    assert entry['status'] == 'complete' and entry['count_matches_expected']
    assert saved['types']['NPRM']['cluster'] == {'docs': 1, 'passages': 2, 'with_text': 1}
    assert not (cfg['paths']['processed_dir'] / 'load_progress.json.tmp').exists()


def test_order_sample_gate_and_relations_after_last_type(tmp_path, monkeypatch):
    cfg = cfg_fixture(tmp_path)
    monkeypatch.setattr(loader, 'ORDER', ('NPRM', 'SC'))
    monkeypatch.setattr(loader, 'ensure_index', lambda *a: 'existing')
    calls = []
    def load_type(client, cfg, progress, kind, **kwargs):
        calls.append((kind, kwargs.get('limit')))
        progress['types'][kind] = {'sample_ok': kind != 'NPRM'}
    def load_relations(*args, **kwargs):
        calls.append(('relations', None))
    monkeypatch.setattr(loader, 'load_type', load_type)
    monkeypatch.setattr(loader, 'load_relations', load_relations)
    loader.run(cfg, apply=True, types=['SC', 'NPRM'], client=Mock())
    assert calls == [('NPRM', 1), ('SC', 1), ('SC', None), ('relations', None)]


def test_dry_run_has_no_client_and_preserves_apply_progress(tmp_path, monkeypatch):
    cfg = cfg_fixture(tmp_path)
    client = Mock(side_effect=AssertionError('No network'))
    monkeypatch.setattr(loader, 'get_client', client)
    loader.save_progress(cfg, loader.open_progress(cfg))
    path = cfg['paths']['processed_dir'] / 'load_progress.json'
    before = path.read_bytes()
    result = loader.run(cfg, types=['NPRM'], limit=1)
    assert result['mode'] == 'dry_run' and result['documents']['NPRM']['docs'] == 1
    assert path.read_bytes() == before
    client.assert_not_called()


def test_relations_require_endpoints_in_actual_index(tmp_path, monkeypatch):
    cfg = cfg_fixture(tmp_path)
    monkeypatch.setattr(loader, 'build_documents', lambda *a, **kw: ([], [], None))
    edge = {'relation_id': 'edge', 'relation_type': 'references_section', 'source_id': 'S', 'source_type': 'SC',
            'target_id': 'F', 'target_type': 'FAR', 'evidence': 'derived', 'source_file': 'sc_sections.jsonl'}
    monkeypatch.setattr(loader, 'build_relations', lambda *a: ([edge], []))
    client = client_mock()
    client.mget.return_value = {'docs': [{'_id': 'S', 'found': True}, {'_id': 'F', 'found': False}]}
    client.count.return_value = {'count': 0}
    progress = loader.open_progress(cfg)
    cfg['paths']['processed_dir'].mkdir(parents=True)
    loader.load_relations(client, cfg, progress)
    client.bulk.assert_not_called()
    assert progress['relations']['unresolved']['references_section'] == 1
    with (cfg['paths']['processed_dir'] / 'relations_unresolved_remaining.csv').open(encoding='utf-8-sig', newline='') as stream:
        assert list(csv.DictReader(stream))[0]['reason'] == 'source_or_target_not_indexed'


def test_late_write_reconciliation_preserves_history_without_reindexing():
    client = client_mock()
    client.mget.return_value = {'docs': [{'_id': 'late', 'found': True, '_source': item('late')['_source']},
                                       {'_id': 'different', 'found': True, '_source': {'content_hash': 'wrong'}}]}
    progress = stats()
    progress['errors'] = 2
    progress['error_details'] = {'late': {'reason': 'ConnectionError'}, 'different': {'reason': 'ConnectionError'}}
    loader.reconcile_errors(client, 'idx', [item('late'), item('different')], progress)
    assert progress['errors'] == 1 and progress['recovered_errors'] == 1
    assert progress['error_details']['late']['reason'] == 'ConnectionError'
    assert progress['error_details']['late']['resolved'] is True
    client.bulk.assert_not_called()
