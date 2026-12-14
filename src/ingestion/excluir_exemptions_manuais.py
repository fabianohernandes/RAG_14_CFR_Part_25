"""Arquiva somente exclusões aprovadas; padrão dry-run, backup antes de gravar."""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import shutil

from src.ingestion.atualizar_corpus import load_records
from src.ingestion.correcoes_referencias import load_corrections
from src.ingestion.descartes_drs import excluded_guids, normalized_guid
from src.vectordb.es_client import get_client
from utils.config import get_config


def run(cfg, *, apply=False, limit=None, client=None):
    corpus, processed = cfg['paths']['corpus_dir'], cfg['paths']['processed_dir']
    index_path, meta_path = corpus / 'exemptions_index.jsonl', corpus / 'exemptions_metadata.json'
    archive_path = corpus / 'excluidos' / 'exemptions_excluidas.jsonl'
    index_rows, meta_rows, archived = (load_records(p) for p in (index_path, meta_path, archive_path))
    approvals = [r for r in load_corrections(cfg) if r['acao']=='exclude_document']
    if any(normalized_guid(r['source_id']) not in excluded_guids(cfg, 'EXEMPTION') for r in approvals):
        raise ValueError('Exclusão não está na lista do config')
    own = apply and client is None
    client = client or (get_client(cfg) if apply else None)
    try:
        found = {}
        if apply:
            found = {d['_id']: d.get('found', False) for d in client.mget(
                index=cfg['elasticsearch']['index'], ids=[r['source_id'] for r in approvals], source=False)['docs']}
        present = {normalized_guid(r['guid']) for r in index_rows + meta_rows}
        selected = [r for r in approvals if normalized_guid(r['source_id']) in present or found.get(r['source_id'])]
        if limit is not None:
            selected = selected[:limit]
        ids = {normalized_guid(r['source_id']) for r in selected}
        report = {'mode': 'apply' if apply else 'dry_run', 'selected': [r['source_id'] for r in selected],
                  'before': {'index': len(index_rows), 'metadata': len(meta_rows)}, 'docs_deleted': 0,
                  'relations_deleted': 0, 'archive_added': 0}
        if apply and selected:
            stamp = datetime.now(timezone.utc).strftime('%Y%m%d_%H%M%S_%f')
            backup = processed / f'backup_exclusoes_{stamp}'
            backup.mkdir(parents=True)
            for path in (index_path, meta_path, archive_path):
                if path.exists():
                    shutil.copy2(path, backup / path.name)
            originals = {normalized_guid(r['guid']): r for r in index_rows}
            metadata = {normalized_guid(r['guid']): r for r in meta_rows}
            archived_ids = {normalized_guid(r['source_id']) for r in archived}
            for approval in selected:
                guid = normalized_guid(approval['source_id'])
                if guid not in archived_ids:
                    if guid not in originals or guid not in metadata:
                        raise ValueError('Registro original incompleto; exclusão abortada')
                    archived.append({'source_id': approval['source_id'], 'registro': originals[guid],
                        'metadata': metadata[guid], 'motivo': approval['motivo'], 'fonte': approval['fonte']})
                    report['archive_added'] += 1
            archive_path.parent.mkdir(parents=True, exist_ok=True)
            tmp = archive_path.with_suffix('.jsonl.tmp')
            tmp.write_text(''.join(json.dumps(r, ensure_ascii=False)+'\n' for r in archived), encoding='utf-8')
            tmp.replace(archive_path)
            # Preserve every retained JSONL line byte for byte.
            lines = index_path.read_bytes().splitlines(keepends=True)
            kept_lines = [line for line in lines if not line.strip() or
                          normalized_guid(json.loads(line.decode('utf-8-sig'))['guid']) not in ids]
            tmp = index_path.with_suffix('.jsonl.tmp'); tmp.write_bytes(b''.join(kept_lines)); tmp.replace(index_path)
            retained_meta = [r for r in meta_rows if normalized_guid(r['guid']) not in ids]
            tmp = meta_path.with_suffix('.json.tmp')
            tmp.write_text(json.dumps(retained_meta, ensure_ascii=False, indent=2)+'\n', encoding='utf-8'); tmp.replace(meta_path)
            raw_ids = [r['source_id'] for r in selected]
            result = client.delete_by_query(index=cfg['elasticsearch']['relations_index'],
                query={'bool': {'should': [{'terms': {'source_id': raw_ids}}, {'terms': {'target_id': raw_ids}}],
                                'minimum_should_match': 1}}, refresh=True, conflicts='abort')
            if result.get('failures'):
                raise ValueError(f'Relation deletion failures: {result["failures"]}')
            report['relations_deleted'] = result['deleted']
            for guid in raw_ids:
                result = client.options(ignore_status=[404]).delete(index=cfg['elasticsearch']['index'], id=guid)
                report['docs_deleted'] += result.get('result') == 'deleted'
            client.indices.refresh(index=cfg['elasticsearch']['index'])
            report['backup'] = backup.name
        report['after'] = {'index': len(load_records(index_path)), 'metadata': len(load_records(meta_path))}
        if apply:
            processed.mkdir(parents=True, exist_ok=True)
            stamp = datetime.now(timezone.utc).strftime('%Y%m%d_%H%M%S_%f')
            (processed / f'exclusoes_manuais_{stamp}.json').write_text(
                json.dumps(report, ensure_ascii=False, indent=2)+'\n', encoding='utf-8')
        print(json.dumps(report, ensure_ascii=True, indent=2), flush=True)
        return report
    finally:
        if own:
            client.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--apply', action='store_true'); parser.add_argument('--limit', type=int)
    args = parser.parse_args()
    if args.limit is not None and args.limit < 1:
        parser.error('limit deve ser positivo')
    return run(get_config(), apply=args.apply, limit=args.limit)


if __name__ == '__main__':
    main()
