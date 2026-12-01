"""Testes do cliente DRS sem requisições de rede."""

from unittest.mock import Mock, call, patch

import pytest
import requests

from src.ingestion.drs_client import DRSClient, main


BASE_URL = "https://drs.faa.gov/api/drs/data-pull"


@pytest.fixture
def cfg():
    return {"drs": {
        "base_url": BASE_URL,
        "api_key": "chave-de-teste",
        "auth_header": "x-api-key",
        "request_delay_s": 0,
        "max_retries": 2,
        "timeout_s": 90,
    }}


@pytest.fixture
def client(cfg):
    with patch("src.ingestion.drs_client.requests.Session") as session_class:
        session_class.return_value.headers = {}
        yield DRSClient(cfg)


def response(payload=None, status=200, content=b"%PDF-1.7\n"):
    result = Mock(spec=requests.Response)
    result.status_code = status
    result.content = content
    result.json.return_value = payload
    if status >= 400:
        result.raise_for_status.side_effect = requests.HTTPError(
            f"HTTP {status}", response=result,
        )
    return result


def page(documents, has_more=False):
    return response({"documents": documents,
                     "summary": {"hasMoreItems": has_more}})


def test_limit_um(client):
    doc = {"drs:documentNumber": "AC 25-1"}
    client.session.request.return_value = page([doc, {"id": 2}], True)
    assert list(client.iter_documents("AC", limit=1)) == [doc]
    client.session.request.assert_called_once_with(
        "GET", f"{BASE_URL}/AC", params={"offset": 0}, timeout=90,
    )


def test_config_e_headers(cfg):
    with patch("src.ingestion.drs_client.get_config", return_value=cfg) as get_cfg:
        with patch("src.ingestion.drs_client.requests.Session") as session_class:
            session_class.return_value.headers = {}
            client = DRSClient()
    get_cfg.assert_called_once_with()
    assert client.session.headers == {
        "x-api-key": "chave-de-teste", "Accept": "*/*",
        "User-Agent": "RAG_14_CFR_Part_25",
    }


def test_paginacao(client):
    docs = [{"id": 1}, {"id": 2}, {"id": 3}]
    client.session.request.side_effect = [page(docs[:2], True), page(docs[2:])]
    assert list(client.iter_documents("AC")) == docs
    assert client.session.request.call_args_list == [
        call("GET", f"{BASE_URL}/AC", params={"offset": 0}, timeout=90),
        call("GET", f"{BASE_URL}/AC", params={"offset": 2}, timeout=90),
    ]


def test_limit_entre_paginas(client):
    client.session.request.side_effect = [
        page([{"id": 1}], True), page([{"id": 2}, {"id": 3}], True),
    ]
    assert list(client.iter_documents("AC", limit=2)) == [{"id": 1}, {"id": 2}]
    assert client.session.request.call_count == 2


def test_limit_zero(client):
    assert list(client.iter_documents("AC", limit=0)) == []
    client.session.request.assert_not_called()


def test_limit_negativo(client):
    with pytest.raises(ValueError, match="limit"):
        list(client.iter_documents("AC", limit=-1))
    client.session.request.assert_not_called()


@pytest.mark.parametrize("filters", [{"drs:partNumber": ["25"]}, {}])
def test_filtered_usa_post(client, filters):
    client.session.request.return_value = page([])
    assert client.list_page("AC", offset=7, filters=filters)["documents"] == []
    client.session.request.assert_called_once_with(
        "POST", f"{BASE_URL}/AC/filtered", timeout=90,
        json={"offset": 7, "documentFilters": filters},
    )


def test_pagina_vazia_interrompe(client):
    client.session.request.return_value = page([], True)
    assert list(client.iter_documents("AC")) == []
    client.session.request.assert_called_once()


@pytest.mark.parametrize(("doc", "expected"), [
    ({"mainDocumentDownloadURL": "https://drs.faa.gov/download/abc?x=1#pdf"}, "abc"),
    ({"mainDocumentDownloadURL": "https://drs.faa.gov/download/abc/"}, "abc"),
    ({"mainDocumentDownloadURL": "https://drs.faa.gov/"}, None),
    ({"mainDocumentDownloadURL": None}, None),
    ({}, None),
])
def test_file_id(doc, expected):
    assert DRSClient.file_id(doc) == expected


