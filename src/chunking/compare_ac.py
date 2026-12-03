"""Dry-run local da uniao de passages AC; nao modifica o corpus."""
import argparse
import json

from src.chunking.chunker import TokenCounter, chunk_record
from src.vectordb.corpus_documents import read_jsonl
from src.vectordb.prepare_indices import describe
from utils.config import get_config


def compare(cfg, limit=None):
    rows = read_jsonl(cfg['paths']['corpus_dir'] / 'ac_index.jsonl')[:limit]
    counter = TokenCounter()
    result = {'docs': len(rows), 'token_estimator': counter.method}
    for label, enabled in [('before', False), ('after', True)]:
        passages = [p for row in rows for p in chunk_record('AC', row, counter,
                    {**cfg.get('chunking', {}), 'merge_ac_neighbors': enabled}).passages]
        result[label] = {'passages': len(passages),
                         'words': describe([len(p['text'].split()) for p in passages]),
                         'tokens': describe([counter(p['text']) for p in passages])}
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--limit', type=int)
    parser.add_argument('--dry-run', action='store_true')
    args = parser.parse_args(argv)
    if args.limit is not None and args.limit < 1:
        parser.error('--limit deve ser positivo')
    cfg = get_config()
    result = compare(cfg, args.limit)
    path = cfg['paths']['processed_dir'] / ('ac_passages_comparison_sample.json' if args.limit else 'ac_passages_comparison.json')
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(result, indent=2) + '\n', encoding='utf-8')
    print(json.dumps(result, indent=2))
    return result


if __name__ == '__main__':
    main()
