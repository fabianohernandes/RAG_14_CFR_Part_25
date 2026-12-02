"""Inventário com corpus temporário e DRS mockado, sem rede."""

import csv
import json
from unittest.mock import Mock, call

import pytest

from src.ingestion import inventario_drs as inventory


def page(documents=(), total=None, more=False):
    return {
        "documents": list(documents),
        "summary": {
            "totalItems": len(documents) if total is None else total,
            "hasMoreItems": more,
        },
    }


@pytest.fixture
def setup(tmp_path, monkeypatch):
    corpus = tmp_path / "corpus"
    corpus.mkdir()
    cfg = {"paths": {"corpus_dir": corpus, "processed_dir": tmp_path / "processed"}}
    for name, field in inventory.LOCAL_SOURCES.values():
        rows = [{field: "GUID-A"}]
        path = corpus / name
        text = "\n".join(json.dumps(row) for row in rows) if path.suffix == ".jsonl" else json.dumps(rows)
        path.write_text(text, encoding="utf-8")
    client = Mock(spec=inventory.DRSClient)
    client.session = Mock()
    constructor = Mock(return_value=client)
    monkeypatch.setattr(inventory, "get_config", lambda: cfg)
    monkeypatch.setattr(inventory, "DRSClient", constructor)
    return cfg, client, constructor


def read_csv(cfg):
    path = cfg["paths"]["processed_dir"] / "inventario_drs.csv"
    with path.open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def test_rapido_uma_requisicao_por_tipo_e_nao_inventa_diferencas(setup, capsys):
    cfg, client, constructor = setup
    before = {p.name: p.read_bytes() for p in cfg["paths"]["corpus_dir"].iterdir()}
    client.list_page.return_value = page(total=12, more=True)
    inventory.main(["--types", ",".join(k for k in inventory.LOCAL_SOURCES if k != "EXEMPTION")])
    constructor.assert_called_once_with(cfg)
    assert client.list_page.call_args_list == [
        call(kind, offset=0, filters=inventory.filters_for(kind))
        for kind in inventory.LOCAL_SOURCES if kind != "EXEMPTION"
    ]
    rows = read_csv(cfg)
    assert len(rows) == 6
    assert all(row["drs_part25"] == "12" and row["local"] == "1" for row in rows)
    assert all(row["faltando"] == row["sobrando"] == "" for row in rows)
    assert not list(cfg["paths"]["processed_dir"].glob("*.json"))
    assert before == {p.name: p.read_bytes() for p in cfg["paths"]["corpus_dir"].iterdir()}
    output = capsys.readouterr().out
    assert "DRS Part 25" in output and "não apurado" in output
    client.session.close.assert_called_once()


def test_filtros_exatos():
    for kind in ("AC", "ELOS", "SCFINAL", "NPRM", "AIR_POLICY"):
        assert inventory.filters_for(kind) == {"drs:partNumber": ["Part 25"]}
    assert inventory.filters_for("FAR") == {
        "drs:partNumberDescription": [
            "Part 25 - AIRWORTHINESS STANDARDS: TRANSPORT CATEGORY AIRPLANES"
        ],
    }
    assert inventory.filters_for("EXEMPTION") is None


def test_ids_pagina_reutiliza_primeira_pagina_e_lista_ambas_diferencas(setup):
    cfg, client, _ = setup
    path = cfg["paths"]["corpus_dir"] / "ac_metadata.json"
    path.write_text(json.dumps([{"doc_guid": "guid-a"}, {"doc_guid": "GUID-EXTRA"}]), encoding="utf-8")
    client.list_page.side_effect = [
        page([{"documentGuid": "GUID-A"}], total=2, more=True),
        page([{"documentGuid": "GUID-B"}], total=2),
    ]
    inventory.main(["--ids", "--types", "ac"])
    assert client.list_page.call_args_list == [
        call("AC", offset=0, filters={"drs:partNumber": ["Part 25"]}),
        call("AC", offset=1, filters={"drs:partNumber": ["Part 25"]}),
    ]
    result = json.loads((cfg["paths"]["processed_dir"] / "inventario_faltantes_AC.json").read_text(encoding="utf-8"))
    assert result["faltantes"] == ["GUID-B"]
    assert result["sobrando"] == ["GUID-EXTRA"]
    assert result["total_drs"] == result["total_local"] == 2
    assert result["identificador_drs"] == "documentGuid"
    assert read_csv(cfg)[0]["faltando"] == read_csv(cfg)[0]["sobrando"] == "1"
    client.session.close.assert_called_once()


