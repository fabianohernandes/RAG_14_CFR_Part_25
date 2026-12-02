"""Atualização incremental com DRS mockado e corpus isolado em tmp_path."""

import importlib
import json
from pathlib import Path
from unittest.mock import Mock, patch

import pytest

from src.ingestion import atualizar_corpus as update
from src.ingestion.drs_client import DRSClient

REAL_EXTRACT_TEXT = update.extract_text

def write_rows(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    text = ("".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows)
            if path.suffix == ".jsonl" else json.dumps(rows, ensure_ascii=False, indent=2) + "\n")
    path.write_text(text, encoding="utf-8")


def raw_doc(guid="NEW", number="AC 25-NEW", **fields):
    return {"documentGuid": guid, "drs:documentNumber": number,
            "drs:title": "Documento de teste", "drs:status": "Current",
            "drs:partNumber": ["Part 25"],
            "documentURL": f"https://drs.faa.gov/browse/excelExternalWindow/{guid}.0001",
            "mainDocumentDownloadURL": f"https://drs.faa.gov/api/drs/data-pull/download/pdf-{guid}",
            "mainDocumentFileName": number + ".pdf", **fields}


@pytest.fixture
def env(tmp_path, monkeypatch):
    corpus, processed = tmp_path / "corpus", tmp_path / "processed"
    corpus.mkdir()
    processed.mkdir()
    cfg = {"paths": {"corpus_dir": corpus, "processed_dir": processed},
           "ocr": {"poppler_path": "poppler-test", "tesseract_cmd": "tesseract-test"}}
    documents = {}
    client = Mock(spec=DRSClient)
    client.session = Mock()
    client.iter_documents.side_effect = lambda kind, **kwargs: iter(documents.get(kind, []))
    client.file_id.side_effect = DRSClient.file_id
    response = Mock(content=b"%PDF-1.7\nconteudo", headers={"Content-Type": "application/pdf"})
    client._request.return_value = response
    factory = Mock(return_value=client)
    factory.file_id.side_effect = DRSClient.file_id
    monkeypatch.setattr(update, "DRSClient", factory)
    monkeypatch.setattr(update, "get_config", lambda: cfg)
    extraction = Mock(return_value="Texto aeronáutico extraído")
    monkeypatch.setattr(update, "extract_text", extraction)

    def seed(kind, new, existing=(), meta=None):
        documents[kind] = list(new)
        meta_name, index_name, _, _, text_field = update.FORMATS[kind]
        write_rows(corpus / index_name, list(existing))
        if meta_name:
            write_rows(corpus / meta_name, list(meta) if meta is not None else [
                {k: v for k, v in row.items() if k != text_field} for row in existing])
        (processed / f"inventario_faltantes_{kind}.json").write_text(json.dumps({
            "faltantes": [doc["documentGuid"] for doc in new], "sobrando": ["SOBRA-INTOCADA"],
        }), encoding="utf-8")

    return cfg, client, documents, seed, extraction


def test_ac_um_apply_preserva_registros_backup_e_segunda_execucao_pula(env):
    cfg, client, _, seed, _ = env
    old = {"doc_guid": "OLD", "ac_number": "AC antiga", "conteudo_ac": "Texto prévio"}
    seed("AC", [raw_doc()], [old])
    corpus, processed = cfg["paths"]["corpus_dir"], cfg["paths"]["processed_dir"]
    meta, index = corpus / "ac_metadata.json", corpus / "ac_index.jsonl"
    before_meta, before_index = meta.read_bytes(), index.read_bytes()
    result = update.main(["--types", "AC", "--limit", "1", "--apply"])
    assert result["tipos"]["AC"]["baixados"] == 1
    assert not result["tipos"]["AC"]["erros"]
    assert (corpus / "ac_raw/NEW.pdf").read_bytes().startswith(b"%PDF")
    assert index.read_bytes().startswith(before_index)
    closing = before_meta.rfind(b"]")
    assert meta.read_bytes()[:closing] == before_meta[:closing]
    assert update.load_records(index)[0] == old
    assert update.load_records(meta)[0] == {k: v for k, v in old.items() if k != "conteudo_ac"}
    assert len(update.load_records(meta)) == len(update.load_records(index)) == 2
    assert update.load_records(index)[1]["conteudo_ac"] == "Texto aeronáutico extraído"
    backup = processed / result["backup"]
    assert (backup / meta.name).read_bytes() == before_meta
    assert (backup / index.name).read_bytes() == before_index
    after_meta, after_index = meta.read_bytes(), index.read_bytes()
    client.iter_documents.reset_mock()
    client._request.reset_mock()
    again = update.main(["--types", "AC", "--limit", "1", "--apply"])
    assert again["tipos"]["AC"]["pulados"] == 1
    assert again["tipos"]["AC"]["baixados"] == 0
    assert again["backup"] is None
    assert meta.read_bytes() == after_meta and index.read_bytes() == after_index
    client.iter_documents.assert_not_called()
    client._request.assert_not_called()


