from copy import deepcopy

from src.vectordb.relations import ac_supersedes
from tests.test_relations_fixes import item


def ac(identifier, number, **raw):
    return item(identifier, 'AC', number, raw=raw)


def test_cancels_cancelled_by_direction_normalization_and_dedup():
    records=[ac('A','AC 20-136',cancelled_by='20-136A'),
             ac('B','AC 20-136A',cancels=['ac 20-136'],cancelledBy='AC 20-136B CHG1'),
             ac('C','AC 20-136B CHG 1',cancels=['AC 20-136A'])]
    before=deepcopy(records)
    edges,missing=ac_supersedes(records)
    assert {(s['_id'],t['_id']) for s,t in edges}=={('B','A'),('C','B')}
    assert not missing and records==before


def test_missing_self_and_non_ac_are_reported_without_edges():
    records=[ac('A','AC 25.901-1',cancels=['PS-ANM-01-02','AC 25.901-1','AC 99-999'])]
    edges,missing=ac_supersedes(records)
    assert not edges
    assert {r[2] for r in missing}=={'self_cancellation','non_ac_cancellation_reference','cancelled_ac_not_in_corpus'}


def test_duplicate_numbers_are_ambiguous():
    records=[ac('A','AC 1-1'),ac('B','AC 1-1'),ac('C','AC 1-1A',cancels=['AC 1-1'])]
    edges,missing=ac_supersedes(records)
    assert not edges and missing[0][2]=='cancelled_ac_number_ambiguous'


def test_cycles_are_not_materialized():
    edges,missing=ac_supersedes([ac('A','AC 1-1',cancels=['AC 1-1A']),ac('B','AC 1-1A',cancels=['AC 1-1'])])
    assert not edges and len(missing)==2 and all(m[2]=='cancellation_cycle' for m in missing)


def test_reversed_dates_are_reported_without_guessing_a_new_direction():
    edges,missing=ac_supersedes([ac('A','AC 1-1',issue_date='2020-01-01'),
                                ac('B','AC 1-1A',cancels=['AC 1-1'],issue_date='2010-01-01')])
    assert not edges and missing[0][2]=='cancellation_date_conflict'