@pytest.mark.parametrize("kind", ["ELOS", "EXEMPTION"])
def test_guid_local_com_versao_e_doc_id_pdf_distinto(setup, kind):
    cfg, client, _ = setup
    path = cfg["paths"]["corpus_dir"] / inventory.LOCAL_SOURCES[kind][0]
    path.write_text(json.dumps([{"guid": "guid-a.0001", "doc_id": "OUTRO-PDF"}]), encoding="utf-8")
    client.list_page.return_value = page([{
        "documentGuid": "GUID-A", "drs:exemptionRegulationDescription": ["25.1309(b)"],
    }])
    inventory.main(["--ids", "--types", kind])
    row = read_csv(cfg)[0]
    assert row["faltando"] == row["sobrando"] == "0"
    if kind == "EXEMPTION":
        assert row["escopo"] == "Part 25 (filtro local)"
        client.list_page.assert_called_once_with("EXEMPTION", offset=0, filters=None)


def test_sc_usa_guid_e_preserva_documentos_com_mesmo_numero(setup):
    cfg, client, _ = setup
    path = cfg["paths"]["corpus_dir"] / "sc_sections.jsonl"
    rows = [{"doc_guid": guid, "sc_number": "25-235-SC"} for guid in ("GUID-A", "GUID-B")]
    path.write_text("\n".join(json.dumps(row) for row in rows), encoding="utf-8")
    client.list_page.return_value = page([{"documentGuid": guid} for guid in ("GUID-A", "GUID-B")])
    inventory.main(["--ids", "--types", "SCFINAL"])
    row = read_csv(cfg)[0]
    assert row["local"] == "2"
    assert row["faltando"] == row["sobrando"] == "0"


def test_types_deduplica_e_dry_run_nao_cria_saida(setup):
    cfg, client, _ = setup
    client.list_page.return_value = page([{"documentGuid": "GUID-A"}])
    inventory.main(["--types", " ac,ELOS,ac ", "--ids", "--dry-run"])
    assert [c.args[0] for c in client.list_page.call_args_list] == ["AC", "ELOS"]
    assert not cfg["paths"]["processed_dir"].exists()


@pytest.mark.parametrize("types", ["", "AC,", "TCDS"])
def test_tipo_invalido_sem_rede(setup, types):
    _, client, constructor = setup
    with pytest.raises(SystemExit):
        inventory.main(["--types", types])
    constructor.assert_not_called()
    client.list_page.assert_not_called()


def test_nprm_mostra_progresso_antes_e_depois_da_consulta(setup, capsys):
    _, client, _ = setup

    def fetch(*args, **kwargs):
        output = capsys.readouterr().out
        assert "NPRM: consultando página 1" in output
        assert "~36 s/página" in output
        return page([{"documentGuid": "GUID-A"}])

    client.list_page.side_effect = fetch
    inventory.main(["--types", "NPRM", "--ids", "--dry-run"])
    assert "NPRM: 1/1 registros recebidos" in capsys.readouterr().out


@pytest.mark.parametrize("payload, message", [
    (page([{}]), "sem documentGuid"),
    (page([], total=2, more=True), "paginação inconsistente"),
    (page([], total=2), "paginação incompleta"),
])
def test_ids_falha_sem_gravar_resultado_incompleto(setup, payload, message):
    cfg, client, _ = setup
    client.list_page.return_value = payload
    with pytest.raises(ValueError, match=message):
        inventory.main(["--types", "AC", "--ids"])
    assert not cfg["paths"]["processed_dir"].exists()
    client.session.close.assert_called_once()


def test_total_muda_entre_paginas(setup):
    _, client, _ = setup
    client.list_page.side_effect = [
        page([{"documentGuid": "GUID-A"}], total=2, more=True),
        page([{"documentGuid": "GUID-B"}], total=3),
    ]
    with pytest.raises(ValueError, match="total DRS mudou"):
        inventory.main(["--types", "AC", "--ids", "--dry-run"])


@pytest.mark.parametrize("content, message", [
    ('[{"ac_number": "AC 25-1"}]', "campo doc_guid"),
    ('{"documents": []}', "esperado array JSON"),
])
def test_metadata_invalido_sem_rede(setup, content, message):
    cfg, _, constructor = setup
    (cfg["paths"]["corpus_dir"] / "ac_metadata.json").write_text(content, encoding="utf-8")
    with pytest.raises(ValueError, match=message):
        inventory.main(["--types", "AC"])
    constructor.assert_not_called()


