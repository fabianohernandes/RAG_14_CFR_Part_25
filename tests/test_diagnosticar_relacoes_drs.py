import json
from unittest.mock import Mock

import pytest

from src.ingestion import diagnosticar_relacoes_drs as diag


def page(documents):
    return {'summary': {'totalItems': len(documents), 'hasMoreItems': False}, 'documents': documents}


def config(tmp_path):
    corpus = tmp_path / 'corpus'; corpus.mkdir()
    (corpus / 'far_sections.jsonl').write_text('', encoding='utf-8')
    (corpus / 'nprm.jsonl').write_text('', encoding='utf-8')
    return {'paths': {'corpus_dir': corpus, 'processed_dir': tmp_path / 'processed'}}


def test_queries_include_all_statuses_use_positive_control_and_do_not_capture(tmp_path):
    cfg = config(tmp_path)
    client = Mock()
    client.list_page.side_effect = [page([{'drs:sectionNumber': ['Sec. 25.571']}]), page([])]
    report = diag.run(cfg, client=client, limit=1)
    assert report['queries'][0]['exists'] is False
    assert report['queries'][0]['reason'] == 'not_found_in_drs_exact_metadata_queries'
    assert client.list_page.call_args.kwargs['filters'] == {'drs:sectionNumber': ['Sec. 25.187', '25.187']}
    client.download.assert_not_called()
    assert not cfg['paths']['processed_dir'].exists()


def test_failed_control_cannot_report_absence(tmp_path):
    client = Mock(); client.list_page.return_value = page([])
    with pytest.raises(ValueError, match='positive control failed'):
        diag.run(config(tmp_path), client=client, limit=1)


def test_status_and_missing_part_metadata_recorded_and_report_only_written(tmp_path):
    cfg = config(tmp_path); client = Mock()
    client.list_page.side_effect = [page([{'drs:sectionNumber': ['Sec. 25.571']}]),
        page([{'drs:sectionNumber': ['Sec. 25.187'], 'drs:status': 'Historical', 'documentGuid': 'G'}])]
    result = diag.run(cfg, client=client, limit=1, apply=True)['queries'][0]
    assert result['statuses'] == {'Historical': 1}
    assert result['reason'] == 'drs_part25_metadata_missing_or_other_part'
    assert json.loads((cfg['paths']['processed_dir'] / 'diagnostico_relacoes_drs.json').read_text())['queries'][0] == result
    assert (cfg['paths']['corpus_dir'] / 'far_sections.jsonl').read_text() == ''


def test_fetch_detects_incomplete_pages():
    client = Mock(); client.list_page.return_value = {'summary': {'totalItems': 1, 'hasMoreItems': False}, 'documents': []}
    with pytest.raises(ValueError, match='Incomplete'):
        diag.fetch(client, 'FAR', {})


def test_full_crosscheck_includes_reserved_and_compares_nprm_docket(tmp_path, monkeypatch):
    cfg = config(tmp_path)
    monkeypatch.setattr(diag, 'SECTIONS', ('25.187',))
    monkeypatch.setattr(diag, 'NOTICES', ('68-4',))
    (cfg['paths']['corpus_dir'] / 'far_sections.jsonl').write_text(json.dumps(
        {'_id': '25.1415@25-29', 'nprm_notice': '68-4', 'final_rule_docket': '10915'}) + '\n')
    client = Mock()
    client.list_page.side_effect = [
        page([{'drs:sectionNumber': ['Sec. 25.571']}]),
        page([{'drs:documentNumber': '64-28'}]), page([]),
        page([{'drs:documentNumber': '68-4', 'drs:nprmDocket': '8744',
               'drs:partNumber': ['Part 91'], 'drs:status': 'Current'}]),
        page([{'drs:sectionNumber': ['Sec. 25.999 [Reserved]'], 'drs:status': 'Historical'}])]
    result = diag.run(cfg, client=client)
    assert result['far_part25_crosscheck']['documents'] == 1
    assert result['far_part25_crosscheck']['statuses'] == {'Historical': 1}
    notice = result['queries'][1]
    assert notice['exists'] and notice['docket_matches_reference'] is False
    assert notice['reason'] == 'drs_part25_metadata_missing_or_other_part'
    assert all('drs:status' not in call.kwargs['filters'] for call in client.list_page.call_args_list)