def test_dry_run_padrao_nao_cria_arquivos_nem_baixa(env):
    cfg, client, _, seed, extraction = env
    seed("AC", [raw_doc("A"), raw_doc("B")])
    root = cfg["paths"]["corpus_dir"].parent
    before = {str(p.relative_to(root)): p.read_bytes() for p in root.rglob("*") if p.is_file()}
    result = update.main(["--types", "AC", "--limit", "1"])
    assert result["tipos"]["AC"]["planejados"] == 1
    assert result["tipos"]["AC"]["baixados"] == 0
    assert result["registros"][0]["doc_guid"] == "A"
    assert before == {str(p.relative_to(root)): p.read_bytes() for p in root.rglob("*") if p.is_file()}
    client._request.assert_not_called()
    extraction.assert_not_called()


@pytest.mark.parametrize("kind,number,path", [
    ("ELOS", "PS26-001", "elos_raw/PS26-001.pdf"),
    ("EXEMPTION", "12345 A", "exemptions_raw/12345_A.pdf"),
    ("AIR_POLICY", "POL-01", "policies_raw/NEW.pdf"),
])
def test_pastas_nomes_e_campos_dos_tipos_com_pdf(env, kind, number, path):
    cfg, _, _, seed, _ = env
    raw = raw_doc(number=number, **{"drs:elosDate": "2026-12-01",
                                  "drs:elosMake": ["Boeing", "Airbus"],
                                  "drs:airPolicyType": "Policy Memo",
                                  "drs:airPolicyOrderNumber": ["8110.1"]})
    seed(kind, [raw])
    result = update.main(["--types", kind, "--apply"])
    assert not result["tipos"][kind]["erros"]
    assert result["tipos"][kind]["baixados"] == 1
    assert (cfg["paths"]["corpus_dir"] / path).exists()
    meta_name, index_name, field, _, text_field = update.FORMATS[kind]
    meta = update.load_records(cfg["paths"]["corpus_dir"] / meta_name)[0]
    full = update.load_records(cfg["paths"]["corpus_dir"] / index_name)[0]
    assert full == {**meta, text_field: "Texto aeronáutico extraído"}
    assert update.normalize_guid(meta[field]) == "NEW"
    if kind == "ELOS":
        assert meta["make"] == "Boeing | Airbus"
        assert meta["issue_date"] == "12/01/2026"
        assert meta["guid"] == "NEW.0001"
        assert meta["doc_id"] == "pdf-NEW"
        assert meta["applicant"] is None
        assert "applicant" in result["campos_sem_fonte"][0]["campos"]
    if kind == "AIR_POLICY":
        assert meta["policy_type"] == "Policy Memo" and meta["order_number"] == ["8110.1"]


def test_exemption_usa_cache_sem_consultar_api(env):
    cfg, client, _, seed, _ = env
    raw = raw_doc(number="10000")
    seed("EXEMPTION", [raw])
    write_rows(cfg["paths"]["processed_dir"] / "exemptions_all_drs.json", [raw])
    result = update.main(["--types", "EXEMPTION", "--apply"])
    assert result["tipos"]["EXEMPTION"]["baixados"] == 1
    client.iter_documents.assert_not_called()


