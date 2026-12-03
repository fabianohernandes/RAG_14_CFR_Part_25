"""Texto completo DRS: rede mockada, corpus temporário e substituição validada."""

import json
import csv
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
from unittest.mock import Mock, call

import pytest

from src.ingestion import completar_texto_drs as complete
from src.ingestion.completar_texto_drs import FederalRegisterClient


BASE = "https://drs.faa.gov/api/drs/data-pull"
RAW_URL = "https://www.federalregister.gov/documents/full_text/text/2019/08/20/2019-17696.txt"


def record(kind="SC", guid="GUID-A"):
    common = {"doc_guid": guid, "_id": guid, "title": "Título preservado",
              "docket": "FAA-2019-0632", "has_text": False,
              "document_url": f"https://drs.faa.gov/browse/excelExternalWindow/{guid}.0001",
              "download_url": f"{BASE}/download/pdf-{guid}"}
    url = "https://www.federalregister.gov/d/2019-17696"
    if kind == "SC":
        return {**common, "sc_number": "25-19-08-SC", "rule_text": url}
    return {**common, "notice_number": "19-08", "regulatory_text": url}


def html(kind="SC", body=None):
    number = "25-19-08-SC" if kind == "SC" else "19-08"
    body = body if body is not None else "Exigências completas e verificáveis da regra. " * 30
    heading = "The Special Conditions" if kind == "SC" else "Regulatory Text"
    return (f"<html><head><style>oculto</style></head><body><h1>{number}</h1>"
            f"<p>FAA-2019-0632; FR Doc. 2019-17696</p><h2>{heading}</h2>"
            f"<p>{body}</p></body></html>").encode("utf-8")


def response(content, mime="text/html; charset=utf-8"):
    return Mock(content=content, headers={"Content-Type": mime})


def metadata(kind="SC"):
    return {"document_number": "2019-17696", "title": record(kind)["title"],
            "docket_ids": ["FAA-2019-0632", "Special Conditions No. 25-19-08-SC"],
            "raw_text_url": RAW_URL}


def metadata_response(doc):
    result = Mock()
    result.json.return_value = doc
    return result


@pytest.fixture
def env(tmp_path, monkeypatch):
    corpus, processed = tmp_path / "corpus", tmp_path / "processed"
    corpus.mkdir()
    cfg = {"paths": {"corpus_dir": corpus, "processed_dir": processed}}
    for kind, (name, _, _) in complete.TYPES.items():
        (corpus / name).write_text(json.dumps(record(kind), ensure_ascii=False) + "\n", encoding="utf-8")
    client = Mock(spec=FederalRegisterClient)
    client.session = Mock()
    client.metadata = metadata()
    client.raw_response = response(html())
    client.get.side_effect = lambda url: metadata_response(client.metadata) if url.endswith(".json") else client.raw_response
    factory = Mock(return_value=client)
    monkeypatch.setattr(complete, "get_config", lambda: cfg)
    monkeypatch.setattr(complete, "FederalRegisterClient", factory)
    return cfg, client, factory


def test_uma_sc_apply_backup_mesma_ordem_contagem_urls_e_campos_preservados(env):
    cfg, client, _ = env
    corpus, processed = cfg["paths"]["corpus_dir"], cfg["paths"]["processed_dir"]
    path = corpus / "sc_sections.jsonl"
    original = [record(), {**record(guid="GUID-B"), "rule_text": "texto original"}, record(guid="GUID-C")]
    before = b"\r\n".join(json.dumps(row, ensure_ascii=False).encode() for row in original) + b"\r\n\r\n"
    path.write_bytes(before)
    nprm_before = (corpus / "nprm.jsonl").read_bytes()
    report = complete.main(["--types", "SC", "--limit", "1", "--apply"])
    summary = report["tipos"]["SC"]
    assert summary["enriquecidos"] == 1 and summary["revisao_manual"] == 0
    assert summary["registros_antes"] == summary["registros_depois"] == 3
    rows = complete.read_jsonl(path.read_bytes())
    assert len(rows) == 3
    assert [r["doc_guid"] for r in rows] == [r["doc_guid"] for r in original]
    assert rows[1:] == original[1:]
    assert rows[0]["rule_text"] == original[0]["rule_text"]
    assert {k: v for k, v in rows[0].items() if k not in complete.NEW_FIELDS} == {
        k: v for k, v in original[0].items() if k not in complete.NEW_FIELDS}
    assert rows[0]["full_text_source"] == "federal_register"
    assert rows[0]["full_text_chars"] == len(rows[0]["full_text"])
    assert rows[0]["has_text"] is True
    assert summary["registros"][0]["trecho_inicial"] == rows[0]["full_text"][:300]
    assert (processed / report["backup"] / path.name).read_bytes() == before
    assert path.read_bytes().endswith(b"\r\n\r\n")
    assert (corpus / "nprm.jsonl").read_bytes() == nprm_before
    assert not (processed / "revisao_manual.json").exists()
    assert client.get.call_args_list == [call(complete.FR_API + "/2019-17696.json"), call(RAW_URL)]
    assert rows[0]["fr_document_number"] == "2019-17696"
    client.raw_response.close.assert_called_once()
    client.session.close.assert_called_once()


