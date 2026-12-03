import csv
import json
from unittest.mock import Mock

import pytest

from src.ingestion import completar_texto_drs as complete
from src.ingestion import resolver_revisao_sc as resolve


def publication(number, sc, *, date='2013-10-31', docket='FAA-2013-0920', correction=False):
    return {'document_number': number, 'title': 'Special Conditions: Model 45; Network Protection',
            'docket_ids': [docket, sc], 'publication_date': date, 'type': 'Rule',
            'action': 'Final special conditions; correction.' if correction else 'Final special conditions.',
            'citation': '78 FR 65153', 'raw_text_url': f'https://www.federalregister.gov/documents/full_text/text/{number}.txt'}


def body(doc, extra=''):
    return (f"FR Doc No: {doc['document_number']}\n" + '\n'.join(doc['docket_ids']) + '\n' + extra
            + '\n' + ('CORRECTION_ONLY. ' if 'correction' in str(doc.get('action')) else 'ORIGINAL_ONLY. ') * 60).strip()


def mock_client(documents, texts):
    client = Mock()

    def get(url):
        response = Mock()
        if url.endswith('.json'):
            number = url.rsplit('/', 1)[-1][:-5]
            response.json.return_value = documents[number]
        else:
            number = url.rsplit('/', 1)[-1][:-4]
            response.content = texts[number].encode()
            response.headers = {'Content-Type': 'text/plain; charset=utf-8'}
        return response

    client.get.side_effect = get
    return client


def pair(sc='25-501-SC', old_sc='25-13-12-SC', main='2013-25846', correction='2016-25063'):
    original = publication(main, old_sc)
    errata = publication(correction, sc, date='2016-10-17', correction=True)
    texts = {main: body(original), correction: body(errata, f'78 FR 65153; former number {old_sc}')}
    row = {'doc_guid': 'GUID-A', 'sc_number': sc, 'title': original['title'],
           'docket': 'FAA-2013-0920', 'rule_text': f'https://www.federalregister.gov/d/{main}\nCorrection: https://www.federalregister.gov/d/{correction}',
           'has_text': True, 'document_url': 'https://drs.faa.gov/browse/GUID-A'}
    return row, {main: original, correction: errata}, texts


@pytest.mark.parametrize('sc,old_sc', [('25-501-SC', '25-13-12-SC'), ('25-502-SC', '25-13-11-SC'), ('25-532-SC', '25-13-16-SC')])
def test_antigo_precisa_estar_citado_e_correcao_fica_separada(sc, old_sc):
    row, docs, texts = pair(sc, old_sc)
    client = mock_client(docs, texts)
    result = resolve.resolve_record(client, row)
    assert result['full_text'] == texts['2013-25846']
    assert 'CORRECTION_ONLY' not in result['full_text']
    assert result['full_text_corrections'] == [{'fr_document_number': '2016-25063', 'publication_date': '2016-10-17', 'text': texts['2016-25063']}]
    assert result['rule_text'] == row['rule_text'] and result['sc_number'] == sc
    assert complete.valid_source_fields(result, 'SC')
    texts['2016-25063'] = texts['2016-25063'].replace(old_sc, '25-999-SC')
    with pytest.raises(ValueError, match='antigo citado'):
        resolve.resolve_record(mock_client(docs, texts), row)


def test_sc_atual_sem_renumeracao_e_relacao_explicita_c1():
    row, docs, texts = pair('25-761-SC', '25-761-SC', '2020-03475', 'C1-2020-03475')
    docs['2020-03475']['publication_date'] = '2020-03-05'
    docs['C1-2020-03475'].update(publication_date='2020-03-13', action=None,
                               correction_of=complete.FR_API + '/2020-03475')
    texts['C1-2020-03475'] = body(docs['C1-2020-03475'])
    result = resolve.resolve_record(mock_client(docs, texts), row)
    assert result['fr_document_number'] == '2020-03475'
    assert result['full_text_corrections'][0]['fr_document_number'] == 'C1-2020-03475'
    assert complete.fr_number_from_url('https://www.federalregister.gov/d/C1-2020-03475') == 'C1-2020-03475'
    assert complete.valid_source_fields(result, 'SC')


