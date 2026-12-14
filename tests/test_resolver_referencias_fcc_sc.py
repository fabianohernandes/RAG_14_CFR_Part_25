from copy import deepcopy
import csv
import json
from unittest.mock import MagicMock

from src.ingestion.resolver_referencias_fcc_sc import apply_resolutions
from src.ingestion import correcoes_referencias as importer


def rows():
    return {'correcoes':[
        {'source_id':'87BEE4061F1C8D4086257CAF006B0C2C','referencia_bruta':'Sec. 25.131','acao':'investigate','motivo':'old','fonte':'xlsx','alvo_corrigido':[]},
        {'source_id':'87BEE4061F1C8D4086257CAF006B0C2C','referencia_bruta':'Sec. 25.137','acao':'investigate','motivo':'old','fonte':'xlsx','alvo_corrigido':[]},
        {'source_id':'F4CEC8C3BE014D9B86256BD800640CF1','referencia_bruta':'25.122','acao':'investigate','motivo':'old','fonte':'xlsx','alvo_corrigido':[]}]}


def test_limit_then_complete_is_idempotent_with_history_and_no_input_mutation():
    original=rows();before=deepcopy(original)
    sample,changed=apply_resolutions(original,limit=1)
    assert len(changed)==1 and sample['correcoes'][0]['acao']=='ignore_reference'
    completed,changed=apply_resolutions(sample)
    assert len(changed)==2
    assert completed['correcoes'][2]['alvo_corrigido']==[{'doc_type':'FAR','section':'25.121'}]
    assert all(r['manual_override'] and len(r['historico'])==1 for r in completed['correcoes'])
    assert apply_resolutions(completed)[1]==[] and original==before


def test_xlsx_reimport_keeps_later_approved_override(tmp_path,monkeypatch):
    paths={k:tmp_path/k for k in ['corpus_dir','processed_dir','reviews_dir','car_dir']}
    for p in paths.values():p.mkdir()
    cfg={'paths':paths};data,_=apply_resolutions(rows())
    row=data['correcoes'][2];row.update(origem='SC 25-ANM-94 [F4CEC8C3BE014D9B86256BD800640CF1]',item=7)
    path=importer.corrections_path(cfg);path.parent.mkdir();path.write_text(json.dumps({'correcoes':[row]}))
    (paths['reviews_dir']/'revisao_manual_relacoes_decisoes.xlsx').write_bytes(b'fixture')
    workbook=MagicMock();workbook['Casos'].iter_rows.return_value=iter([
        ('Origem','Referência','Decisão'),('SC 25-ANM-94',25.122,'decisão antiga: investigar')])
    monkeypatch.setattr(importer,'load_workbook',lambda *a,**k:workbook)
    assert importer.compile_corrections(cfg)['correcoes']==[row]