def test_default_dry_run_consulta_mas_nao_grava_nada(env):
    cfg, client, _ = env
    root = cfg["paths"]["corpus_dir"].parent
    before = {str(p.relative_to(root)): p.read_bytes() for p in root.rglob("*") if p.is_file()}
    report = complete.main(["--types", "SC", "--limit", "1"])
    assert report["tipos"]["SC"]["enriquecidos"] == 0
    assert report["tipos"]["SC"]["enriquecimentos_planejados"] == 1
    assert before == {str(p.relative_to(root)): p.read_bytes() for p in root.rglob("*") if p.is_file()}
    assert not cfg["paths"]["processed_dir"].exists()
    assert client.get.call_count == 2


def test_segunda_execucao_pula_full_text_valido_sem_download(env):
    cfg, client, _ = env
    first = complete.main(["--types", "SC", "--limit", "1", "--apply"])
    path = cfg["paths"]["corpus_dir"] / "sc_sections.jsonl"
    before = path.read_bytes()
    client.get.reset_mock()
    second = complete.main(["--types", "SC", "--limit", "1", "--apply"])
    assert first["tipos"]["SC"]["enriquecidos"] == 1
    assert second["tipos"]["SC"]["enriquecidos"] == 0
    assert second["tipos"]["SC"]["pulados"] == 1
    assert second["backup"] is None
    assert path.read_bytes() == before
    client.get.assert_not_called()


def test_nprm_federal_register_preserva_regulatory_text(env):
    cfg, client, _ = env
    client.metadata = metadata("NPRM")
    client.raw_response = response(html("NPRM"), "text/plain")
    report = complete.main(["--types", "NPRM", "--limit", "1", "--apply"])
    rows = complete.read_jsonl((cfg["paths"]["corpus_dir"] / "nprm.jsonl").read_bytes())
    assert report["tipos"]["NPRM"]["enriquecidos"] == 1
    assert rows[0]["regulatory_text"] == record("NPRM")["regulatory_text"]
    assert rows[0]["full_text_source"] == "federal_register"
    assert rows[0]["fr_document_number"] == "2019-17696"


@pytest.mark.parametrize("content,mime,reason", [
    (b"<html><script>oculto</script></html>", "text/html", "vazio"),
    (b"<html><p>curto</p></html>", "text/html", "menos de 500"),
    (html().replace(b"25-19-08-SC", b"25-999-SC"), "text/html", "número"),
    (html().replace(b"2019-17696", b"2019-99999"), "text/html", "número FR"),
    (html().replace(b"FAA-2019-0632", b"FAA-2019-9999"), "text/html", "Docket"),
    (b"binario", "application/octet-stream", "não retornou HTML ou texto"),
])
def test_falha_ou_duvida_vai_para_fila_sem_modificar_corpus(env, content, mime, reason):
    cfg, client, _ = env
    path = cfg["paths"]["corpus_dir"] / "sc_sections.jsonl"
    before = path.read_bytes()
    client.raw_response = response(content, mime)
    report = complete.main(["--types", "SC", "--limit", "1", "--apply"])
    assert report["tipos"]["SC"]["enriquecidos"] == 0
    assert report["tipos"]["SC"]["revisao_manual"] == 1
    queue = json.loads((cfg["paths"]["processed_dir"] / "revisao_manual.json").read_text(encoding="utf-8"))
    assert len(queue) == 1
    assert set(queue[0]) == {"tipo", "numero", "guid", "motivo", "url_drs"}
    assert queue[0]["tipo"] == "SC" and queue[0]["numero"] == "25-19-08-SC"
    assert queue[0]["guid"] == "GUID-A" and queue[0]["url_drs"] == record()["document_url"]
    assert reason.lower() in queue[0]["motivo"].lower()
    assert path.read_bytes() == before


def test_html_longo_de_metadados_com_url_na_regra_requer_revisao(env):
    cfg, client, _ = env
    content = ("<h1>FINAL SPECIAL CONDITIONS: 25-19-08-SC</h1>"
               "<p>FAA-2019-0632; FR Doc. 2019-17696</p><h2>SUMMARY:</h2><p>"
               + "Resumo sem conteúdo normativo. " * 30
               + "</p><h2>THE PROPOSED SPECIAL CONDITIONS:</h2>"
               '<a href="https://www.federalregister.gov/d/2019-17696">'
               "https://www.federalregister.gov/d/2019-17696</a><h2>FOOTER:</h2><p>FAA</p>")
    client.raw_response = response(content.encode())
    path = cfg["paths"]["corpus_dir"] / "sc_sections.jsonl"
    before = path.read_bytes()
    report = complete.main(["--types", "SC", "--limit", "1", "--apply"])
    assert "seção normativa" in report["revisao_manual"][0]["motivo"]
    assert path.read_bytes() == before