def test_html_ac_preserva_extensao_e_guids(env):
    cfg, client, _, seed, _ = env
    seed("AC", [raw_doc()])
    client._request.return_value = Mock(content=b"<html>Texto</html>", headers={"Content-Type": "text/html"})
    result = update.main(["--types", "AC", "--apply"])
    assert not result["tipos"]["AC"]["erros"]
    assert (cfg["paths"]["corpus_dir"] / "ac_raw/NEW.html").exists()


def test_colisao_elos_nao_substitui_pdf_de_outro_guid(env):
    cfg, client, _, seed, _ = env
    old = {"guid": "OLD.0001", "finding_number": "PS26-001", "conteudo_elos": "antigo"}
    seed("ELOS", [raw_doc(number="PS26-001")], [old])
    path = cfg["paths"]["corpus_dir"] / "elos_raw/PS26-001.pdf"
    path.parent.mkdir()
    path.write_bytes(b"PDF antigo")
    result = update.main(["--types", "ELOS", "--apply"])
    assert result["tipos"]["ELOS"]["baixados"] == 1
    assert not result["tipos"]["ELOS"]["erros"]
    assert path.read_bytes() == b"PDF antigo"
    new_path = path.with_name("PS26-001_NEW.pdf")
    assert new_path.read_bytes().startswith(b"%PDF")
    for name in ("elos_metadata.json", "elos_index.jsonl"):
        assert update.load_records(cfg["paths"]["corpus_dir"] / name)[-1]["doc_name"] == new_path.name
    client._request.assert_called_once()


@pytest.mark.parametrize("failure", ["network", "content", "extraction"])
def test_erro_nao_acrescenta_metadata_ou_index(env, failure):
    cfg, client, _, seed, extraction = env
    seed("AC", [raw_doc()])
    paths = [cfg["paths"]["corpus_dir"] / name for name in ("ac_metadata.json", "ac_index.jsonl")]
    before = [path.read_bytes() for path in paths]
    if failure == "network":
        client._request.side_effect = RuntimeError("falha de rede simulada")
    elif failure == "content":
        client._request.return_value = Mock(content=b"invalid", headers={})
    else:
        extraction.side_effect = ValueError("Texto vazio após OCR")
    result = update.main(["--types", "AC", "--apply"])
    assert len(result["tipos"]["AC"]["erros"]) == 1
    assert result["tipos"]["AC"]["baixados"] == 0
    assert [path.read_bytes() for path in paths] == before


def test_par_incompleto_repara_somente_metadata_sem_rede(env):
    cfg, client, _, seed, _ = env
    full = {"doc_guid": "NEW", "ac_number": "AC 25-NEW", "conteudo_ac": "existente"}
    seed("AC", [raw_doc()], [full], meta=[])
    index = cfg["paths"]["corpus_dir"] / "ac_index.jsonl"
    before = index.read_bytes()
    result = update.main(["--types", "AC", "--apply"])
    assert not result["tipos"]["AC"]["erros"]
    assert index.read_bytes() == before
    assert update.load_records(index.with_name("ac_metadata.json")) == [{"doc_guid": "NEW", "ac_number": "AC 25-NEW"}]
    client.iter_documents.assert_not_called()
    client._request.assert_not_called()


def test_faltantes_far_conhecidos_nao_consultam_nem_baixam(env):
    _, client, _, seed, _ = env
    seed("FAR", [{"documentGuid": guid} for guid in update.FAR_DESCARTES_CONHECIDOS])
    result = update.main(["--types", "FAR", "--apply"])
    assert result["tipos"]["FAR"]["pulados"] == 3
    assert len(result["descartes_conhecidos"]) == 3
    assert result["tipos"]["FAR"]["baixados"] == 0
    client.iter_documents.assert_not_called()
    client._request.assert_not_called()


