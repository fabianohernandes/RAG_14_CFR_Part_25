import json
from unittest.mock import Mock

from src.ingestion.levantar_secoes_pendentes import run


def test_global_scan_includes_reserved_and_distinguishes_exact_from_keywords(tmp_path):
    car=tmp_path/'car';car.mkdir()
    (car/'mapa_canonico_4b_para_25.json').write_text(json.dumps({'4b.156':'25.187','4b.171':'25.238','4b.742':'25.1586'}))
    cfg={'paths':{'car_dir':car,'processed_dir':tmp_path/'processed'}}
    client=Mock()
    client.list_page.return_value={'summary':{'totalItems':2,'hasMoreItems':False},'documents':[
        {'documentGuid':'A','drs:sectionNumber':['Sec. 25.329 [Reserved]'],'drs:status':'Historical'},
        {'documentGuid':'B','drs:sectionNumber':['Sec. 25.121'],'drs:status':'Current','drs:farRuleText':'see 25.122(d)'}]}
    report=run(cfg,limit=1,client=client)
    assert len(report['exact']['25.329'])==1 and len(report['keyword']['25.122'])==1
    assert client.list_page.call_args.kwargs['filters'] is None
    assert not cfg['paths']['processed_dir'].exists()