def test_falha_http_fila_e_dry_run_nao_grava_fila(env):
    cfg, client, _ = env
    client.get.side_effect = RuntimeError("HTTP indisponível")
    report = complete.main(["--types", "SC", "--limit", "1"])
    assert report["revisao_manual"][0]["motivo"] == "HTTP indisponível"
    assert not cfg["paths"]["processed_dir"].exists()


def test_fila_preserva_anteriores_tem_backup_e_nao_duplica_repeticao(env):
    cfg, client, _ = env
    processed = cfg["paths"]["processed_dir"]
    processed.mkdir()
    queue = processed / "revisao_manual.json"
    previous = [{"tipo": "ELOS", "numero": "OUTRO", "guid": "ANTIGO", "motivo": "dúvida", "url_drs": "DRS"}]
    queue.write_text(json.dumps(previous, ensure_ascii=False), encoding="utf-8")
    before = queue.read_bytes()
    client.raw_response = response(b"<html>curto</html>")
    report = complete.main(["--types", "SC", "--limit", "1", "--apply"])
    rows = json.loads(queue.read_text(encoding="utf-8"))
    assert len(rows) == 2 and rows[0] == previous[0]
    assert (processed / report["backup"] / queue.name).read_bytes() == before
    complete.main(["--types", "SC", "--limit", "1", "--apply"])
    assert json.loads(queue.read_text(encoding="utf-8")) == rows


def test_raw_text_url_html_pre_remove_nul_e_preserva_regra(env):
    _, client, _ = env
    raw = html().decode().replace("<body>", "<body><pre>\x00").replace("</body>", "</pre></body>")
    client.raw_response = response(raw.encode(), "text/plain")
    text, number = complete.get_full_text(client, "SC", record())
    assert len(text) >= 500 and "25-19-08-SC" in text
    assert "\x00" not in text and "<html>" not in text
    assert number == "2019-17696"


@pytest.mark.parametrize("damage", ["count", "order", "original_field", "other_record"])
def test_reescrita_rejeita_perda_reordenacao_e_alteracao_de_campos(damage):
    old = [record(), record(guid="GUID-B")]
    text = complete.extract_html_text(html())
    new = {**old[0], "full_text": text, "full_text_source": "federal_register",
           "full_text_chars": len(text), "has_text": True, "fr_document_number": "2019-17696"}
    rows = [new, dict(old[1])]
    if damage == "count":
        rows.pop()
    elif damage == "order":
        rows.reverse()
    elif damage == "original_field":
        rows[0] = {**new, "rule_text": "URL sobrescrita"}
    else:
        rows[1]["title"] = "mudou"
    encode = lambda data: ("\n".join(json.dumps(row) for row in data) + "\n").encode()
    with pytest.raises(ValueError):
        complete.verify_rewrite(encode(old), encode(rows), {0: new})


def test_falha_na_validacao_do_temporario_preserva_original_e_backup(tmp_path):
    path = tmp_path / "sc_sections.jsonl"
    before = b'{"doc_guid":"A"}\n'
    path.write_bytes(before)
    verify = Mock(side_effect=[None, ValueError("temporário divergente")])
    with pytest.raises(ValueError, match="temporário divergente"):
        complete.replace_with_backup(path, before, b'{"doc_guid":"B"}\n', tmp_path / "backup", verify)
    assert path.read_bytes() == before
    assert (tmp_path / "backup" / path.name).read_bytes() == before
    assert not list(tmp_path.glob(".*.tmp"))


def test_arquivo_modificado_concorrentemente_nao_e_substituido(tmp_path):
    path = tmp_path / "sc_sections.jsonl"
    path.write_bytes(b"edicao externa")
    with pytest.raises(ValueError, match="mudou durante"):
        complete.replace_with_backup(path, b"antes", b"depois", tmp_path / "backup", Mock())
    assert path.read_bytes() == b"edicao externa"


@pytest.mark.parametrize("args", [["--types", "AC"], ["--limit", "0"], ["--apply", "--dry-run"]])
def test_argumentos_invalidos_sem_rede(env, args):
    _, client, factory = env
    with pytest.raises(SystemExit):
        complete.main(args)
    factory.assert_not_called()
    client.get.assert_not_called()


def test_nao_consulta_url_original_fora_do_federal_register(env):
    _, client, _ = env
    row = {**record(), "rule_text": "https://example.com/documents/2019-17696"}
    with pytest.raises(ValueError, match="federalregister.gov"):
        complete.get_full_text(client, "SC", row)
    client.get.assert_not_called()


