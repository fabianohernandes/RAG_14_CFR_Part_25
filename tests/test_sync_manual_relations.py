from unittest.mock import Mock

from src.vectordb import sync_manual_relations as module


def setup(tmp_path, monkeypatch):
    paths={k:tmp_path/k for k in ['corpus_dir','car_dir','processed_dir']}
    for p in paths.values():p.mkdir()
    cfg={'paths':paths,'elasticsearch':{'index':'docs','relations_index':'relations'}}
    edge={'relation_id':'R','relation_type':'references_section','source_id':'E','source_type':'EXEMPTION',
          'target_id':'CAR','target_type':'CAR_4B','evidence':'manual','source_file':'xlsx','note':'4b.362(c) Amdt 4b-5'}
    monkeypatch.setattr(module,'build_documents',lambda cfg:([],[],None))
    monkeypatch.setattr(module,'build_relations',lambda records,cfg:([edge],[]))
    monkeypatch.setattr(module,'load_corrections',lambda cfg:[{'source_id':'E','item':2}])
    monkeypatch.setattr(module,'review_rows',lambda *a:[])
    client=Mock();client.mget.return_value={'docs':[{'_id':'E','found':True},{'_id':'CAR','found':True}]}
    client.bulk.return_value={'items':[{'create':{'status':201}}]};client.count.return_value={'count':1}
    return cfg,client,edge


def test_dry_run_no_writes_and_apply_maps_note_before_upload(tmp_path,monkeypatch):
    cfg,client,edge=setup(tmp_path,monkeypatch)
    report=module.run(cfg,client=client,existing=[])
    assert report['planned']=={'create':1};client.bulk.assert_not_called();client.indices.put_mapping.assert_not_called()
    report=module.run(cfg,apply=True,client=client,existing=[])
    client.indices.put_mapping.assert_called_once_with(index='relations',properties={'note':{'type':'keyword'}})
    assert client.bulk.call_args.kwargs['operations'][1]['note']=='4b.362(c) Amdt 4b-5'
    assert report['errors']==[] and report['cluster_relations']==1
    assert (cfg['paths']['processed_dir']/'revisao_manual_relacoes.csv').exists()


def test_existing_manual_edge_is_idempotent(tmp_path,monkeypatch):
    cfg,client,edge=setup(tmp_path,monkeypatch)
    report=module.run(cfg,apply=True,client=client,existing=[{'_id':'R','_source':edge}])
    assert report['planned']=={} and report['applied']=={}
    client.bulk.assert_not_called()
