"""Recupera somente os ELOS do diagnóstico; dry-run por padrão, OCR retomável."""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeout
import csv
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import tempfile

from src.ingestion import fix_policies_meta
from src.ingestion.completar_texto_drs import replace_with_backup, save_manual
from src.ingestion.drs_client import DRSClient
from src.vectordb.corpus_documents import build_documents, read_jsonl
from src.vectordb.es_client import get_client
from src.vectordb.load_remaining import atomic_json, lookup, same_record
from utils.config import get_config, ROOT


class ManualReview(ValueError):
    pass


def useful_chars(text):
    return sum(c.isalnum() for c in text)


def identity_check(row, text):
    normalize = lambda s: re.sub(r'[^A-Z0-9]', '', s.upper())
    expected = re.findall(r'TD-\d{2}-\d{4}-\d{4}-[A-Z]-\d+', row['finding_number'])
    expected = expected or [row['finding_number']]
    if not all(normalize(number) in normalize(text) for number in expected):
        raise ManualReview('PDF não confirma o finding cadastrado: '+row['finding_number'])
    if row['finding_number'] == 'TC0056IB-T-P-4':
        if not ('EMBRAER' in text.upper() and 'ERJ170' in normalize(text)):
            raise ManualReview('Título/modelo do PDF diverge de Embraer ERJ-170')


def extract(path, cfg):
    text = fix_policies_meta.extract_pdf(path)
    if useful_chars(text) >= 200:
        return text, 'pdf_text'
    fix_policies_meta.POPPLER_PATH = str(cfg['ocr']['poppler_path'])
    fix_policies_meta.TESS_CMD = str(cfg['ocr']['tesseract_cmd'])
    return fix_policies_meta.ocr_pdf(path), 'ocr'


def recover(row, diagnostic, cfg, client=None, *, apply=False):
    folder = cfg['paths']['corpus_dir'] / 'elos_raw'
    filename = row.get('filename') or re.sub(r'[<>:"/\\|?*]', '_', row['finding_number'])+'.pdf'
    path = folder / filename
    if Path(filename).name != filename:
        raise ManualReview('Nome de PDF local inválido')
    downloaded = False
    with tempfile.TemporaryDirectory(prefix='elos_') as temp:
        if not path.exists():
            if not client or not row.get('doc_id'):
                raise ManualReview('PDF ausente; registro sem identificador oficial de download')
            # doc_id é o id alf recuperado pelo downloader canônico para este GUID.
            path = client.download({'mainDocumentDownloadURL': '/download/'+row['doc_id']}, temp)
            downloaded = True
        if not path.read_bytes().startswith(b'%PDF'):
            raise ManualReview('Download/arquivo não é PDF (%PDF ausente)')
        fingerprint = hashlib.sha256(path.read_bytes()).hexdigest()
        cache = cfg['paths']['processed_dir'] / 'elos_ocr_cache' / (row['guid']+'.json')
        cached = json.loads(cache.read_text(encoding='utf-8')) if cache.exists() else {}
        if cached.get('pdf_sha256') == fingerprint and cached.get('guid') == row['guid']:
            text, fmt, reused = cached['text'], cached['source_format'], True
        else:
            text, fmt = extract(path, cfg)
            reused = False
        if useful_chars(text) < 200:
            raise ManualReview(f'Texto com menos de 200 caracteres úteis ({useful_chars(text)})')
        if downloaded or diagnostic.get('pdf_identity_note') or row['finding_number']=='TC0056IB-T-P-4':
            identity_check(row, text)
        if apply:
            atomic_json(cache, {'guid': row['guid'], 'pdf_sha256': fingerprint,
                               'source_format': fmt, 'text': text})
            if downloaded:
                destination = folder / filename
                destination.parent.mkdir(parents=True, exist_ok=True)
                # Exclusivo: nunca sobrescrever um PDF existente.
                with destination.open('xb') as stream:
                    stream.write(path.read_bytes())
        return text, fmt, reused, downloaded


def rewrite(path, before, rows, changes, backup):
    lines = before.splitlines(keepends=True)
    ordinal = 0
    for index, line in enumerate(lines):
        if not line.strip():
            continue
        if ordinal in changes:
            ending = b'\r\n' if line.endswith(b'\r\n') else b'\n'
            lines[index] = json.dumps(changes[ordinal], ensure_ascii=False).encode('utf-8')+ending
        ordinal += 1
    after = b''.join(lines)
    def verify(_, content):
        updated = [json.loads(s) for s in content.decode('utf-8-sig').splitlines() if s.strip()]
        expected = [changes.get(i, row) for i, row in enumerate(rows)]
        if updated != expected:
            raise ValueError('Reescrita alterou ordem, contagem ou registros fora do alvo')
    replace_with_backup(path, before, after, backup, verify)