def test_download_pdf_e_pula_existente(client, tmp_path):
    doc = {"mainDocumentDownloadURL": "https://drs.faa.gov/download/abc"}
    client.session.request.return_value = response()
    dest_dir = tmp_path / "downloads"
    path = client.download(doc, dest_dir)
    assert path == dest_dir / "abc.pdf"
    assert path.read_bytes() == b"%PDF-1.7\n"
    assert client.download(doc, dest_dir) == path
    client.session.request.assert_called_once_with(
        "GET", f"{BASE_URL}/download/abc", timeout=90,
    )


def test_download_rejeita_nao_pdf(client, tmp_path):
    client.session.request.return_value = response(content=b"<html>Erro</html>")
    with pytest.raises(ValueError, match="não é PDF"):
        client.download({"mainDocumentDownloadURL": "/download/abc"}, tmp_path)
    assert not (tmp_path / "abc.pdf").exists()


def test_download_sem_url(client, tmp_path):
    with pytest.raises(ValueError, match="mainDocumentDownloadURL"):
        client.download({}, tmp_path)
    client.session.request.assert_not_called()


def test_403_sem_retry(client):
    client.session.request.return_value = response(status=403)
    with patch("src.ingestion.drs_client.time.sleep") as sleep:
        with pytest.raises(requests.HTTPError, match="DRS_API_KEY inválida ou ausente"):
            client.list_page("AC")
    client.session.request.assert_called_once()
    sleep.assert_not_called()


@pytest.mark.parametrize("failure", [429, 500, 503, "timeout"])
def test_retry_backoff_exponencial(client, failure):
    failures = [requests.Timeout(), requests.Timeout()] if failure == "timeout" else [
        response(status=failure), response(status=failure),
    ]
    client.session.request.side_effect = failures + [page([])]
    with patch("src.ingestion.drs_client.time.sleep") as sleep:
        assert client.list_page("AC")["documents"] == []
    assert client.session.request.call_count == 3
    assert sleep.call_args_list == [call(1), call(2)]


@pytest.mark.parametrize("failure", [429, 500, "timeout"])
def test_esgota_retries(client, failure):
    client.session.request.side_effect = [requests.Timeout()] * 3 if failure == "timeout" else [
        response(status=failure) for _ in range(3)
    ]
    error = requests.Timeout if failure == "timeout" else requests.HTTPError
    with patch("src.ingestion.drs_client.time.sleep"):
        with pytest.raises(error):
            client.list_page("AC")
    assert client.session.request.call_count == 3


def test_404_sem_retry(client):
    client.session.request.return_value = response(status=404)
    with pytest.raises(requests.HTTPError):
        client.list_page("AC")
    client.session.request.assert_called_once()


def test_delay_entre_requisicoes(client):
    client.request_delay_s = 0.5
    client.session.request.return_value = page([])
    with patch("src.ingestion.drs_client.time.monotonic", return_value=100):
        with patch("src.ingestion.drs_client.time.sleep") as sleep:
            client.list_page("AC")
            client.list_page("AC")
    sleep.assert_called_once_with(0.5)


def test_cli_smoke_com_um_item(cfg, tmp_path, capsys):
    cfg["paths"] = {"processed_dir": tmp_path}
    doc = {"drs:documentNumber": "AC 25-1", "drs:title": "Título AC",
           "mainDocumentDownloadURL": "/download/abc"}
    with patch("src.ingestion.drs_client.get_config", return_value=cfg):
        with patch("src.ingestion.drs_client.requests.Session") as session_class:
            session = session_class.return_value
            session.request.side_effect = [page([doc]), response()]
            with patch("sys.argv", ["drs_client", "--doctype", "AC", "--limit", "1",
                                    "--download", "--filter", "drs:partNumber=25"]):
                main()
    assert "AC 25-1 | Título AC | abc" in capsys.readouterr().out
    assert (tmp_path / "drs_smoke" / "abc.pdf").read_bytes().startswith(b"%PDF")
    assert session.request.call_args_list[0] == call(
        "POST", f"{BASE_URL}/AC/filtered", timeout=90,
        json={"offset": 0, "documentFilters": {"drs:partNumber": ["25"]}},
    )
    session.close.assert_called_once()
