import json
from unittest.mock import Mock

import pytest

from src.ingestion import diagnosticar_revisao as diag


@pytest.mark.parametrize('url,expected', [
    ('https://www.federalregister.gov/d/2020-03475\nCorrection: https://www.federalregister.gov/d/C1-2020-03475', ['2020-03475', 'C1-2020-03475']),
    ('https://www.federalregister.gov/documents/2006/07/07/E6-10596/title', ['E6-10596']),
    ('https://www.federalregister.gov/d/2019-17696', ['2019-17696']),
])
def test_numeros_preservam_correcoes_e_formato_antigo(url, expected):
    assert diag.document_numbers(url) == expected


def test_dominio_externo_rejeitado():
    with pytest.raises(ValueError, match='domínio'):
        diag.document_numbers('https://example.com/d/2019-17696')


def test_classificacao_data_titulo_literal_e_docket_distinto():
    row = {'sc_number': '25-326A-SC', 'docket': '08/22/2019 07:42:50', 'title': 'Título da regra'}
    doc = {'title': 'Título da regra', 'docket_ids': ['FAA-2019-0632', '25-326A-SC']}
    result = diag.classify(row, [doc], ['2019-17696'], [])
    assert result[:2] == ('Docket cadastrado como data/hora', 'provável falso negativo')
    row.update(docket='FAA-2019-0632', title='Título\\n da regra')
    assert diag.classify(row, [doc], ['2019-17696'], [])[0] == 'Título com quebra de linha literal \\n'
    row.update(docket='FAA-2019-9999', title='Título da regra')
    assert diag.classify(row, [doc], ['2019-17696'], [])[:2] == ('Docket numérico divergente', 'dúvida real')


def test_consulta_falha_nao_parece_falso_negativo():
    assert diag.classify({}, [], ['2019-17696'], ['HTTP 429'])[:2] == ('Falha na consulta FR', 'inconclusivo')


def test_link_para_outra_sc_nao_se_confunde_com_correcao_de_numeracao():
    row = {'sc_number': '25-501-SC', 'title': 'Título', 'docket': 'FAA-2013-0920',
           'rule_text': 'URL Correction: URL'}
    original = {'document_number': '2013-25846', 'title': 'Título',
                'docket_ids': ['FAA-2013-0920', '25-13-12-SC']}
    correction = {'document_number': '2016-25063', 'title': 'Título',
                  'docket_ids': ['FAA-2013-0920', '25-501-SC'],
                  'abstract': 'The special conditions number was incorrect.'}
    result = diag.classify(row, [original, correction], ['2013-25846', '2016-25063'], [])
    assert result[0] == 'Múltiplos links: SC e correção'
    assert 'altera número da SC' in result[2]
    assert diag.classify(row, [original], ['2013-25846'], [])[:2] == ('Link aponta para outra SC', 'dúvida real')


def test_docket_numero_fr_nao_fica_oculto_pela_quebra_literal_no_titulo():
    row = {'sc_number': '25-771-SC', 'title': 'Título\\n da regra', 'docket': 'FR Doc No 2020-14992'}
    doc = {'document_number': '2020-14992', 'title': 'Título da regra', 'docket_ids': ['FAA-2020-0285', '25-771-SC']}
    assert diag.classify(row, [doc], ['2020-14992'], [])[:2] == ('Docket contém número FR', 'provável falso negativo')


def test_data_e_prefixo_special_conditions_ausente_sao_detalhados_sem_mudar_corpus():
    row = {'sc_number': '25-793-SC', 'title': 'Título\\n da regra', 'docket': '11/02/2021 11:18:56'}
    doc = {'document_number': '2021-23553', 'title': 'Special Conditions: Título da regra', 'docket_ids': ['FAA-2021-0907', '25-793-SC']}
    assert diag.classify(row, [doc], ['2021-23553'], [])[:2] == ('Docket cadastrado como data/hora', 'provável falso negativo')


def test_somente_csv_gravado_corpus_fila_intactos_e_cache_sem_rede(tmp_path, monkeypatch):
    corpus, processed = tmp_path / 'corpus', tmp_path / 'processed'
    corpus.mkdir()
    processed.mkdir()
    row = {'doc_guid': 'A', 'sc_number': '25-326A-SC', 'title': 'Título', 'docket': 'FAA-2019-0632',
           'rule_text': 'https://www.federalregister.gov/d/2019-17696'}
    (corpus / 'sc_sections.jsonl').write_text(json.dumps(row) + '\n', encoding='utf-8')
    (corpus / 'nprm.jsonl').write_text(json.dumps({'doc_guid': 'B'}) + '\n', encoding='utf-8')
    queue = processed / 'revisao_manual.json'
    queue.write_text(json.dumps([{'tipo': 'SC', 'numero': '25-326A-SC', 'guid': 'A', 'motivo': 'Docket divergente'}]), encoding='utf-8')
    before = {p: p.read_bytes() for p in (queue, corpus / 'sc_sections.jsonl', corpus / 'nprm.jsonl')}
    monkeypatch.setattr(diag, 'get_config', lambda: {'paths': {'corpus_dir': corpus, 'processed_dir': processed}})
    client = Mock()
    response = Mock()
    response.json.return_value = {'document_number': '2019-17696', 'title': 'Título', 'docket_ids': ['FAA-2019-0632', '25-326A-SC']}
    client.get.return_value = response
    monkeypatch.setattr(diag, 'FederalRegisterClient', Mock(return_value=client))
    diag.main(['--limit', '1'])
    assert not (processed / 'diagnostico_revisao.csv').exists()
    first = diag.main(['--write-csv'])
    assert len(first) == 1
    client.get.reset_mock()
    cached = diag.main(['--cached', '--write-csv'])
    client.get.assert_not_called()
    assert cached[0]['documentos_fr_json'] == first[0]['documentos_fr_json']
    assert all(p.read_bytes() == data for p, data in before.items())