def test_arquivo_ausente_nao_e_tratado_como_zero(setup):
    cfg, _, constructor = setup
    (cfg["paths"]["corpus_dir"] / "ac_metadata.json").unlink()
    with pytest.raises(FileNotFoundError):
        inventory.main(["--types", "AC"])
    constructor.assert_not_called()


def test_arquivo_vazio_e_drs_vazio(setup):
    cfg, client, _ = setup
    (cfg["paths"]["corpus_dir"] / "far_sections.jsonl").write_text("\n", encoding="utf-8")
    client.list_page.return_value = page()
    inventory.main(["--types", "FAR", "--ids"])
    row = read_csv(cfg)[0]
    assert row["drs_part25"] == row["local"] == row["faltando"] == row["sobrando"] == "0"


def test_erro_drs_fecha_sessao_sem_saida(setup):
    cfg, client, _ = setup
    client.list_page.side_effect = RuntimeError("DRS indisponível")
    with pytest.raises(RuntimeError, match="DRS indisponível"):
        inventory.main(["--types", "AC"])
    client.session.close.assert_called_once()
    assert not cfg["paths"]["processed_dir"].exists()


@pytest.mark.parametrize("values, expected", [
    (["25.1309(b)"], True),
    (["Part 25.785(b)"], True),
    (["25"], True),
    (["Part 25"], True),
    (["25(a)"], True),
    (["Part25.1"], True),
    (["Part\t25.1"], True),
    (["25 Appendix K"], True),
    (["125.265", "135.25", "45.25", "121.317(a)"], False),
    (["121.317(a)"], False),
    (["135.25", "25.981(d)"], True),
    ("25.1309(b)", True),
    (["25\tAppendix K"], True),
    (["250.1", " 25.1309", "Part 125.1", "25abc"], False),
    ([None, 25, "125.265"], False),
    (None, False),
    ([], False),
])
def test_filtro_local_exemption(values, expected):
    assert inventory.is_exemption_part25({
        "drs:exemptionRegulationDescription": values,
    }) is expected


def test_exemption_pagina_sem_filtro_salva_lista_e_reutiliza_cache(setup, capsys):
    cfg, client, _ = setup
    a = {"documentGuid": "GUID-A", "drs:exemptionRegulationDescription": "25.1309(b)"}
    b = {"documentGuid": "GUID-B", "drs:exemptionRegulationDescription": ["135.25", "25 Appendix K"]}
    excluded = {"documentGuid": "OUTRO", "drs:exemptionRegulationDescription": ["125.265", "135.25", "45.25"]}
    client.list_page.side_effect = [
        page([a, excluded, {}], total=5, more=True),
        page([b, excluded], total=5),
    ]
    before = (cfg["paths"]["corpus_dir"] / "exemptions_metadata.json").read_bytes()
    inventory.main(["--types", "EXEMPTION"])
    assert client.list_page.call_args_list == [
        call("EXEMPTION", offset=0, filters=None),
        call("EXEMPTION", offset=3, filters=None),
    ]
    cache = cfg["paths"]["processed_dir"] / "exemptions_part25_drs.json"
    assert json.loads(cache.read_text(encoding="utf-8")) == [a, b]
    raw_cache = cache.with_name("exemptions_all_drs.json")
    assert json.loads(raw_cache.read_text(encoding="utf-8")) == [a, excluded, {}, b, excluded]
    assert read_csv(cfg)[0]["drs_part25"] == "2"
    assert read_csv(cfg)[0]["faltando"] == ""
    output = capsys.readouterr().out
    assert "consultando página 1, offset=0" in output
    assert "consultando página 2, offset=3" in output
    assert "página 2, 5/5 registros recebidos; 2 Part 25" in output

    client.list_page.reset_mock()
    client.list_page.side_effect = AssertionError("Cache deve evitar qualquer consulta")
    inventory.main(["--ids", "--types", "EXEMPTION"])
    client.list_page.assert_not_called()
    assert "cache bruto carregado, 5 registros; 2 Part 25" in capsys.readouterr().out
    row = read_csv(cfg)[0]
    assert row["drs_part25"] == "2" and row["local"] == "1"
    assert row["faltando"] == "1" and row["sobrando"] == "0"
    assert row["escopo"] == "Part 25 (filtro local)"
    result = json.loads((cache.parent / "inventario_faltantes_EXEMPTION.json").read_text(encoding="utf-8"))
    assert result["faltantes"] == ["GUID-B"] and result["sobrando"] == []
    assert before == (cfg["paths"]["corpus_dir"] / "exemptions_metadata.json").read_bytes()