@pytest.mark.parametrize("url,number", [
    ("https://www.federalregister.gov/d/2019-17696", "2019-17696"),
    ("https://federalregister.gov/a/2014-00446", "2014-00446"),
    ("http://www.federalregister.gov/documents/2026/07/01/2026-13280/title", "2026-13280"),
])
def test_numero_fr_extraido_somente_de_url_do_dominio_permitido(url, number):
    assert complete.fr_number_from_url(url) == number


@pytest.mark.parametrize("url", [
    "https://federalregister.gov.example.com/d/2019-17696",
    "https://example.com/d/2019-17696",
    "https://www.federalregister.gov/d/2019-17696/2020-12345",
    "https://www.federalregister.gov/documents/sem-numero",
    "https://user@www.federalregister.gov/d/2019-17696",
])
def test_url_fora_dominio_ou_numero_ambiguo_vai_para_manual(env, url):
    cfg, client, _ = env
    path = cfg["paths"]["corpus_dir"] / "sc_sections.jsonl"
    source = {**record(), "rule_text": url}
    path.write_text(json.dumps(source) + "\n", encoding="utf-8")
    before = path.read_bytes()
    report = complete.main(["--types", "SC", "--limit", "1", "--apply"])
    assert report["tipos"]["SC"]["revisao_manual"] == 1
    assert path.read_bytes() == before
    client.get.assert_not_called()


@pytest.mark.parametrize("changes,reason", [
    ({"title": "Documento diferente"}, "Título"),
    ({"document_number": "2019-99999"}, "diferente do número"),
    ({"docket_ids": ["FAA-2019-9999", "Special Conditions No. 25-19-08-SC"]}, "contradiz"),
    ({"docket_ids": ["FAA-2019-0632", "Special Conditions No. 25-999-SC"]}, "contradiz"),
    ({"docket_ids": []}, "não corresponde"),
    ({"raw_text_url": None}, "raw_text_url ausente"),
    ({"raw_text_url": "https://www.federalregister.gov/d/2019-99999"}, "outro documento"),
    ({"raw_text_url": "https://example.com/2019-17696.txt"}, "federalregister.gov"),
])
def test_metadados_fr_duvidosos_nao_baixam_texto_nem_modificam_corpus(env, changes, reason):
    cfg, client, _ = env
    client.metadata = {**metadata(), **changes}
    path = cfg["paths"]["corpus_dir"] / "sc_sections.jsonl"
    before = path.read_bytes()
    report = complete.main(["--types", "SC", "--limit", "1", "--apply"])
    assert report["tipos"]["SC"]["revisao_manual"] == 1
    assert reason in report["revisao_manual"][0]["motivo"]
    assert path.read_bytes() == before
    client.get.assert_called_once_with(complete.FR_API + "/2019-17696.json")


def test_titulo_normaliza_espacos_pontuacao_e_entidades_html():
    doc = {**metadata(), "title": "Cooktops & Installations; Model 747-8"}
    row = {**record(), "title": "Cooktops &amp; Installations;\nModel 747-8"}
    complete.validate_fr_metadata("SC", row, doc, "2019-17696")


def test_sucesso_remove_somente_pendencia_resolvida_com_backup(env):
    cfg, _, _ = env
    processed = cfg["paths"]["processed_dir"]
    processed.mkdir()
    queue = processed / "revisao_manual.json"
    pending = {"tipo": "SC", "numero": "25-19-08-SC", "guid": "GUID-A",
               "motivo": "Download incompleto", "url_drs": record()["document_url"]}
    other = {"tipo": "ELOS", "numero": "OUTRO", "guid": "OUTRO-GUID",
             "motivo": "Verificar", "url_drs": "DRS"}
    queue.write_text(json.dumps([pending, other]) + "\n", encoding="utf-8")
    before = queue.read_bytes()
    report = complete.main(["--types", "SC", "--limit", "1", "--apply"])
    assert report["tipos"]["SC"]["enriquecidos"] == 1
    assert report["retirados_revisao_manual"] == 1
    assert json.loads(queue.read_text(encoding="utf-8")) == [other]
    assert (processed / report["backup"] / queue.name).read_bytes() == before


def test_falha_gravacao_nao_remove_pendencia_da_fila(env, monkeypatch):
    cfg, _, _ = env
    processed = cfg["paths"]["processed_dir"]
    processed.mkdir()
    queue = processed / "revisao_manual.json"
    queue.write_text(json.dumps([{"tipo": "SC", "guid": "GUID-A", "motivo": "Pendente"}]), encoding="utf-8")
    before = queue.read_bytes()
    path = cfg["paths"]["corpus_dir"] / "sc_sections.jsonl"
    corpus_before = path.read_bytes()
    monkeypatch.setattr(complete, "replace_with_backup", Mock(side_effect=OSError("disco indisponível")))
    with pytest.raises(OSError, match="disco indisponível"):
        complete.main(["--types", "SC", "--limit", "1", "--apply"])
    assert queue.read_bytes() == before
    assert path.read_bytes() == corpus_before


