from pathlib import Path
from zipfile import ZipFile

from src.vectordb.review_suggestions import read_suggestions


def workbook(path, *, v2=True):
    sheet_name = 'Confiantes' if v2 else 'Revisão'
    target, decision = ('G', 'J') if v2 else ('F', 'I')
    def row(n, number, section, approved=False):
        values = [('B', 'AUTO-CONF'), ('C', number), (target, section)]
        if approved:
            values.append((decision, '✓'))
        return f'<row r="{n}">' + ''.join(
            f'<c r="{col}{n}" t="inlineStr"><is><t>{value}</t></is></c>' for col, value in values) + '</row>'
    with ZipFile(path, 'w') as z:
        z.writestr('xl/workbook.xml', f'<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
            f'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><sheets>'
            f'<sheet name="{sheet_name}" sheetId="1" r:id="rId1"/></sheets></workbook>')
        z.writestr('xl/_rels/workbook.xml.rels', '<Relationships><Relationship Id="rId1" Target="/xl/worksheets/sheet1.xml"/></Relationships>')
        z.writestr('xl/worksheets/sheet1.xml', '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData>'
            + row(31, '4b.156', '25.173') + row(9, '4b.182', '25.239', approved=True)
            + '</sheetData></worksheet>')


def test_read_suggestions_keeps_versions_and_provenance_but_not_manual_decisions(tmp_path):
    workbook(tmp_path / 'revisao_herda_de.xlsx', v2=False)
    workbook(tmp_path / 'revisao_herda_v2.xlsx')
    before = {p: p.read_bytes() for p in tmp_path.iterdir()}
    result = read_suggestions(tmp_path)
    assert set(result) == {'4b.156'}
    assert len(result['4b.156']) == 2
    assert all(r['section'] == '25.173' for r in result['4b.156'])
    assert 'Confiantes!C31:I31' in result['4b.156'][1]['source']
    assert all(p.read_bytes() == data for p, data in before.items())
    assert read_suggestions(None) == {}
