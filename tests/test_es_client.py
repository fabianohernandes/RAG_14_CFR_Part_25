import copy
from unittest.mock import Mock
import warnings

import pytest

from src.vectordb import es_client
from utils.config import load_config


def config(**settings):
    return {"elasticsearch": {"url": "https://es.example.test", "user": "usuario-teste",
                               "password": "senha-teste", **settings}}


@pytest.fixture
def mocks(monkeypatch):
    factory, prompt, secret = Mock(), Mock(), Mock()
    monkeypatch.setattr(es_client, "Elasticsearch", factory)
    monkeypatch.setattr("builtins.input", prompt)
    monkeypatch.setattr(es_client, "getpass", secret)
    return factory, prompt, secret


def test_basic_auth_preserva_tls_timeout_sem_api_key_nem_prompt(mocks):
    factory, prompt, secret = mocks
    cfg = config(verify_certs=False, ca_certs="certificados/ca.pem", request_timeout_s=20)
    before = copy.deepcopy(cfg)
    assert es_client.get_client(cfg) is factory.return_value
    factory.assert_called_once_with(hosts=["https://es.example.test"], basic_auth=("usuario-teste", "senha-teste"),
                                    verify_certs=False, ca_certs="certificados/ca.pem", request_timeout=20)
    prompt.assert_not_called()
    secret.assert_not_called()
    assert cfg == before


@pytest.mark.parametrize("user,password,ask_user,ask_password", [
    ("", "", True, True), (None, None, True, True),
    ("  ", "senha-config", True, False),
    ("usuario-config", "", False, True),
])
def test_pede_so_credenciais_ausentes_em_memoria(mocks, capsys, user, password, ask_user, ask_password):
    factory, prompt, secret = mocks
    prompt.return_value = " usuario-terminal "
    secret.return_value = " senha-terminal "
    cfg = config(user=user, password=password)
    before = copy.deepcopy(cfg)
    es_client.get_client(cfg)
    expected = ("usuario-terminal" if ask_user else user,
                " senha-terminal " if ask_password else password)
    factory.assert_called_once_with(hosts=["https://es.example.test"], basic_auth=expected,
                                    verify_certs=True, request_timeout=60)
    assert prompt.call_count == int(ask_user) and secret.call_count == int(ask_password)
    assert cfg == before
    assert capsys.readouterr() == ("", "")


def test_entrada_vazia_pede_novamente_e_preserva_espacos_da_senha(mocks):
    factory, prompt, secret = mocks
    prompt.side_effect = [" ", "usuario"]
    secret.side_effect = ["", " senha "]
    es_client.get_client(config(user="", password=""))
    assert factory.call_args.kwargs["basic_auth"] == ("usuario", " senha ")
    assert prompt.call_count == secret.call_count == 2


def test_getpass_sem_ocultacao_aborta_sem_cliente(mocks):
    factory, _, secret = mocks
    secret.side_effect = lambda _: warnings.warn("Entrada visível indisponível", es_client.GetPassWarning)
    with pytest.raises(RuntimeError, match="senha oculta"):
        es_client.get_client(config(password=""))
    factory.assert_not_called()


def test_interrupcao_nao_constroi_cliente(mocks):
    factory, _, secret = mocks
    secret.side_effect = KeyboardInterrupt()
    with pytest.raises(KeyboardInterrupt):
        es_client.get_client(config(password=""))
    factory.assert_not_called()


def test_config_default_e_variaveis_sem_api_key(tmp_path, monkeypatch):
    env = tmp_path / ".env"
    env.write_text("", encoding="utf-8")
    for name in ("ES_URL", "ES_USER", "ES_PASSWORD"):
        monkeypatch.delenv(name, raising=False)
    cfg = load_config(env_file=env)
    assert cfg["elasticsearch"]["url"] == "https://es-dados-lab.anac.gov.br"
    assert cfg["elasticsearch"]["user"] == cfg["elasticsearch"]["password"] == ""
    assert "api_key" not in cfg["elasticsearch"]
    monkeypatch.setenv("ES_URL", "https://outro.example.test")
    monkeypatch.setenv("ES_USER", "usuario-env")
    monkeypatch.setenv("ES_PASSWORD", "senha-env")
    assert {key: load_config(env_file=env)["elasticsearch"][key] for key in ("url", "user", "password")} == {
        "url": "https://outro.example.test", "user": "usuario-env", "password": "senha-env"}


def test_check_mostra_saida_sem_credenciais_e_sem_rede(mocks, monkeypatch, capsys):
    factory, _, _ = mocks
    cfg = config(indices={"documents": "rag-part25-docs", "chunks": "rag-part25-chunks"})
    monkeypatch.setattr(es_client, "get_config", lambda: cfg)
    factory.return_value.info.return_value = {"cluster_name": "cluster-teste", "version": {"number": "8.15.3"}}
    factory.return_value.inference.get.return_value = {"endpoints": [{"inference_id": "endpoint-teste"}]}
    factory.return_value.indices.exists.side_effect = [True, False]
    es_client.check()
    assert capsys.readouterr().out == (
        "Cluster: cluster-teste | ES 8.15.3\n"
        "semantic_text suportado (>= 8.15): True\n"
        "Inference endpoints: ['endpoint-teste']\n"
        "Indice rag-part25-docs: existe\n"
        "Indice rag-part25-chunks: nao existe\n")
