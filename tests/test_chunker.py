import re

import pytest

from src.chunking.chunker import TokenCounter,chunk_record,clean_text


COUNTER=TokenCounter(offline=False)


def test_far_structural_letters_limits_continuation_no_overlap():
    words=[f'word{i}' for i in range(720)]
    text='(a) '+' '.join(words)+'\n(b) Different paragraph.'
    result=chunk_record('FAR',{'section':'25.571','rule_text':text},COUNTER)
    assert [p['position'] for p in result.passages]==['§25.571(a)','§25.571(a)_2','§25.571(a)_3','§25.571(b)']
    assert result.passages[1]['text'].startswith('(§25.571(a), continuation)')
    recovered=' '.join(re.sub(r'^\([^\n]+, continuation\) ','',p['text']) for p in result.passages)
    assert recovered.split()==text.split()
    assert all(len(p['text'].split())<=300 and COUNTER(p['text'])<=450 for p in result.passages)


def test_repeated_positions_get_unique_suffix():
    result=chunk_record('CAR_4B',{'section':'4b.270','rule_text':'(a) First\n(a) Second'},COUNTER)
    assert [p['position'] for p in result.passages]==['§4b.270(a)','§4b.270(a)_2']


def test_token_limit_is_independent_of_word_limit_with_offline_tokenizer():
    tokenizer=type('FakeBert',(),{'encode':lambda self,text,**kw:list(range(len(text)*2))})()
    count=TokenCounter(tokenizer)
    result=chunk_record('FAR',{'section':'25.1','rule_text':'(a) '+'verylongword '*50},count)
    assert len(result.passages)>1 and all(count(p['text'])<=450 for p in result.passages)


def test_fr_cleanup_and_sc_header_body_correction_separate():
    full='[Federal Register Volume 85]\n[Rules and Regulations]\n[FR Doc No: 2020-12345]\nDEPARTMENT OF TRANSPORTATION\nSummary and preamble.\nThe Special Conditions\n1. The condition applies.\nBILLING CODE 4910-13-P'
    result=chunk_record('SC',{'full_text':full,'full_text_corrections':[{'fr_document_number':'C1-2020-12345','text':'Correction text.'}]},COUNTER)
    assert {'header','body','correction'}=={p['kind'] for p in result.passages}
    assert result.passages[-1]['position']=='correction:C1-2020-12345'
    assert 'Correction text.' not in result.full_text
    assert 'Federal Register Volume' not in result.full_text and 'BILLING CODE' not in result.full_text


def test_nprm_proposed_sections_and_preamble():
    result=chunk_record('NPRM',{'summary':'Summary.','supplementary_info':'Background.',
        'regulatory_text':'The Proposed Amendments\nSec. 25.571 Fatigue\n(a) Rule.\nSec. 23.1 Scope\nSecond rule.'},COUNTER)
    assert {'body/25.571','body/23.1'}<={p['position'] for p in result.passages}
    assert any(p['kind']=='header' for p in result.passages)


@pytest.mark.parametrize('kind,key',[('AC','conteudo_ac'),('ELOS','conteudo_elos'),('EXEMPTION','conteudo_exemption'),('AIR_POLICY','conteudo_policy')])
def test_numbered_structure_and_fallback(kind,key):
    structured=chunk_record(kind,{key:'1 PURPOSE\nSome words.\n2. Scope\nOther words.'},COUNTER)
    assert not structured.structure_fallback
    fallback=chunk_record(kind,{key:'A paragraph without numbered headings.\n\nAnother paragraph.'},COUNTER)
    assert fallback.structure_fallback
    assert all(COUNTER(p['text'])<=450 for p in fallback.passages)


def test_empty_far_remains_metadata_only_and_no_network_tokenizer():
    result=chunk_record('FAR',{'section':'25.59','rule_text':None},COUNTER)
    assert result.passages==[] and result.full_text==''
    assert COUNTER('one two three')==5


