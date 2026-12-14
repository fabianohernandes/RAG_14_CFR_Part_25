"""Mappings de documentos canônicos e relações; texto e consultas em inglês.

python -m src.vectordb.index_schema          # dry-run, sem conexão
python -m src.vectordb.index_schema --apply  # cria somente se não existir

Campos de origem em português devem ser convertidos na ingestão aos campos
em inglês deste mapping (conteudo_* -> text). O mapping estrito rejeita
campos desconhecidos; esta etapa não carrega documentos.
"""

from __future__ import annotations

import argparse
import json

from elasticsearch import BadRequestError

from src.vectordb.es_client import get_client
from utils.config import get_config, require


DOC_TYPES = ("FAR", "CAR_4B", "NPRM", "SC", "ELOS", "EXEMPTION", "AC", "AIR_POLICY")


def build_mapping(cfg: dict | None = None) -> dict:
    cfg = get_config() if cfg is None else cfg
    return {
        "dynamic": "strict",
        "_meta": {"document_unit": "canonical_record", "language": "en", "doc_types": list(DOC_TYPES)},
        "properties": {
            "doc_type": {"type": "keyword"},
            "doc_guid": {"type": "keyword"},
            "doc_number": {"type": "keyword"},
            "title": {"type": "text", "analyzer": "english", "fields": {"keyword": {"type": "keyword"}}},
            "status": {"type": "keyword"},
            "part": {"type": "keyword"},
            "section_refs": {"type": "keyword"},
            "amendment": {"type": "keyword"},
            "section": {"type": "keyword"},
            "doc_subtype": {"type": "keyword"},
            "source_record_id": {"type": "keyword"},
            "source": {"type": "keyword"},
            "is_current": {"type": "boolean"},
            "has_text": {"type": "boolean"},
            "publication_date": {"type": "date", "format": "strict_date_optional_time||epoch_millis"},
            "effective_date": {"type": "date", "format": "strict_date_optional_time||epoch_millis"},
            "docket": {"type": "keyword"},
            "fr_document_number": {"type": "keyword"},
            "applicant": {"type": "keyword"},
            "aircraft_models": {"type": "keyword"},
            "related_fr_documents": {"type": "keyword"},
            "has_corrections": {"type": "boolean"},
            "correction_supersedes_rule": {"type": "boolean"},
            "source_url": {"type": "keyword", "index": False},
            "passages": {"type": "nested", "properties": {
                "position": {"type": "keyword"}, "kind": {"type": "keyword"},
                "text": {"type": "text", "analyzer": "english"}}},
            "semantic_content": {"type": "semantic_text", "inference_id": require(cfg, "embeddings.inference_id"),
                                 "chunking_settings": {"strategy": "none"}},
            "full_text": {"type": "text", "analyzer": "english"},
            "content_hash": {"type": "keyword"},
            "source_format": {"type": "keyword"},
            "structure_fallback": {"type": "boolean"},
        },
    }


def build_relations_mapping() -> dict:
    return {"dynamic": "strict", "properties": {name: {"type": "keyword"} for name in (
        "relation_id", "relation_type", "source_id", "source_type", "target_id", "target_type", "evidence", "source_file", "note")}}


def create_index(dry_run: bool = True, cfg: dict | None = None) -> dict:
    cfg = get_config() if cfg is None else cfg
    index = require(cfg, "elasticsearch.index")
    mapping = build_mapping(cfg)
    if dry_run:
        request = {"index": index, "mappings": mapping}
        print(json.dumps(request, ensure_ascii=False, indent=2))
        return request
    client = get_client(cfg)
    try:
        if client.indices.exists(index=index):
            print(f"Índice {index} já existe; não foi recriado.")
            return {"index": index, "created": False}
        try:
            response = client.indices.create(index=index, mappings=mapping)
        except BadRequestError as exc:
            # Outra execução pode ter criado o índice depois de exists().
            if not isinstance(exc.body, dict) or exc.body.get("error", {}).get("type") != "resource_already_exists_exception":
                raise
            print(f"Índice {index} já existe; não foi recriado.")
            return {"index": index, "created": False}
        result = dict(response)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return result
    finally:
        client.close()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--apply", action="store_true", help="Cria somente o índice/mapping")
    mode.add_argument("--dry-run", action="store_true", help="Padrão: imprime JSON sem rede")
    args = parser.parse_args(argv)
    return create_index(dry_run=not args.apply)


if __name__ == "__main__":
    main()