def test_exemption_dry_run_nao_grava_cache(setup):
    cfg, client, _ = setup
    client.list_page.return_value = page([{
        "documentGuid": "GUID-A", "drs:exemptionRegulationDescription": ["25 Appendix K"],
    }])
    inventory.main(["--ids", "--types", "EXEMPTION", "--dry-run"])
    assert not cfg["paths"]["processed_dir"].exists()


@pytest.mark.parametrize("payload, message", [
    (page([], total=2, more=True), "paginação inconsistente"),
    (page([], total=2), "paginação incompleta"),
    (page([{"drs:exemptionRegulationDescription": ["25.1"]}]), "sem documentGuid"),
])
def test_exemption_erro_nao_grava_cache_incompleto(setup, payload, message):
    cfg, client, _ = setup
    client.list_page.return_value = payload
    with pytest.raises(ValueError, match=message):
        inventory.main(["--ids", "--types", "EXEMPTION"])
    assert not cfg["paths"]["processed_dir"].exists()
    client.session.close.assert_called_once()


@pytest.mark.parametrize("cached", [{"documents": []}, [None]])
def test_exemption_cache_invalido_nao_aceita_contagem(setup, cached):
    cfg, client, _ = setup
    processed = cfg["paths"]["processed_dir"]
    processed.mkdir()
    (processed / "exemptions_all_drs.json").write_text(json.dumps(cached), encoding="utf-8")
    with pytest.raises(ValueError, match="Cache bruto EXEMPTION inválido"):
        inventory.main(["--ids", "--types", "EXEMPTION"])
    client.list_page.assert_not_called()
    assert not (processed / "inventario_drs.csv").exists()


def test_exemption_reaplica_regex_no_bruto_e_substitui_filtrado_antigo(setup):
    cfg, client, _ = setup
    processed = cfg["paths"]["processed_dir"]
    processed.mkdir()
    a = {"documentGuid": "GUID-A", "drs:exemptionRegulationDescription": ["Part 25.785(b)"]}
    b = {"documentGuid": "GUID-B", "drs:exemptionRegulationDescription": ["25"]}
    excluded = {"documentGuid": "OUTRO", "drs:exemptionRegulationDescription": ["121.317(a)"]}
    raw_cache = processed / "exemptions_all_drs.json"
    raw_cache.write_text(json.dumps([a, b, excluded]), encoding="utf-8")
    filtered = processed / "exemptions_part25_drs.json"
    filtered.write_text("[]", encoding="utf-8")
    before = raw_cache.read_bytes()
    client.list_page.side_effect = AssertionError("Cache bruto deve evitar a rede")
    inventory.main(["--ids", "--types", "EXEMPTION"])
    client.list_page.assert_not_called()
    assert json.loads(filtered.read_text(encoding="utf-8")) == [a, b]
    assert raw_cache.read_bytes() == before
    row = read_csv(cfg)[0]
    assert row["drs_part25"] == "2" and row["faltando"] == "1"


def test_exemption_so_cache_filtrado_exige_paginacao_e_salva_bruto(setup):
    cfg, client, _ = setup
    processed = cfg["paths"]["processed_dir"]
    processed.mkdir()
    filtered = processed / "exemptions_part25_drs.json"
    filtered.write_text("[]", encoding="utf-8")
    doc = {"documentGuid": "GUID-A", "drs:exemptionRegulationDescription": ["Part 25.785(b)"]}
    client.list_page.return_value = page([doc])
    inventory.main(["--ids", "--types", "EXEMPTION"])
    client.list_page.assert_called_once_with("EXEMPTION", offset=0, filters=None)
    assert json.loads(filtered.read_text(encoding="utf-8")) == [doc]
    assert json.loads((processed / "exemptions_all_drs.json").read_text(encoding="utf-8")) == [doc]


def test_far_descartes_conhecidos_nao_reaparecem_em_faltantes(setup):
    cfg, client, _ = setup
    guids = ["GUID-A", *inventory.FAR_DESCARTES_CONHECIDOS]
    client.list_page.return_value = page([{"documentGuid": guid} for guid in guids])
    inventory.main(["--ids", "--types", "FAR"])
    path = cfg["paths"]["processed_dir"] / "inventario_faltantes_FAR.json"
    result = json.loads(path.read_text(encoding="utf-8"))
    assert result["faltantes"] == []
    assert result["sobrando"] == []
    assert len(result["descartes_conhecidos"]) == 3
    assert all(row["motivo"] for row in result["descartes_conhecidos"])
    assert read_csv(cfg)[0]["faltando"] == "0"
    assert read_csv(cfg)[0]["descartes_conhecidos"] == "3"
