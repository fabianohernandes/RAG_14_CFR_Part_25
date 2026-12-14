import csv
import json
from unittest.mock import Mock

import pytest

from src.chunking.chunker import TokenCounter, chunk_record
from src.ingestion import recuperar_texto_elos as recovery


@pytest.fixture
def cfg(tmp_path):
    paths = {k: tmp_path/k for k in ('corpus_dir','processed_dir')}
    for path in paths.values(): path.mkdir()
    (paths['corpus_dir']/'elos_raw').mkdir()
    return {'paths': paths, 'ocr': {'poppler_path': 'poppler', 'tesseract_cmd': 'tesseract'},
            'elasticsearch': {'index': 'test'}}


def row(number='AT3908SE-T-F-8', guid='G'):
    return {'finding_number':number,'guid':guid,'doc_id':'download-id','conteudo_elos':'','subject':'Finding'}


def test_existing_ocr_function_and_native_extraction_are_reused(cfg, monkeypatch):
    monkeypatch.setattr(recovery.fix_policies_meta, 'extract_pdf', Mock(return_value=''))
    ocr = Mock(return_value='Recovered text '*30)
    monkeypatch.setattr(recovery.fix_policies_meta, 'ocr_pdf', ocr)
    assert recovery.extract('path', cfg) == (ocr.return_value, 'ocr')
    ocr.assert_called_once_with('path')
    assert recovery.fix_policies_meta.POPPLER_PATH == 'poppler'
    assert recovery.fix_policies_meta.TESS_CMD == 'tesseract'
    recovery.fix_policies_meta.extract_pdf.return_value = 'Native text '*30
    assert recovery.extract('path', cfg)[1] == 'pdf_text'
    assert ocr.call_count == 1


def test_ocr_cache_is_bound_to_pdf_hash_and_dry_run_does_not_write(cfg, monkeypatch):
    record = row(); path = cfg['paths']['corpus_dir']/'elos_raw'/f'{record["finding_number"]}.pdf'
    path.write_bytes(b'%PDF original')
    extract = Mock(return_value=('Recovered text '*30, 'ocr'))
    monkeypatch.setattr(recovery, 'extract', extract)
    assert recovery.recover(record, {}, cfg)[2] is False
    assert not list(cfg['paths']['processed_dir'].iterdir())
    recovery.recover(record, {}, cfg, apply=True)
    assert recovery.recover(record, {}, cfg, apply=True)[2] is True
    assert extract.call_count == 2
    path.write_bytes(b'%PDF changed')
    assert recovery.recover(record, {}, cfg)[2] is False
    assert extract.call_count == 3


def test_download_uses_official_id_validates_pdf_and_retains_local_filename(cfg, monkeypatch):
    record = row(); client = Mock()
    def download(doc, directory):
        from pathlib import Path
        path = Path(directory)/'download-id.pdf'; path.write_bytes(b'%PDF valid')
        return path
    client.download.side_effect = download
    monkeypatch.setattr(recovery, 'extract', lambda *a: (record['finding_number']+' text '*80, 'pdf_text'))
    assert recovery.recover(record, {}, cfg, client, apply=True)[3] is True
    assert client.download.call_args.args[0] == {'mainDocumentDownloadURL':'/download/download-id'}
    assert (cfg['paths']['corpus_dir']/'elos_raw'/f'{record["finding_number"]}.pdf').read_bytes()==b'%PDF valid'


@pytest.mark.parametrize('content,text,reason', [
    (b'HTML', 'text '*100, '%PDF'),
    (b'%PDF', ' !\n'*500, '200 caracteres'),
    (b'%PDF', 'Other finding TC9999IB-T-P-9 Embraer ERJ-170 '*20, 'finding'),
    (b'%PDF', 'TC0056IB-T-P-4 Boeing 737 '*20, 'modelo')])
def test_invalid_pdf_short_ocr_and_identity_conflicts_never_write(cfg, monkeypatch, content, text, reason):
    record = row('TC0056IB-T-P-4')
    (cfg['paths']['corpus_dir']/'elos_raw'/f'{record["finding_number"]}.pdf').write_bytes(content)
    monkeypatch.setattr(recovery, 'extract', lambda *a:(text, 'ocr'))
    with pytest.raises(recovery.ManualReview, match=reason):
        recovery.recover(record, {}, cfg, apply=True)
    assert not list(cfg['paths']['processed_dir'].iterdir())


