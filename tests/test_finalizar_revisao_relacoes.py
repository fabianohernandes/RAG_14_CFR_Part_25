from copy import deepcopy
import json

import pytest

from src.ingestion import finalizar_revisao_relacoes as finalizer
from src.ingestion.correcoes_referencias import corrections_path
from src.vectordb.relations import build_relations
from tests.test_manual_reference_decisions import cfg, decision, save_decisions
from tests.test_relations_fixes import item


def inputs():
    rows = [decision(identifier, '25.329', [], action='investigate')
            for identifier in sorted(finalizer.SC_IDS)]
    rows += [decision(f'CAR_4B:{section}:1', old, [], action='canonical_map')
             for section, (old, _) in finalizer.MAP_CHANGES.items()]
    rows += [decision('CAR_4B:4b.156:1', '25.187', [], action='canonical_map')]
    mapping = {s: old for s, (old, _) in finalizer.MAP_CHANGES.items()}
    mapping.update({'4b.156': '25.187', '4b.999': '25.999'})
    return {'correcoes': rows}, mapping


def car(section):
    row = item(f'CAR_4B:{section}:1', 'CAR_4B', section)
    row['_source'].update(source_record_id=section, section=section, doc_subtype='regulation')
    return row


def test_sample_then_finish_preserves_history_and_is_idempotent():
    data, mapping = inputs()
    before = deepcopy((data, mapping))
    sample, sample_map, changes, events = finalizer.finalize(data, mapping, limit=1)
    assert len(changes) == 1 and not events and sample_map == mapping
    completed, corrected_map, changes, events = finalizer.finalize(sample, sample_map)
    assert len(changes) == 4 and len(events) == 2
    assert (data, mapping) == before
    assert corrected_map['4b.171'] == '25.233'
    assert corrected_map['4b.742'] == '25.1585'
    assert corrected_map['4b.156'] == '25.187' and corrected_map['4b.999'] == '25.999'
    assert all(r['manual_override'] and len(r['historico']) == 1 for r in completed['correcoes'])
    closed = completed['correcoes'][-1]
    assert closed['acao'] == 'closed_without_edge' and closed['status'] == 'fechado sem aresta'
    for event in events:
        assert event['nota'] == finalizer.NOTE
        assert (event['valor_anterior'], event['valor_corrigido']) == finalizer.MAP_CHANGES[event['secao']]
    assert finalizer.finalize(completed, corrected_map) == (completed, corrected_map, [], [])


def test_unexpected_map_value_is_rejected_without_modifying_inputs():
    data, mapping = inputs()
    mapping['4b.171'] = '25.000'
    before = deepcopy((data, mapping))
    with pytest.raises(ValueError, match='mapa diverge'):
        finalizer.finalize(data, mapping)
    assert (data, mapping) == before


def test_apply_backs_up_original_map_and_decisions_and_preserves_json_format(cfg):
    data, mapping = inputs()
    save_decisions(cfg, data)
    path = corrections_path(cfg)
    map_path = cfg['paths']['car_dir'] / 'mapa_canonico_4b_para_25.json'
    map_path.write_text(json.dumps(mapping), encoding='utf-8')
    originals = {p.name: p.read_bytes() for p in (path, map_path)}
    assert len(finalizer.run(cfg)['changed']) == 5
    assert {p.name: p.read_bytes() for p in (path, map_path)} == originals
    assert not list(cfg['paths']['processed_dir'].iterdir())
    report = finalizer.run(cfg, apply=True)
    backup = cfg['paths']['processed_dir'] / report['backup']
    assert {p.name: p.read_bytes() for p in backup.iterdir()} == originals
    history_path = map_path.with_name('mapa_canonico_4b_para_25_historico.json')
    history = json.loads(history_path.read_text(encoding='utf-8'))
    assert len(history) == 2 and all(e['nota'] == finalizer.NOTE for e in history)
    assert all(isinstance(v, str) for v in json.loads(map_path.read_text(encoding='utf-8')).values())
    snapshot = {p.name: p.read_bytes() for p in (path, map_path, history_path)}
    assert not finalizer.run(cfg, apply=True)['changed']
    assert {p.name: p.read_bytes() for p in (path, map_path, history_path)} == snapshot
    assert len(list(cfg['paths']['processed_dir'].glob('backup_*'))) == 1


def test_corrected_sc_references_are_manual_without_changing_raw_records(cfg):
    data, mapping, _, _ = finalizer.finalize(*inputs())
    save_decisions(cfg, data)
    records = [item(guid, 'SC', 'SC', raw={'cfr_section': '25.329'}) for guid in finalizer.SC_IDS]
    records.append(item('F', 'FAR', '25.1329'))
    before = deepcopy(records)
    edges, unresolved = build_relations(records, cfg)
    assert len(edges) == 2 and not unresolved
    assert all(e['target_id'] == 'F' and e['evidence'] == 'manual' for e in edges)
    assert records == before


def test_corrected_map_produces_manual_initial_ancestry(cfg):
    data, mapping, _, _ = finalizer.finalize(*inputs())
    save_decisions(cfg, data)
    (cfg['paths']['car_dir'] / 'mapa_canonico_4b_para_25.json').write_text(json.dumps(mapping))
    records = [car(s) for s in finalizer.MAP_CHANGES]
    records += [item('F171', 'FAR', '25.233'), item('F742', 'FAR', '25.1585')]
    edges, unresolved = build_relations(records, cfg)
    assert not unresolved
    assert {(e['source_id'], e['target_id']) for e in edges} == {
        ('F171', 'CAR_4B:4b.171:1'), ('F742', 'CAR_4B:4b.742:1')}
    assert all(e['evidence'] == 'manual' and e['source_file'] == 'data/car/mapa_canonico_4b_para_25.json' for e in edges)


def test_closed_ancestry_cannot_reappear_from_map_or_legacy_graph(cfg):
    data, _, _, _ = finalizer.finalize(*inputs())
    save_decisions(cfg, data)
    (cfg['paths']['car_dir'] / 'mapa_canonico_4b_para_25.json').write_text(json.dumps({'4b.156': '25.187'}))
    legacy = {'relacao': 'herda_de', 'origem_id': 'F', 'destino_id': '4b.156'}
    (cfg['paths']['corpus_dir'] / 'relacoes_far_nprm.jsonl').write_text(json.dumps(legacy)+'\n')
    edges, unresolved = build_relations([car('4b.156'), item('F', 'FAR', '25.187')], cfg)
    assert not edges and not unresolved