def test_dry_run_nao_remove_pendencia_resolvida(env):
    cfg, _, _ = env
    processed = cfg["paths"]["processed_dir"]
    processed.mkdir()
    queue = processed / "revisao_manual.json"
    queue.write_text(json.dumps([{"tipo": "SC", "guid": "GUID-A", "motivo": "Pendente"}]), encoding="utf-8")
    before = queue.read_bytes()
    complete.main(["--types", "SC", "--limit", "1"])
    assert queue.read_bytes() == before


def test_cliente_fr_bloqueia_redirect_externo_sem_enviar_credencial_drs(monkeypatch):
    session = Mock()
    session.headers = {}
    redirect = Mock(status_code=302, headers={"Location": "https://example.com/2019-17696.txt"})
    session.get.return_value = redirect
    monkeypatch.setattr(complete.requests, "Session", Mock(return_value=session))
    client = FederalRegisterClient({"drs": {"request_delay_s": 0, "timeout_s": 30}})
    with pytest.raises(ValueError, match="federalregister.gov"):
        client.get(complete.FR_API + "/2019-17696.json")
    session.get.assert_called_once_with(complete.FR_API + "/2019-17696.json", timeout=30, allow_redirects=False)
    assert not any("key" in name.lower() for name in session.headers)
    redirect.close.assert_called_once()


@pytest.mark.parametrize("retry_after,expected_waits", [(None, [10, 30]), ("7", [7, 7]), ("0", [2, 2]),
                                                     ("invalido", [10, 30])])
