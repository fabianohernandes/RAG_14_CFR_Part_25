import json
from unittest.mock import Mock

from src.ingestion import excluir_exemptions_manuais as module
from src.ingestion.correcoes_referencias import corrections_path


def setup(tmp_path):
    corpus, processed = tmp_path/'corpus', tmp_path/'processed';corpus.mkdir()
    cfg={'paths':{'corpus_dir':corpus,'processed_dir':processed},'corpus_exclusions':{'EXEMPTION':['X38','X67']},
         'elasticsearch':{'index':'docs','relations_index':'relations'}}
    rows=[{'guid':'X38.0001','exemption_number':'38','conteudo_exemption':'text'},
          {'guid':'X67.0001','exemption_number':'67','conteudo_exemption':'text'},
          {'guid':'KEEP.0001','exemption_number':'100','conteudo_exemption':'unchanged'}]
    (corpus/'exemptions_index.jsonl').write_text(''.join(json.dumps(r)+'\n' for r in rows))
    (corpus/'exemptions_metadata.json').write_text(json.dumps([{k:v for k,v in r.items() if k!='conteudo_exemption'} for r in rows]))
    path=corrections_path(cfg);path.parent.mkdir()
    path.write_text(json.dumps([{'source_id':r['guid'],'acao':'exclude_document','motivo':'antigo CAR','fonte':'xlsx'} for r in rows[:2]]))
    return cfg


def test_archive_backup_sample_then_rest_is_idempotent_and_preserves_retained_records(tmp_path):
    cfg=setup(tmp_path);corpus=cfg['paths']['corpus_dir']
    before=(corpus/'exemptions_index.jsonl').read_bytes()
    client=Mock(); client.options.return_value=client
    present={'X38.0001','X67.0001'}
    client.mget.side_effect=lambda **kw:{'docs':[{'_id':i,'found':i in present} for i in kw['ids']]}
    def delete(**kw):
        present.discard(kw['id']);return {'result':'deleted'}
    client.delete.side_effect=delete
    client.delete_by_query.return_value={'deleted':0,'failures':[]}
    first=module.run(cfg,apply=True,limit=1,client=client)
    assert first['docs_deleted']==1 and first['after']['index']==2
    assert (cfg['paths']['processed_dir']/first['backup']/'exemptions_index.jsonl').read_bytes()==before
    second=module.run(cfg,apply=True,client=client)
    assert second['docs_deleted']==1 and second['after']['index']==1
    archive=[json.loads(x) for x in (corpus/'excluidos/exemptions_excluidas.jsonl').read_text().splitlines()]
    assert len(archive)==2 and all(r['motivo']=='antigo CAR' and r['metadata'] for r in archive)
    assert (corpus/'exemptions_index.jsonl').read_bytes()==before.splitlines(keepends=True)[2]
    third=module.run(cfg,apply=True,client=client)
    assert third['selected']==[] and third['archive_added']==0 and client.delete.call_count==2


def test_dry_run_never_opens_es_or_changes_files(tmp_path,monkeypatch):
    cfg=setup(tmp_path);before={p:p.read_bytes() for p in tmp_path.rglob('*') if p.is_file()}
    factory=Mock(side_effect=AssertionError('no network'));monkeypatch.setattr(module,'get_client',factory)
    report=module.run(cfg,limit=1)
    assert len(report['selected'])==1
    assert all(p.read_bytes()==v for p,v in before.items())
    factory.assert_not_called()
