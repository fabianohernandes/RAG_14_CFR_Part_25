"""Inspeciona PDFs locais dos ELOS sem texto, sem rede e sem OCR."""
from __future__ import annotations

import argparse
import csv
import json
import re

import pdfplumber

from src.vectordb.corpus_documents import read_jsonl
from utils.config import get_config, ROOT


def inspect_pdf(path, opener=None):
    result = {'pdf_exists': path.is_file(), 'pdf_bytes': 0, 'pdf_pages': None,
              'pdfplumber_chars': None, 'error': ''}
    if not result['pdf_exists']:
        result['error'] = 'local_pdf_missing'
        return result
    result['pdf_bytes'] = path.stat().st_size
    try:
        with (opener or pdfplumber.open)(path) as pdf:
            result['pdf_pages'] = len(pdf.pages)
            texts = [page.extract_text() or '' for page in pdf.pages]
            result['pdfplumber_chars'] = len('\n\n'.join(text for text in texts if text))
    except Exception as exc:
        result['error'] = f'{type(exc).__name__}: {exc}'
    return result


def diagnose(cfg, limit=None, opener=None):
    corpus = cfg['paths']['corpus_dir']
    rows = read_jsonl(corpus / 'elos_index.jsonl')
    missing = [r for r in rows if not (r.get('conteudo_elos') or '').strip()]
    result = []
    for row in missing[:limit]:
        number = str(row.get('finding_number') or '')
        guid = row.get('doc_guid') or row.get('guid')
        filename = row.get('filename') or re.sub(r'[<>:"/\\|?*]', '_', number) + '.pdf'
        path = corpus / 'elos_raw' / filename
        if not path.exists() and row.get('doc_name'):
            alternative = corpus / 'elos_raw' / row['doc_name']
            if alternative.is_file():
                path = alternative
        try:
            local_path = path.relative_to(ROOT).as_posix()
        except ValueError:
            local_path = str(path)
        result.append({'finding_number': number, 'guid': guid,
                       'drs_url': row.get('source_url') or f'https://drs.faa.gov/browse/excelExternalWindow/{guid}?modalOpened=true',
                       'metadata_doc_name': row.get('doc_name') or '',
                       'pdf_identity_note': ('metadata_says_NoAttachment; confirm_PDF_GUID_manually'
                           if path.is_file() and 'noattachment' in str(row.get('doc_name') or '').lower() else ''),
                       'pdf_path': local_path, **inspect_pdf(path, opener)})
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--limit', type=int)
    args = parser.parse_args(argv)
    if args.limit is not None and args.limit < 1:
        parser.error('--limit deve ser positivo')
    cfg = get_config()
    rows = diagnose(cfg, args.limit)
    output = cfg['paths']['processed_dir']
    output.mkdir(parents=True, exist_ok=True)
    path = output / ('elos_sem_texto_sample.csv' if args.limit else 'elos_sem_texto.csv')
    fields = ['finding_number', 'guid', 'drs_url', 'metadata_doc_name', 'pdf_identity_note', 'pdf_path', 'pdf_exists', 'pdf_bytes',
              'pdf_pages', 'pdfplumber_chars', 'error']
    with path.open('w', encoding='utf-8-sig', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)
    print(json.dumps({'records': len(rows), 'examples': rows[:3], 'report': path.name}, ensure_ascii=True, indent=2))
    return rows


if __name__ == '__main__':
    main()