@pytest.mark.parametrize("kind,fields", [
    ("SCFINAL", {"drs:scfinalSCInfoText": "Texto normativo SC"}),
    ("FAR", {"drs:sectionNumber": ["Sec. 25.1309"], "drs:farAmendmentNumber": ["25-NEW"],
             "drs:farSectionRule": "Texto normativo FAR", "drs:effectiveDate": "2026-12-01"}),
])
def test_texto_api_sem_pdf_e_derivados_so_reportados(env, kind, fields):
    cfg, client, _, seed, _ = env
    seed(kind, [raw_doc(number="25-NEW", **fields)])
    stale = update.DERIVED[kind]
    for name in stale:
        (cfg["paths"]["corpus_dir"] / name).write_bytes(b"conteudo original\n")
    result = update.main(["--types", kind, "--apply"])
    assert result["tipos"][kind]["baixados"] == 1
    assert set(result["indices_potencialmente_desatualizados"]) == set(stale)
    for name in stale:
        assert (cfg["paths"]["corpus_dir"] / name).read_bytes() == b"conteudo original\n"
    rows = update.load_records(cfg["paths"]["corpus_dir"] / update.FORMATS[kind][1])
    assert rows[0]["rule_text"].startswith("Texto normativo")
    assert "_eff_for_id" not in rows[0]
    client._request.assert_not_called()


@pytest.mark.parametrize("date,followup", [("2020-01-01", False), ("2026-12-01", True)])
def test_nprm_flags_existentes_e_dockets_nao_sao_reescritos(env, date, followup):
    cfg, _, _, seed, _ = env
    old_raw = raw_doc("OLD", "01-01", **{"drs:nprmDocket": "DOCKET", "drs:nprmIssueDate": "2021-01-01"})
    old = update.build_record("NPRM", old_raw, [])
    new = raw_doc("NEW", "02-01", **{"drs:nprmDocket": "DOCKET", "drs:nprmIssueDate": date,
                                        "drs:nprmRegulatoryText": "Novo texto"})
    other = raw_doc("OTHER", "03-01", **{"drs:nprmDocket": "NOVO-DOCKET", "drs:nprmIssueDate": date})
    seed("NPRM", [new, other], [old])
    corpus = cfg["paths"]["corpus_dir"]
    dockets_path = corpus / "nprm_dockets.jsonl"
    write_rows(dockets_path, update.capture_nprm.build_dockets([old]))
    before_dockets = dockets_path.read_bytes()
    before_index = (corpus / "nprm.jsonl").read_bytes()
    result = update.main(["--types", "NPRM", "--apply"])
    assert not result["tipos"]["NPRM"]["erros"]
    assert result["tipos"]["NPRM"]["baixados"] == 2
    rows = update.load_records(corpus / "nprm.jsonl")
    assert rows[0] == old and rows[1]["is_followup"] is followup
    assert (corpus / "nprm.jsonl").read_bytes().startswith(before_index)
    assert dockets_path.read_bytes().startswith(before_dockets)
    assert [row["_id"] for row in update.load_records(dockets_path)] == ["DOCKET", "NOVO-DOCKET"]
    assert any("docket_existente_desatualizado" in warning for warning in result["avisos"])
    assert any("is_followup_calculado" in warning for warning in result["avisos"]) is (not followup)


def test_fallback_ocr_usa_funcao_original_e_configuracao(env, monkeypatch, tmp_path):
    cfg, _, _, _, _ = env
    with patch.object(update.download_ac, "extract_pdf_text", return_value=""), \
         patch.object(update.fix_policies_meta, "ocr_pdf", return_value="OCR inglês") as ocr:
        path = tmp_path / "scan.pdf"
        path.write_bytes(b"%PDF")
        assert REAL_EXTRACT_TEXT(path, cfg) == "OCR inglês"
        ocr.assert_called_once_with(path)
        assert update.fix_policies_meta.POPPLER_PATH == "poppler-test"
        assert update.fix_policies_meta.TESS_CMD == "tesseract-test"


def test_import_dos_helpers_legados_nao_grava_e_nao_exige_chave(monkeypatch):
    monkeypatch.delenv("DRS_API_KEY", raising=False)
    with patch("pathlib.Path.mkdir") as mkdir, patch("logging.FileHandler") as handler:
        for module in (update.download_ac, update.download_elos, update.download_exemptions, update.fix_policies_meta):
            importlib.reload(module)
        mkdir.assert_not_called()
        handler.assert_not_called()


