import json
import re
from unittest.mock import Mock

from elastic_transport import ApiResponseMeta, NodeConfig
from elasticsearch import BadRequestError
import pytest

from src.vectordb import index_schema as schema


@pytest.fixture
def env(monkeypatch):
    cfg = {"elasticsearch": {"index": "pda_rag_part25"},
           "embeddings": {"inference_id": ".elser-2-elasticsearch"}}
    client, factory = Mock(), Mock()
    factory.return_value = client
    monkeypatch.setattr(schema, "get_config", lambda: cfg)
    monkeypatch.setattr(schema, "get_client", factory)
    return cfg, client, factory


def test_mapping_campos_ingles_tipos_analisadores_e_elser(env):
    _, _, factory = env
    mapping = schema.build_mapping()
    properties = mapping["properties"]
    assert set(properties) == {"doc_type", "doc_guid", "doc_number", "title", "status", "part",
                               "section_refs", "amendment", "publication_date", "effective_date", "docket",
                               "fr_document_number", "applicant", "aircraft_models", "related_fr_documents",
                               "has_corrections", "correction_supersedes_rule", "source_url", "section", "source",
                               "doc_subtype", "source_record_id", "is_current", "has_text", "passages", "semantic_content",
                               "full_text", "content_hash", "source_format", "structure_fallback"}
    assert "dates" not in properties
    assert all(re.fullmatch(r"[a-z][a-z_]*", field) for field in properties)
    assert mapping["dynamic"] == "strict" and mapping["_meta"]["language"] == "en"
    assert mapping["_meta"]["document_unit"] == "canonical_record"
    assert mapping["_meta"]["doc_types"] == ["FAR", "CAR_4B", "NPRM", "SC", "ELOS", "EXEMPTION", "AC", "AIR_POLICY"]
    for field in ("doc_type", "doc_guid", "doc_number", "status", "part", "section_refs", "amendment",
                  "docket", "fr_document_number", "applicant", "aircraft_models", "related_fr_documents"):
        assert properties[field] == {"type": "keyword"}
    assert properties["title"] == {"type": "text", "analyzer": "english", "fields": {"keyword": {"type": "keyword"}}}
    assert properties["full_text"] == {"type": "text", "analyzer": "english"}
    for field in ("publication_date", "effective_date"):
        assert properties[field] == {"type": "date", "format": "strict_date_optional_time||epoch_millis"}
    for field in ("has_corrections", "correction_supersedes_rule"):
        assert properties[field] == {"type": "boolean"}
    assert properties["source_url"] == {"type": "keyword", "index": False}
    assert properties["semantic_content"] == {"type": "semantic_text", "inference_id": ".elser-2-elasticsearch",
                                              "chunking_settings": {"strategy":"none"}}
    assert properties["passages"] == {"type":"nested","properties":{
        "position":{"type":"keyword"},"kind":{"type":"keyword"},"text":{"type":"text","analyzer":"english"}}}
    factory.assert_not_called()


def test_mapping_usa_endpoint_do_config_e_resultados_independentes(env):
    cfg, _, _ = env
    cfg["embeddings"]["inference_id"] = "endpoint-configurado"
    first = schema.build_mapping()
    first["properties"]["full_text"]["analyzer"] = "simple"
    second = schema.build_mapping()
    assert second["properties"]["full_text"]["analyzer"] == "english"
    assert second["properties"]["semantic_content"]["inference_id"] == "endpoint-configurado"


def test_dry_run_imprime_json_sem_cliente_credenciais_ou_rede(env, capsys):
    _, _, factory = env
    result = schema.main([])
    assert json.loads(capsys.readouterr().out) == result
    assert result == {"index": "pda_rag_part25", "mappings": schema.build_mapping()}
    factory.assert_not_called()


def test_apply_cria_so_mapping_e_fecha_cliente(env, capsys):
    cfg, client, factory = env
    client.indices.exists.return_value = False
    response = {"acknowledged": True, "shards_acknowledged": True, "index": "pda_rag_part25"}
    client.indices.create.return_value = response
    assert schema.main(["--apply"]) == response
    factory.assert_called_once_with(cfg)
    client.indices.create.assert_called_once_with(index="pda_rag_part25", mappings=schema.build_mapping())
    assert json.loads(capsys.readouterr().out) == response
    client.index.assert_not_called()
    client.bulk.assert_not_called()
    client.indices.put_mapping.assert_not_called()
    client.close.assert_called_once()


def test_indice_existente_so_avisa_sem_recriar_ou_mudar_mapping(env, capsys):
    _, client, _ = env
    client.indices.exists.return_value = True
    assert schema.create_index(dry_run=False) == {"index": "pda_rag_part25", "created": False}
    assert "já existe" in capsys.readouterr().out
    client.indices.create.assert_not_called()
    client.indices.delete.assert_not_called()
    client.indices.put_mapping.assert_not_called()
    client.close.assert_called_once()


def es_error(error_type):
    meta = ApiResponseMeta(status=400, http_version="1.1", headers={}, duration=0,
                           node=NodeConfig("https", "example.test", 443))
    return BadRequestError("Erro de teste", meta, {"error": {"type": error_type}})


def test_criacao_concorrente_nao_apaga_indice(env):
    _, client, _ = env
    client.indices.exists.return_value = False
    client.indices.create.side_effect = es_error("resource_already_exists_exception")
    assert schema.create_index(False)["created"] is False
    client.indices.delete.assert_not_called()
    client.close.assert_called_once()


def test_erro_de_mapping_e_propagado_sem_carga(env):
    _, client, _ = env
    client.indices.exists.return_value = False
    client.indices.create.side_effect = es_error("mapper_parsing_exception")
    with pytest.raises(BadRequestError):
        schema.create_index(False)
    client.index.assert_not_called()
    client.bulk.assert_not_called()
    client.close.assert_called_once()