def upsert(client, cfg, records, checkpoint=lambda: None):
    stats = {'indexed': 0, 'skipped': 0, 'errors': []}
    index = cfg['elasticsearch']['index']
    with ThreadPoolExecutor(max_workers=1) as executor:
        for item in records:
            identifier = item['_id']
            try:
                old = lookup(client, index, [item]).get(identifier, {})
                if old.get('error') or (old.get('found') and old['_source'].get('doc_type') != 'ELOS'):
                    raise ValueError('GUID existente incompatível ou erro de mget')
                if same_record(old, item):
                    stats['skipped'] += 1
                    continue
                print(f'ES: indexando {item["_source"]["doc_number"]}; passages={len(item["_source"].get("passages", []))}', flush=True)
                future = executor.submit(client.options(request_timeout=600, max_retries=0).index,
                                         index=index, id=identifier, document=item['_source'])
                while True:
                    try:
                        future.result(timeout=30)
                        break
                    except FutureTimeout:
                        if future.done(): raise
                        print(f'ES: aguardando inferência {identifier}', flush=True)
                        checkpoint()
                stats['indexed'] += 1
            except Exception as exc:
                try:
                    confirmed = same_record(lookup(client, index, [item]).get(identifier, {}), item)
                except Exception:
                    confirmed = False
                if confirmed: stats['indexed'] += 1
                else: stats['errors'].append({'guid': identifier, 'motivo': f'{type(exc).__name__}: {exc}'})
            checkpoint()
    client.indices.refresh(index=index)
    return stats


def run(cfg, *, apply=False, limit=None, drs=None, es=None):
    processed = cfg['paths']['processed_dir']
    diagnostics = list(csv.DictReader((processed/'elos_sem_texto.csv').open(encoding='utf-8-sig')))
    selected = diagnostics[:limit] if limit is not None else diagnostics
    path = cfg['paths']['corpus_dir']/'elos_index.jsonl'
    before = path.read_bytes(); rows = read_jsonl(path)
    by_id = {row.get('doc_guid') or row.get('guid'): i for i, row in enumerate(rows)}
    backup = processed / ('backup_elos_ocr_'+datetime.now(timezone.utc).strftime('%Y%m%d_%H%M%S_%f'))
    report = {'mode': 'apply' if apply else 'dry_run', 'selected': len(selected), 'recovered': 0,
              'manual_review': 0, 'errors': [], 'records': [], 'backup': backup.name if apply else None}
    def checkpoint():
        if apply: atomic_json(processed/'recuperacao_texto_elos.json', report)
    changes, failures, accepted = {}, [], set()
    own_drs = drs is None
    drs = drs or DRSClient(cfg)
    try:
        for n, diagnostic in enumerate(selected, 1):
            guid = diagnostic['guid']; row = rows[by_id[guid]]
            detail = {'guid': guid, 'finding_number': row['finding_number']}
            print(f'ELOS [{n}/{len(selected)}] {row["finding_number"]}', flush=True)
            try:
                if (row.get('conteudo_elos') or '').strip():
                    detail.update(status='already_recovered', chars=len(row['conteudo_elos']))
                    if row.get('source_format') in ('ocr','pdf_text'):
                        accepted.add(guid)
                else:
                    text, fmt, reused, downloaded = recover(row, diagnostic, cfg, drs, apply=apply)
                    updated = {**row, 'conteudo_elos': text, 'source_format': fmt}
                    changes[by_id[guid]] = updated; accepted.add(guid)
                    detail.update(status='recovered', chars=len(text), useful_chars=useful_chars(text),
                                  source_format=fmt, reused=reused, downloaded=downloaded, preview=text[:300])
                    report['recovered'] += 1
            except (ManualReview, ValueError) as exc:
                detail.update(status='manual_review', motivo=str(exc)); report['manual_review'] += 1
                failures.append({'tipo': 'ELOS', 'numero': row['finding_number'], 'guid': guid,
                                 'motivo': str(exc), 'url_drs': diagnostic['drs_url']})
            except Exception as exc:
                detail.update(status='error', motivo=f'{type(exc).__name__}: {exc}')
                report['errors'].append(detail.copy())
            report['records'].append(detail); checkpoint()
            print(json.dumps(detail, ensure_ascii=True), flush=True)
        if apply:
            if changes: rewrite(path, before, rows, changes, backup)
            save_manual(processed/'revisao_manual.json', failures, backup,
                        resolved={('ELOS', guid) for guid in accepted})
            if accepted:
                records, _, _ = build_documents(cfg, types=['ELOS'])
                records = [r for r in records if r['_id'] in accepted]
                own_es = es is None; es = es or get_client(cfg)
                try: report['indexing'] = upsert(es, cfg, records, checkpoint)
                finally:
                    if own_es: es.close()
            report['remaining_without_text'] = sum(not (r.get('conteudo_elos') or '').strip() for r in read_jsonl(path))
            checkpoint()
    finally:
        if own_drs: drs.session.close()
    print(json.dumps({k:v for k,v in report.items() if k!='records'}, ensure_ascii=True, indent=2), flush=True)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--apply', action='store_true'); parser.add_argument('--limit', type=int)
    args = parser.parse_args()
    if args.limit is not None and args.limit < 1: parser.error('--limit deve ser positivo')
    return run(get_config(), apply=args.apply, limit=args.limit)


if __name__ == '__main__': main()