@pytest.mark.parametrize("success", [True, False])
def test_cliente_429_respeita_delay_retry_after_backoff_e_maximo_tres(monkeypatch, retry_after, expected_waits, success):
    session = Mock(headers={})
    monkeypatch.setattr(complete.requests, "Session", Mock(return_value=session))
    clock, waits = [0.0], []

    def sleep(seconds):
        waits.append(seconds)
        clock[0] += seconds

    monkeypatch.setattr(complete.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(complete.time, "sleep", sleep)
    throttled = Mock(status_code=429, headers={"Retry-After": retry_after} if retry_after else {})
    throttled.raise_for_status.side_effect = complete.requests.HTTPError("429 Client Error")
    ok = Mock(status_code=200, headers={})
    session.get.side_effect = [throttled, throttled, ok if success else throttled]
    client = FederalRegisterClient({"federal_register": {"request_delay_s": 2}})
    if success:
        assert client.get(RAW_URL) is ok
        assert throttled.close.call_count == 2
    else:
        with pytest.raises(complete.requests.HTTPError, match="429"):
            client.get(RAW_URL)
        assert throttled.close.call_count == 3
    assert session.get.call_count == 3
    assert waits == expected_waits


def test_retry_after_data_http_e_data_passada():
    future = format_datetime(datetime.now(timezone.utc) + timedelta(seconds=120), usegmt=True)
    assert 118 <= complete.retry_after_seconds(future, 0) <= 120
    assert complete.retry_after_seconds("Wed, 01 Jan 2020 00:00:00 GMT", 0) == 0
    assert complete.retry_after_seconds(None, 2) == 60


def test_cliente_aguarda_dois_segundos_entre_requisicoes_bem_sucedidas(monkeypatch):
    session = Mock(headers={})
    session.get.return_value = Mock(status_code=200, headers={})
    monkeypatch.setattr(complete.requests, "Session", Mock(return_value=session))
    clock = [0.0]
    monkeypatch.setattr(complete.time, "monotonic", lambda: clock[0])
    sleeper = Mock(side_effect=lambda delay: clock.__setitem__(0, clock[0] + delay))
    monkeypatch.setattr(complete.time, "sleep", sleeper)
    client = FederalRegisterClient({"federal_register": {"request_delay_s": 2}})
    client.get(complete.FR_API + "/2019-17696.json")
    client.get(RAW_URL)
    sleeper.assert_called_once_with(2)


def retry_queue(env):
    cfg, _, _ = env
    processed = cfg["paths"]["processed_dir"]
    processed.mkdir()
    pending = {"tipo": "SC", "numero": "25-19-08-SC", "guid": "GUID-A",
               "motivo": "429 Client Error: Too Many Requests", "url_drs": "DRS"}
    protected = [{"tipo": "SC", "guid": "GUID-DIVERGENTE", "motivo": "Título FR diferente"},
                 {"tipo": "NPRM", "guid": "GUID-NPRM", "motivo": "Número FR ausente"}]
    queue = processed / "revisao_manual.json"
    queue.write_text(json.dumps([pending] + protected), encoding="utf-8")
    return queue, pending, protected


def test_reprocessa_somente_429_remove_antes_da_rede_e_preserva_demais(env):
    cfg, client, factory = env
    queue, pending, protected = retry_queue(env)
    before = queue.read_bytes()
    corpus = cfg["paths"]["corpus_dir"]
    path = corpus / "sc_sections.jsonl"
    path.write_text(json.dumps(record(guid="GUID-DIVERGENTE")) + "\n" + json.dumps(record()) + "\n", encoding="utf-8")
    nprm_before = (corpus / "nprm.jsonl").read_bytes()
    original_get = client.get.side_effect

    def get(url):
        assert json.loads(queue.read_text(encoding="utf-8")) == protected
        return original_get(url)

    client.get.side_effect = get
    report = complete.main(["--retry-http-429", "--types", "SC", "--limit", "1", "--apply"])
    assert report["retirados_antes_reprocessamento"] == 1
    assert report["tipos"]["SC"]["selecionados"] == report["tipos"]["SC"]["enriquecidos"] == 1
    assert json.loads(queue.read_text(encoding="utf-8")) == protected
    assert factory.call_args.args[0]["federal_register"]["request_delay_s"] == 2
    assert (cfg["paths"]["processed_dir"] / report["backup"] / queue.name).read_bytes() == before
    assert (corpus / "nprm.jsonl").read_bytes() == nprm_before
    rows = complete.read_jsonl(path.read_bytes())
    assert rows[0] == record(guid="GUID-DIVERGENTE")
    assert rows[1]["full_text"]


def test_retry_dry_run_nao_remove_fila_e_limit_so_conta_429(env):
    cfg, _, _ = env
    queue, pending, protected = retry_queue(env)
    pending_b = {**pending, "guid": "GUID-B"}
    queue.write_text(json.dumps([pending_b] + protected + [pending]), encoding="utf-8")
    path = cfg["paths"]["corpus_dir"] / "sc_sections.jsonl"
    path.write_text(json.dumps(record(guid="GUID-B")) + "\n" + json.dumps(record()) + "\n", encoding="utf-8")
    before = queue.read_bytes()
    report = complete.main(["--types", "SC", "--retry-http-429", "--limit", "1"])
    assert queue.read_bytes() == before
    assert report["tipos"]["SC"]["selecionados"] == 1
    assert report["reprocessamento_http_429"] == [pending_b]


def test_retry_falha_esgotada_retorna_para_fila_sem_alterar_protegidos(env):
    _, client, _ = env
    queue, _, protected = retry_queue(env)
    client.get.side_effect = complete.requests.HTTPError("429 Client Error: Too Many Requests")
    report = complete.main(["--types", "SC", "--retry-http-429", "--apply"])
    items = json.loads(queue.read_text(encoding="utf-8"))
    assert items[:len(protected)] == protected
    assert len(items) == 3 and items[-1]["guid"] == "GUID-A"
    assert "429" in items[-1]["motivo"]
    assert report["tipos"]["SC"]["enriquecidos"] == 0


def test_retry_falha_gravacao_repoe_pendencia_original(env, monkeypatch):
    cfg, _, _ = env
    queue, pending, protected = retry_queue(env)
    replace = complete.replace_with_backup

    def fail_corpus(path, *args):
        if path.name == "sc_sections.jsonl":
            raise OSError("disco indisponível")
        return replace(path, *args)

    monkeypatch.setattr(complete, "replace_with_backup", fail_corpus)
    with pytest.raises(OSError, match="disco"):
        complete.main(["--types", "SC", "--retry-http-429", "--apply"])
    assert json.loads(queue.read_text(encoding="utf-8")) == protected + [pending]
    assert not complete.read_jsonl((cfg["paths"]["corpus_dir"] / "sc_sections.jsonl").read_bytes())[0].get("full_text")


def test_retry_interrupcao_repoe_alvos(env):
    _, client, _ = env
    queue, pending, protected = retry_queue(env)
    client.get.side_effect = KeyboardInterrupt()
    with pytest.raises(KeyboardInterrupt):
        complete.main(["--types", "SC", "--retry-http-429", "--apply"])
    assert json.loads(queue.read_text(encoding="utf-8")) == protected + [pending]


@pytest.mark.parametrize('docket', ['08/22/2019 07:42:50', 'FR Doc No: 2019-17696', 'FR Doc 2019-17696'])
def test_docket_invalido_exige_sc_e_titulo_e_ignora_docket_no_texto(docket):
    row = {**record(), 'docket': docket}
    complete.validate_fr_metadata('SC', row, metadata(), '2019-17696')
    complete.validate_text('SC', row, complete.extract_html_text(html()), '2019-17696')
    with pytest.raises(ValueError, match='corresponde|contradiz'):
        complete.validate_fr_metadata('SC', {**row, 'sc_number': '25-999-SC'}, metadata(), '2019-17696')
    with pytest.raises(ValueError, match='Título'):
        complete.validate_fr_metadata('SC', {**row, 'title': 'Outra regra'}, metadata(), '2019-17696')


@pytest.mark.parametrize('local,official', [
    ('CORRECTION: Título\\npreservado', 'Título preservado'),
    ('Título preservado', 'Special Conditions: Título preservado e texto adicional'),
    ('The Boeing Company (Boeing) Model 777-9', 'The Boeing Company Model 777-9'),
])
def test_normaliza_titulo_e_aceita_local_contido_no_oficial(local, official):
    complete.validate_fr_metadata('SC', {**record(), 'title': local}, {**metadata(), 'title': official}, '2019-17696')


def test_nao_aceita_titulo_fr_truncado_apenas_pelos_metadados():
    with pytest.raises(ValueError, match='Título'):
        complete.validate_fr_metadata('SC', {**record(), 'title': 'Título completo da regra'},
                                      {**metadata(), 'title': 'completo da regra'}, '2019-17696')
    assert not complete.titles_match('The Boeing Company (Airbus)', 'The Boeing Company')


def test_titulo_fr_truncado_confirmado_no_cabecalho_oficial(env):
    _, client, _ = env
    row = {**record(), 'title': 'Conditions: Example Airplane; System Protection'}
    client.metadata = {**metadata(), 'title': 'System Protection'}
    text = ('FR Doc. 2019-17696\n[Docket FAA-2019-0632; Special Conditions No. 25-19-08-SC]\n'
            'Special Conditions: Example Airplane; System Protection\nAGENCY: FAA.\n'
            + 'Texto normativo completo. ' * 40)
    client.raw_response = response(text.encode(), 'text/plain')
    assert complete.get_full_text(client, 'SC', row) == (text.strip(), '2019-17696')
    # Texto esperado no corpo não substitui o cabeçalho do documento.
    client.raw_response = response(text.replace('Special Conditions: Example', 'Other Heading: Example').encode(), 'text/plain')
    with pytest.raises(ValueError, match='cabeçalho'):
        complete.get_full_text(client, 'SC', row)


def test_numero_fr_antigo_baixa_texto_com_id_preservado(env):
    _, client, _ = env
    url = 'https://www.federalregister.gov/documents/2006/07/07/E6-10596/title'
    raw = 'https://www.federalregister.gov/documents/full_text/text/2006/07/07/E6-10596.txt'
    row = {**record('NPRM'), 'regulatory_text': url}
    client.metadata = {**metadata('NPRM'), 'document_number': 'E6-10596', 'raw_text_url': raw}
    client.raw_response = response(html('NPRM').replace(b'2019-17696', b'E6-10596'))
    text, number = complete.get_full_text(client, 'NPRM', row)
    assert number == complete.fr_number_from_url(url) == 'E6-10596'
    assert 'E6-10596' in text


@pytest.mark.parametrize('reverse', [False, True])
def test_nprm_dois_links_baixa_so_nprm_guarda_extensao_sem_concatenar(env, reverse):
    _, client, _ = env
    main_url = record('NPRM')['regulatory_text']
    extension_url = 'https://www.federalregister.gov/d/2019-21060'
    urls = [main_url, extension_url]
    if reverse:
        urls.reverse()
    row = {**record('NPRM'), 'regulatory_text': '\n'.join(urls)}
    main = {**metadata('NPRM'), 'type': 'Proposed Rule', 'action': 'Notice of proposed rulemaking (NPRM).'}
    extension = {**main, 'document_number': '2019-21060', 'title': row['title'] + '; Extension of Comment Period',
                 'action': 'Notice of proposed rulemaking (NPRM); extension of comment period.',
                 'raw_text_url': 'https://www.federalregister.gov/d/2019-21060'}
    client.get.side_effect = lambda url: (metadata_response(extension if '2019-21060' in url else main)
                                         if url.endswith('.json') else client.raw_response)
    related = []
    text, number = complete.get_full_text(client, 'NPRM', row, related)
    assert number == '2019-17696'
    assert text == complete.extract_download(client.raw_response)
    assert related == [{'fr_document_number': '2019-21060', 'relation': 'comment_period_extension', 'url': extension_url}]
    client.get.assert_has_calls([call(complete.FR_API + '/' + complete.fr_number_from_url(url) + '.json') for url in urls]
                               + [call(RAW_URL)])
    assert client.get.call_count == 3
    assert complete.valid_source_fields({**row, 'fr_document_number': number, 'fr_related_documents': related}, 'NPRM')
    assert not complete.valid_source_fields({**row, 'fr_document_number': number}, 'NPRM')
    extension['docket_ids'] = ['FAA-2019-9999']
    with pytest.raises(ValueError, match='corresponde|contradiz'):
        complete.get_full_text(client, 'NPRM', row, [])


def write_false_negative_csv(cfg, rows):
    path = cfg['paths']['processed_dir'] / 'diagnostico_revisao.csv'
    fields = ['tipo', 'numero', 'guid', 'avaliacao', 'url_local', 'titulo_local', 'docket_local',
              'padrao', 'evidencia', 'valor_local', 'valor_fr']
    with path.open('w', encoding='utf-8-sig', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        for kind, row, approved in rows:
            writer.writerow({'tipo': kind, 'numero': row.get('sc_number') or row.get('notice_number'), 'guid': row['doc_guid'],
                'avaliacao': 'provável falso negativo' if approved else 'dúvida real de composição',
                'url_local': row[complete.TYPES[kind][1]], 'titulo_local': row['title'], 'docket_local': row['docket'],
                'padrao': 'Múltiplos links: SC e correção', 'evidencia': 'Correção substitui seção normativa',
                'valor_local': '', 'valor_fr': ''})


def test_apply_so_aprovados_preserva_excluidos_exporta_csv_motivos_e_backup(env):
    cfg, client, _ = env
    processed, corpus = cfg['paths']['processed_dir'], cfg['paths']['corpus_dir']
    processed.mkdir()
    approved, excluded = record(), record(guid='GUID-B')
    path = corpus / 'sc_sections.jsonl'
    path.write_text(json.dumps(excluded) + '\n' + json.dumps(approved) + '\n', encoding='utf-8')
    queue = processed / 'revisao_manual.json'
    original = [{'tipo': 'SC', 'numero': row['sc_number'], 'guid': row['doc_guid'], 'motivo': 'Anterior',
                 'url_drs': row['document_url']} for row in [excluded, approved]]
    queue.write_text(json.dumps(original), encoding='utf-8')
    write_false_negative_csv(cfg, [('SC', excluded, False), ('SC', approved, True)])
    nprm_before = (corpus / 'nprm.jsonl').read_bytes()
    before = queue.read_bytes()
    dry = complete.main(['--types', 'SC', '--false-negatives', '--limit', '1', '--export-review'])
    assert dry['tipos']['SC']['enriquecimentos_planejados'] == 1
    assert queue.read_bytes() == before and not (processed / 'revisao_manual.csv').exists()
    client.get.reset_mock()
    report = complete.main(['--types', 'SC', '--false-negatives', '--apply', '--export-review'])
    assert report['tipos']['SC']['enriquecidos'] == 1
    assert client.get.call_count == 2
    final = complete.read_jsonl(path.read_bytes())
    assert final[0] == excluded and final[1]['full_text']
    assert (corpus / 'nprm.jsonl').read_bytes() == nprm_before
    remaining = json.loads(queue.read_text(encoding='utf-8'))
    assert len(remaining) == 1 and remaining[0]['guid'] == 'GUID-B'
    assert 'substitui seção normativa' in remaining[0]['motivo']
    with (processed / 'revisao_manual.csv').open(encoding='utf-8-sig', newline='') as stream:
        exported = list(csv.DictReader(stream))
    assert len(exported) == 1 and exported[0]['link_drs'] == excluded['document_url']
    assert list(exported[0]) == ['tipo', 'numero', 'motivo', 'link_drs', 'links_fr']
    assert (processed / report['backup'] / 'revisao_manual.json').read_bytes() == before
    assert (processed / report['backup'] / 'motivos_revisao' / 'revisao_manual.json').exists()
    again = complete.main(['--types', 'SC', '--false-negatives', '--apply'])
    assert again['tipos']['SC']['selecionados'] == 0


def test_selecao_rejeita_diagnostico_desatualizado(env):
    cfg, client, _ = env
    cfg['paths']['processed_dir'].mkdir()
    queue = cfg['paths']['processed_dir'] / 'revisao_manual.json'
    queue.write_text(json.dumps([{'tipo': 'SC', 'guid': 'GUID-A'}]), encoding='utf-8')
    write_false_negative_csv(cfg, [('SC', {**record(), 'title': 'Título antigo'}, True)])
    with pytest.raises(ValueError, match='desatualizado'):
        complete.main(['--types', 'SC', '--false-negatives', '--apply'])
    client.get.assert_not_called()


def test_falha_reprocessada_atualiza_motivo_sem_duplicar_guid(env):
    cfg, client, _ = env
    cfg['paths']['processed_dir'].mkdir()
    queue = cfg['paths']['processed_dir'] / 'revisao_manual.json'
    queue.write_text(json.dumps([{'tipo': 'SC', 'guid': 'GUID-A', 'motivo': 'Antigo'}]), encoding='utf-8')
    client.get.side_effect = RuntimeError('Novo motivo')
    complete.main(['--types', 'SC', '--apply'])
    items = json.loads(queue.read_text(encoding='utf-8'))
    assert len(items) == 1 and items[0]['motivo'] == 'Novo motivo'