def test_paragraph_boundaries_precede_hard_cut():
    text=' '.join(['first']*200)+'\n\n'+' '.join(['second']*200)
    result=chunk_record('FAR',{'section':'25.1','rule_text':text},COUNTER)
    assert len(result.passages)==2
    assert 'second' not in result.passages[0]['text'] and 'first' not in result.passages[1]['text']


def test_numbers_in_addresses_and_engine_models_are_not_section_headings():
    result=chunk_record('ELOS',{'conteudo_elos':'Background\n1000 engines or General Electric engines.\n400 Commonwealth Drive.\n14 CFR requirements apply.'},COUNTER)
    assert result.structure_fallback


def test_literal_newlines_and_roman_subparagraphs_preserve_letter_hierarchy():
    result=chunk_record('CAR_4B',{'section':'4b.270','rule_text':'(a) First.\\n(i) Inner.\\n(ii) Inner two.\\n(b) Second.\\n(i) Other.\\n(ii) Other two.'},COUNTER)
    assert [p['position'] for p in result.passages]==['§4b.270(a)','§4b.270(b)']
    assert '(ii) Inner two.' in result.passages[0]['text']
    result=chunk_record('FAR',{'section':'25.1','rule_text':'(h) Outer h.\n(i) Outer i.'},COUNTER)
    assert result.passages[1]['position']=='§25.1(i)'


def test_sc_supplementary_fallback_is_not_duplicated_in_header_and_body():
    result=chunk_record('SC',{'rule_text':'Same body.','supplementary':'Same body.','summary':'Summary.'},COUNTER)
    assert sum(p['text'].count('Same body.') for p in result.passages)==1


def test_sc_singular_heading_splits_preamble_and_body():
    result=chunk_record('SC',{'full_text':'Preamble.\nThe Special Condition\n1. Requirement.'},COUNTER)
    assert result.passages[0]['kind']=='header'
    assert result.passages[-1]['kind']=='body' and not result.structure_fallback


def test_ac_merges_neighbors_but_keeps_chapters_and_section_ranges():
    text = 'Chapter 2. Systems\n2-1. First\nSome words.\n2-2. Second\nMore words.\nChapter 3. Engines\n3-1. Third\nOther words.'
    row = {'conteudo_ac': text}
    before = chunk_record('AC', row, COUNTER, {'merge_ac_neighbors': False})
    after = chunk_record('AC', row, COUNTER)
    assert len(after.passages) < len(before.passages)
    assert after.passages[0]['position'] == '2..2-2'
    assert after.passages[1]['position'] == '3..3-1'
    assert 'Third' not in after.passages[0]['text']
    assert 'First' not in after.passages[1]['text']
    assert ' '.join(p['text'] for p in before.passages).split() == ' '.join(p['text'] for p in after.passages).split()


def test_ac_without_chapters_does_not_cross_top_sections_and_counts_tokens():
    text = '1 PURPOSE\n1.1. Scope\nSome words.\n1.2. Details\nMore words.\n2 AUDIENCE\nOther words.'
    result = chunk_record('AC', {'conteudo_ac': text}, COUNTER)
    assert [p['position'] for p in result.passages] == ['1..1.2', '2']
    tokenizer = type('FakeBert', (), {'encode': lambda self, value, **kw: list(range(len(value) * 2))})()
    result = chunk_record('AC', {'conteudo_ac': 'Chapter 2. Systems\n2-1. First\n' + 'longword ' * 200}, TokenCounter(tokenizer))
    assert all(len(p['text'].split()) <= 300 and TokenCounter(tokenizer)(p['text']) <= 450 for p in result.passages)


def test_ac_comparison_is_local_and_preserves_input(tmp_path):
    import json
    from src.chunking.compare_ac import compare
    path = tmp_path / 'ac_index.jsonl'
    content = json.dumps({'conteudo_ac': 'Chapter 2. Systems\n2-1. First\nWords.\n2-2. Second\nOther words.'}) + '\n'
    path.write_text(content, encoding='utf-8')
    result = compare({'paths': {'corpus_dir': tmp_path}}, limit=1)
    assert result['after']['passages'] < result['before']['passages']
    assert path.read_text(encoding='utf-8') == content