def test_special_pdf_identity_accepts_confirmed_title_and_finding():
    recovery.identity_check(row('TC0056IB-T-P-4'), 'Embraer Model ERJ-170. ELOS TC0056IB-T-P-4')
    record=row('TD-01-2016-0036-F-14 / TD-01-2019-0019-F-14')
    with pytest.raises(recovery.ManualReview):
        recovery.identity_check(record, 'TD-01-2016-0036-F-14 TD-01-2019-0016-F-14')


def test_run_backups_preserves_other_records_and_review_and_only_indexes_targets(cfg, monkeypatch):
    records=[row(), row('TC0056IB-T-P-4','BAD'), row('unrelated','OTHER')]
    corpus=cfg['paths']['corpus_dir']; processed=cfg['paths']['processed_dir']
    path=corpus/'elos_index.jsonl'
    before=''.join(json.dumps(r)+'\n' for r in records).encode(); path.write_bytes(before)
    (processed/'revisao_manual.json').write_text(json.dumps([{'tipo':'SC','guid':'untouched'}]))
    with (processed/'elos_sem_texto.csv').open('w',newline='',encoding='utf-8') as stream:
        writer=csv.DictWriter(stream,fieldnames=['guid','drs_url']); writer.writeheader()
        writer.writerows([{'guid':'G','drs_url':'url-g'},{'guid':'BAD','drs_url':'url-bad'}])
    def recover(record,*a,**k):
        if record['guid']=='BAD': raise recovery.ManualReview('finding divergente')
        return 'Recovered text '*30,'ocr',False,False
    monkeypatch.setattr(recovery,'recover',recover)
    def documents(cfg,**kwargs):
        rows=recovery.read_jsonl(path)
        return [{'_id':r['guid'],'_source':{'doc_type':'ELOS','content_hash':r['conteudo_elos']}} for r in rows],[],None
    monkeypatch.setattr(recovery,'build_documents',documents)
    upload=Mock(return_value={'indexed':1,'skipped':0,'errors':[]})
    monkeypatch.setattr(recovery,'upsert',upload)
    drs,es=Mock(),Mock()
    dry=recovery.run(cfg, drs=drs, es=es, limit=1)
    assert dry['selected']==1 and path.read_bytes()==before
    upload.assert_not_called()
    result=recovery.run(cfg,apply=True,drs=drs,es=es)
    assert result['recovered']==1 and result['manual_review']==1 and not result['errors']
    assert (processed/result['backup']/path.name).read_bytes()==before
    after=recovery.read_jsonl(path)
    assert after[1:]==records[1:] and len(after)==3 and after[0]['source_format']=='ocr'
    assert upload.call_args.args[2]==[{'_id':'G','_source':{'doc_type':'ELOS','content_hash':'Recovered text '*30}}]
    review=json.loads((processed/'revisao_manual.json').read_text(encoding='utf-8'))
    assert review[0]=={'tipo':'SC','guid':'untouched'} and review[1]['guid']=='BAD'
    upload.reset_mock()
    second=recovery.run(cfg,apply=True,limit=1,drs=drs,es=es)
    assert second['recovered']==0 and not (processed/second['backup']).exists()


def test_upsert_changes_hash_skips_unchanged_and_continues_errors(cfg):
    client=Mock();client.options.return_value=client
    desired=lambda guid:{'_id':guid,'_source':{'doc_type':'ELOS','content_hash':'new','doc_number':guid}}
    def lookup(*args):
        guid=args[2][0]['_id']
        return {guid:{'_id':guid,'found':True,'_source':{'doc_type':'ELOS','content_hash':'new' if guid=='same' else 'old'}}}
    client.mget.side_effect=lambda **kw:{'docs':list(lookup(None,None,[{'_id':kw['ids'][0]}]).values())}
    client.index.side_effect=[RuntimeError('network'),{'result':'updated'}]
    result=recovery.upsert(client,cfg,[desired('same'),desired('bad'),desired('good')])
    assert result['indexed']==1 and result['skipped']==1 and len(result['errors'])==1
    assert result['errors'][0]['guid']=='bad'
    assert [c.kwargs['id'] for c in client.index.call_args_list]==['bad','good']


def test_elos_source_format_overrides_legacy_html_filename_for_ocr():
    record={'conteudo_elos':'Recovered text '*40,'source_format':'ocr','doc_name':'NoAttachment.html'}
    assert chunk_record('ELOS',record,TokenCounter(offline=False)).source_format=='ocr'