def test_611_marca_substituicao_sem_sobrescrever_original():
    row, docs, texts = pair('25-611-SC', '25-611-SC')
    docs['2016-25063']['abstract'] = 'This correction replaces the entire special conditions section.'
    result = resolve.resolve_record(mock_client(docs, texts), row)
    assert result['correction_supersedes_rule'] is True
    assert result['full_text'] == texts['2013-25846']
    assert complete.valid_source_fields(result, 'SC')
    del docs['2016-25063']['abstract']
    with pytest.raises(ValueError, match='substituição'):
        resolve.resolve_record(mock_client(docs, texts), row)


@pytest.mark.parametrize('sc,local,official', [('25-602-SC','FAA-2015-227','FAA-2015-2271'),
                                             ('25-677-SC','FAA-2017-002','FAA-2017-0023'),
                                             ('25-702-SC','FAA-2015-6359','FAA-2016-0965')])
def test_docket_fr_usado_sem_alterar_local(sc, local, official):
    row, _, _ = pair(sc, sc)
    row.update(rule_text='https://www.federalregister.gov/d/2015-25277', docket=local)
    doc = publication('2015-25277', sc, docket=official)
    result = resolve.resolve_record(mock_client({'2015-25277': doc}, {'2015-25277': body(doc)}), row)
    assert result['docket'] == local and result['docket_fr'] == official
    assert result['docket_divergence'] is True
    assert complete.valid_source_fields(result, 'SC')


@pytest.mark.parametrize('sc,number,docket', [('25-607-SC','2016-01581','FAA-2014-1076'),
                                            ('25-770-SC','2020-13760','FAA-2019-0841')])
def test_override_consulta_so_fr_autorizado_e_valida_sc_docket(sc, number, docket):
    row, _, _ = pair(sc, sc)
    row['rule_text'] = ('https://www.federalregister.gov/d/2016-01583' if sc=='25-607-SC' else
                        'https://www.federalregister.gov/d/2020-13760\\nhttps://www.federalregister.gov/d/2020-22567')
    doc = publication(number, sc, docket=docket)
    client = mock_client({number: doc}, {number: body(doc)})
    result = resolve.resolve_record(client, row)
    assert result['fr_document_number'] == number and result['rule_text'] == row['rule_text']
    assert complete.valid_source_fields(result, 'SC')
    assert client.get.call_count == 2 and all(number in call.args[0] for call in client.get.call_args_list)
    doc['docket_ids'] = [docket, '25-999-SC']
    with pytest.raises(ValueError, match='número SC esperado'):
        resolve.resolve_record(mock_client({number: doc}, {number: body(doc)}), row)
    if sc == '25-607-SC':
        doc['docket_ids'] = ['FAA-2014-9999', sc]
        with pytest.raises(ValueError, match='FAA-2014-1076'):
            resolve.resolve_record(mock_client({number: doc}, {number: body(doc)}), row)


def test_correcao_sem_vinculo_ou_antiga_nao_e_capturada():
    row, docs, texts = pair()
    texts['2016-25063'] = texts['2016-25063'].replace('78 FR 65153', '99 FR 99999')
    with pytest.raises(ValueError, match='vínculo'):
        resolve.resolve_record(mock_client(docs, texts), row)
    docs['2016-25063']['publication_date'] = '2012-01-01'
    with pytest.raises(ValueError, match='anterior'):
        resolve.resolve_record(mock_client(docs, texts), row)