@pytest.mark.parametrize("args", [["--limit", "0"], ["--types", "ERRADO"], ["--apply", "--dry-run"]])
def test_cli_rejeita_argumentos_invalidos(env, args):
    _, client, _, _, _ = env
    with pytest.raises(SystemExit):
        update.main(args)
    client.iter_documents.assert_not_called()


def test_append_jsonl_sem_newline_preserva_bytes_e_backup(tmp_path):
    path = tmp_path / "index.jsonl"
    original = b'{"doc_guid":"A"}'
    path.write_bytes(original)
    backup = tmp_path / "backup"
    update.append_records(path, [{"doc_guid": "B"}], backup)
    assert path.read_bytes().startswith(original + b"\n")
    assert (backup / path.name).read_bytes() == original
    assert len(update.load_records(path)) == 2


def test_append_json_array_invalido_nao_altera_arquivo(tmp_path):
    path = tmp_path / "meta.json"
    path.write_bytes(b'{"objeto":true}')
    before = path.read_bytes()
    with pytest.raises(ValueError):
        update.append_records(path, [{"doc_guid": "B"}], tmp_path / "backup")
    assert path.read_bytes() == before


def test_dois_elos_novos_com_mesmo_nome_nao_reutilizam_pdf(env):
    cfg, client, _, seed, _ = env
    seed("ELOS", [raw_doc("A", "PS-IGUAL"), raw_doc("B", "PS-IGUAL")])
    result = update.main(["--types", "ELOS", "--apply"])
    assert result["tipos"]["ELOS"]["baixados"] == 2
    assert not result["tipos"]["ELOS"]["erros"]
    records = update.load_records(cfg["paths"]["corpus_dir"] / "elos_index.jsonl")
    assert [row["doc_name"] for row in records] == ["PS-IGUAL.pdf", "PS-IGUAL_B.pdf"]
    assert client._request.call_count == 2


def test_par_incompleto_preserva_metadata_existente(env):
    cfg, _, _, seed, _ = env
    meta = {"doc_guid": "NEW", "ac_number": "AC antigo", "status": "Historical"}
    seed("AC", [raw_doc()], meta=[meta])
    path = cfg["paths"]["corpus_dir"] / "ac_metadata.json"
    before = path.read_bytes()
    result = update.main(["--types", "AC", "--apply"])
    assert not result["tipos"]["AC"]["erros"]
    assert path.read_bytes() == before
    assert update.load_records(path.with_name("ac_index.jsonl"))[0] == {
        **meta, "conteudo_ac": "Texto aeronáutico extraído"}
    assert result["avisos"][0]["metadata_existente_preservado"] is True


def test_ocr_original_usa_300_dpi_ingles_sem_ferramentas_reais(tmp_path):
    fake_tesseract, fake_pdf2image = Mock(), Mock()
    image = object()
    fake_pdf2image.convert_from_path.return_value = [image]
    fake_tesseract.image_to_string.return_value = " OCR inglês "
    with patch.dict("sys.modules", {"pytesseract": fake_tesseract, "pdf2image": fake_pdf2image}):
        path = tmp_path / "scan.pdf"
        assert update.fix_policies_meta.ocr_pdf(path) == "OCR inglês"
    fake_pdf2image.convert_from_path.assert_called_once_with(
        str(path), dpi=300, poppler_path=update.fix_policies_meta.POPPLER_PATH)
    fake_tesseract.image_to_string.assert_called_once_with(image, lang="eng")


def test_capturador_nprm_canonico_usa_client_e_limit(monkeypatch):
    client = Mock(spec=DRSClient)
    client.session = Mock()
    client.iter_documents.return_value = iter([raw_doc()])
    monkeypatch.setattr(update.capture_nprm, "DRSClient", Mock(return_value=client))
    assert len(update.capture_nprm.fetch_all(1)) == 1
    client.iter_documents.assert_called_once_with("NPRM", limit=1, filters={
        "drs:status": ["Current", "Historical"], "drs:partNumber": ["Part 25"]})
    client.session.close.assert_called_once()
