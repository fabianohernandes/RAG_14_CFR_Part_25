from pathlib import Path

from utils.config import ROOT, load_config


def test_config_carrega_e_resolve_paths():
    cfg = load_config()
    for key in ("drs", "elasticsearch", "llm", "paths", "chunking", "retrieval"):
        assert key in cfg
    assert all(isinstance(p, Path) and p.is_absolute() for p in cfg["paths"].values())
    assert cfg["paths"]["corpus_dir"] == (ROOT / "data/part25").resolve()


def test_expansao_env(monkeypatch, tmp_path):
    monkeypatch.setenv("DRS_API_KEY", "abc123")
    monkeypatch.delenv("ES_INFERENCE_ID", raising=False)
    cfg = load_config(env_file=tmp_path / "inexistente.env")
    assert cfg["drs"]["api_key"] == "abc123"
    assert cfg["embeddings"]["inference_id"] == ".elser-2-elasticsearch"
    assert cfg["elasticsearch"]["index"] == "pda_rag_part25"
    assert "indices" not in cfg["elasticsearch"]


def test_doctypes_drs_oficiais():
    dt = load_config()["drs"]["doctypes"]
    assert dt["sc_final"] == "SCFINAL" and dt["exemption"] == "EXEMPTION"