@pytest.fixture
def env(tmp_path, monkeypatch):
    corpus, processed = tmp_path/'corpus', tmp_path/'processed'
    corpus.mkdir(); processed.mkdir()
    row, docs, texts = pair()
    other = {**row, 'doc_guid': 'OUTSIDE', 'rule_text': 'texto existente'}
    (corpus/'sc_sections.jsonl').write_text(json.dumps(row)+'\n'+json.dumps(other)+'\n', encoding='utf-8')
    (corpus/'nprm.jsonl').write_bytes(b'{"doc_guid":"NPRM"}\n')
    queue = [{'tipo':'SC','numero':row['sc_number'],'guid':row['doc_guid'],'motivo':'Antigo','url_drs':row['document_url']}]
    (processed/'revisao_manual.json').write_text(json.dumps(queue), encoding='utf-8')
    fields=['tipo','guid','avaliacao','url_local','titulo_local','docket_local','padrao','evidencia']
    with (processed/'diagnostico_revisao.csv').open('w',encoding='utf-8-sig',newline='') as stream:
        writer=csv.DictWriter(stream,fieldnames=fields); writer.writeheader()
        writer.writerow({'tipo':'SC','guid':row['doc_guid'],'avaliacao':'dúvida real de composição',
                         'url_local':row['rule_text'],'titulo_local':row['title'],'docket_local':row['docket'],
                         'padrao':'Múltiplos links: SC e correção','evidencia':'Anterior'})
    cfg={'paths':{'corpus_dir':corpus,'processed_dir':processed}}
    client=mock_client(docs,texts)
    monkeypatch.setattr(resolve,'get_config',lambda:cfg)
    monkeypatch.setattr(resolve,'FederalRegisterClient',Mock(return_value=client))
    return cfg,client


def test_limit_dry_run_apply_backup_mesma_ordem_contagem_e_idempotencia(env):
    cfg,client=env
    root=cfg['paths']['corpus_dir'].parent
    before={p:p.read_bytes() for p in root.rglob('*') if p.is_file()}
    dry=resolve.main(['--limit','1'])
    assert dry['enriquecimentos_planejados']==1
    assert all(p.read_bytes()==data for p,data in before.items())
    report=resolve.main(['--limit','1','--apply'])
    assert report['enriquecidos']==1 and report['erros']==0
    corpus,processed=cfg['paths']['corpus_dir'],cfg['paths']['processed_dir']
    path=corpus/'sc_sections.jsonl'; rows=complete.read_jsonl(path.read_bytes())
    assert len(rows)==2 and rows[1]==complete.read_jsonl(before[path])[1]
    assert (corpus/'nprm.jsonl').read_bytes()==before[corpus/'nprm.jsonl']
    assert (processed/report['backup']/path.name).read_bytes()==before[path]
    assert json.loads((processed/'revisao_manual.json').read_text(encoding='utf-8'))==[]
    with (processed/'revisao_manual.csv').open(encoding='utf-8-sig',newline='') as stream:
        assert list(csv.DictReader(stream))==[]
    client.get.reset_mock()
    again=resolve.main(['--apply'])
    assert again['selecionados']==0 and again['enriquecidos']==0
    client.get.assert_not_called()


def test_falha_volta_com_motivo_novo_sem_duplicacao_ou_reverter_para_diagnostico(env):
    cfg,client=env
    corpus=cfg['paths']['corpus_dir']; before=(corpus/'sc_sections.jsonl').read_bytes()
    client.get.side_effect=RuntimeError('HTTP 503 no Federal Register')
    report=resolve.main(['--limit','1','--apply'])
    assert report['erros']==1 and report['enriquecidos']==0
    queue=json.loads((cfg['paths']['processed_dir']/'revisao_manual.json').read_text(encoding='utf-8'))
    assert len(queue)==1 and 'HTTP 503' in queue[0]['motivo']
    assert (corpus/'sc_sections.jsonl').read_bytes()==before


def test_validacao_da_reescrita_rejeita_correcao_inconsistente():
    row,docs,texts=pair()
    result=resolve.resolve_record(mock_client(docs,texts),row)
    result['full_text_corrections'][0]['fr_document_number']='2016-99999'
    before=(json.dumps(row)+'\n').encode()
    after=(json.dumps(result)+'\n').encode()
    with pytest.raises(ValueError,match='inválidos'):
        complete.verify_rewrite(before,after,{0:result})
