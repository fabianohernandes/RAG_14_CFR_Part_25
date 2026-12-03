from unittest.mock import MagicMock, Mock

from src.ingestion.diagnosticar_elos_sem_texto import diagnose, inspect_pdf
from tests.test_prepare_indices import write_rows


def test_pdf_diagnostics_counts_pages_and_text_without_ocr(tmp_path):
    path = tmp_path / 'scan.pdf'
    path.write_bytes(b'%PDF fixture')
    opener = MagicMock()
    opener.return_value.__enter__.return_value.pages = [Mock(extract_text=Mock(return_value=None)), Mock(extract_text=Mock(return_value='abc'))]
    result = inspect_pdf(path, opener)
    assert result == {'pdf_exists': True, 'pdf_bytes': 12, 'pdf_pages': 2, 'pdfplumber_chars': 3, 'error': ''}
    assert inspect_pdf(tmp_path / 'missing.pdf', opener)['error'] == 'local_pdf_missing'


def test_lists_only_empty_elos_and_uses_actual_filename(tmp_path):
    (tmp_path / 'elos_raw').mkdir()
    (tmp_path / 'elos_raw' / 'finding_GUID.pdf').write_bytes(b'fake')
    write_rows(tmp_path / 'elos_index.jsonl', [
        {'finding_number': 'finding', 'guid': 'GUID', 'filename': 'finding_GUID.pdf', 'doc_name': 'GUID.NoAttachment.html', 'source_url': 'https://drs.faa.gov/example', 'conteudo_elos': ''},
        {'finding_number': 'other', 'guid': 'OTHER', 'conteudo_elos': 'Existing text.'}])
    opener = MagicMock()
    opener.return_value.__enter__.return_value.pages = [Mock(extract_text=Mock(return_value=''))]
    rows = diagnose({'paths': {'corpus_dir': tmp_path}}, opener=opener)
    assert len(rows) == 1 and rows[0]['guid'] == 'GUID'
    assert rows[0]['pdf_exists'] and rows[0]['pdfplumber_chars'] == 0
    assert rows[0]['pdf_path'].endswith('finding_GUID.pdf')
    assert rows[0]['pdf_identity_note'] == 'metadata_says_NoAttachment; confirm_PDF_GUID_manually'
