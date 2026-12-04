import json
from unittest.mock import Mock

from src.ingestion import capture_referenced_nprm as module


def write(path, rows):
    path.write_text(''.join(json.dumps(r) + '\n' for r in rows), encoding='utf-8')


def setup(tmp_path):
    corpus = tmp_path / 'corpus'; corpus.mkdir()
    cfg = {'paths': {'corpus_dir': corpus, 'processed_dir': tmp_path / 'processed'}}
    write(corpus / 'nprm.jsonl', [])
    write(corpus / 'nprm_dockets.jsonl', [])
    write(corpus / 'far_sections.jsonl', [
        {'_id': 'far1', 'nprm_notice': '79-15', 'final_rule_docket': '19589'},
        {'_id': 'far2', 'nprm_notice': '64-21', 'final_rule_docket': '5025'},
        {'_id': 'far3', 'nprm_notice': '68-4', 'final_rule_docket': '10915'}])
    return cfg


def raw(number='79-15', docket='19589', guid='G1'):
    return {'documentGuid': guid, 'drs:documentNumber': number, 'drs:nprmDocket': docket,
            'drs:title': 'Technical Standard Orders Revision', 'drs:partNumber': ['Part 21'],
            'drs:nprmIssueDate': '1979-09-21', 'drs:nprmRegulatoryText': 'Proposed rule. ' * 100}


def test_dry_run_has_no_writes_and_uses_notice_without_part_filter(tmp_path):
    cfg = setup(tmp_path); client = Mock(); client.iter_documents.return_value = iter([raw()])
    before = {p: p.read_bytes() for p in cfg['paths']['corpus_dir'].iterdir()}
    result = module.run(cfg, limit=1, client=client)
    assert result['records'][0]['status'] == 'planned' and result['captured'] == 0
    assert client.iter_documents.call_args.kwargs['filters'] == {'drs:documentNumber': ['79-15']}
    assert all(p.read_bytes() == value for p, value in before.items())
    assert not cfg['paths']['processed_dir'].exists()


def test_append_backup_dockets_format_and_idempotence(tmp_path):
    cfg = setup(tmp_path); client = Mock(); client.iter_documents.side_effect = lambda *a, **kw: iter([raw()])
    path = cfg['paths']['corpus_dir'] / 'nprm.jsonl'
    first = module.run(cfg, limit=1, apply=True, client=client)
    assert first['captured'] == 1 and first['after'] == 1
    record = json.loads(path.read_text())
    assert record['doc_guid'] == 'G1' and record['parts'] == ['Part 21']
    assert 'regulatory_text' in record and not any(k.startswith('_len') for k in record)
    assert first['records'][0]['new_dockets'] == ['19589']
    assert (cfg['paths']['processed_dir'] / first['backup'] / path.name).read_bytes() == b''
    before = path.read_bytes()
    second = module.run(cfg, limit=1, apply=True, client=client)
    assert second['captured'] == 0 and second['skipped'] == 1 and path.read_bytes() == before


def test_divergent_docket_never_captured(tmp_path):
    cfg = setup(tmp_path); client = Mock(); client.iter_documents.return_value = iter([raw('68-4', '8744')])
    result = module.run(cfg, notices=['68-4'], apply=True, client=client)
    assert result['captured'] == 0 and result['errors']
    assert not (cfg['paths']['corpus_dir'] / 'nprm.jsonl').read_text()


def test_default_notices_exclude_68_4_and_stop_on_ambiguity(tmp_path):
    assert module.NOTICES == ('79-15', '64-21')
    cfg = setup(tmp_path); client = Mock(); client.iter_documents.return_value = iter([raw(), raw(guid='G2')])
    result = module.run(cfg, apply=True, client=client)
    assert result['captured'] == 0 and result['errors'] and client.iter_documents.call_count == 1
