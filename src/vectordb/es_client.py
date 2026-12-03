"""Cliente Elasticsearch (cluster lab-anac).

Teste de conexao:
    python -m src.vectordb.es_client
"""
from __future__ import annotations

from getpass import GetPassWarning, getpass
import warnings

from elasticsearch import Elasticsearch

from utils.config import get_config, require


def get_client(cfg: dict | None = None) -> Elasticsearch:
    cfg = cfg or get_config()
    es = cfg["elasticsearch"]
    user = (es.get("user") or "").strip()
    while not user:
        user = input("Usuário Elasticsearch: ").strip()
    password = es.get("password") or ""
    while not password:
        # getpass não deve recorrer a entrada visível quando não há terminal.
        with warnings.catch_warnings():
            warnings.simplefilter("error", GetPassWarning)
            try:
                password = getpass("Senha Elasticsearch: ")
            except GetPassWarning:
                raise RuntimeError("Execute em um terminal com entrada de senha oculta.") from None
    kwargs = dict(
        hosts=[require(cfg, "elasticsearch.url")],
        basic_auth=(user, password),
        verify_certs=es.get("verify_certs", True),
        request_timeout=es.get("request_timeout_s", 60),
    )
    if es.get("ca_certs"):
        kwargs["ca_certs"] = es["ca_certs"]
    return Elasticsearch(**kwargs)


def check() -> None:
    cfg = get_config()
    client = get_client(cfg)
    info = client.info()
    ver = info["version"]["number"]
    major, minor = (int(x) for x in ver.split(".")[:2])
    print(f"Cluster: {info['cluster_name']} | ES {ver}")
    print(f"semantic_text suportado (>= 8.15): {(major, minor) >= (8, 15)}")
    try:
        eps = client.inference.get(inference_id="_all")
        ids = [e["inference_id"] for e in eps.get("endpoints", [])]
        print(f"Inference endpoints: {ids or 'nenhum'}")
    except Exception as exc:  # sem permissao ou versao antiga
        print(f"Inference endpoints: indisponivel ({type(exc).__name__})")
    for name in cfg["elasticsearch"]["indices"].values():
        print(f"Indice {name}: {'existe' if client.indices.exists(index=name) else 'nao existe'}")


if __name__ == "__main__":
    check()
