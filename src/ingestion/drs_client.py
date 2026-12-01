"""Cliente da API oficial DRS/FAA e CLI para smoke test."""

from __future__ import annotations

import argparse
import logging
import time
from pathlib import Path
from typing import Iterator
from urllib.parse import urlsplit

import requests

from utils.config import get_config


logger = logging.getLogger(__name__)


class DRSClient:
    """Usa a configuração completa ou somente a seção ``drs``.

    ``max_retries`` conta tentativas adicionais à requisição inicial.
    """

    def __init__(self, cfg: dict | None = None):
        cfg = get_config() if cfg is None else cfg
        drs = cfg.get("drs", cfg)
        self.base_url = drs["base_url"].rstrip("/")
        self.request_delay_s = drs["request_delay_s"]
        self.max_retries = drs["max_retries"]
        self.timeout_s = drs["timeout_s"]
        self.session = requests.Session()
        self.session.headers.update({
            drs["auth_header"]: drs["api_key"] or "",
            "Accept": "*/*",
            "User-Agent": "RAG_14_CFR_Part_25",
        })
        self._next_request_at = 0.0

    def _request(self, method: str, path: str, **kwargs) -> requests.Response:
        backoff_s = 0.0
        for attempt in range(self.max_retries + 1):
            delay = max(self._next_request_at - time.monotonic(), backoff_s)
            if delay > 0:
                time.sleep(delay)
            try:
                response = self.session.request(
                    method, f"{self.base_url}/{path}",
                    timeout=self.timeout_s, **kwargs,
                )
            except requests.Timeout:
                if attempt == self.max_retries:
                    raise
                logger.warning("Timeout DRS; repetindo requisição (%d/%d)",
                               attempt + 1, self.max_retries)
            else:
                if response.status_code == 403:
                    response.close()
                    raise requests.HTTPError(
                        "DRS_API_KEY inválida ou ausente", response=response,
                    )
                retryable = (response.status_code == 429
                             or 500 <= response.status_code < 600)
                if not retryable or attempt == self.max_retries:
                    response.raise_for_status()
                    return response
                logger.warning("HTTP %d DRS; repetindo requisição (%d/%d)",
                               response.status_code, attempt + 1, self.max_retries)
                response.close()
            finally:
                self._next_request_at = time.monotonic() + self.request_delay_s
            backoff_s = 2 ** attempt

    def list_page(self, doctype: str, offset: int = 0,
                  filters: dict | None = None) -> dict:
        if filters is None:
            response = self._request("GET", doctype, params={"offset": offset})
        else:
            response = self._request(
                "POST", f"{doctype}/filtered",
                json={"offset": offset, "documentFilters": filters},
            )
        return response.json()

    def iter_documents(self, doctype: str, filters: dict | None = None,
                       limit: int | None = None) -> Iterator[dict]:
        if limit is not None and limit < 0:
            raise ValueError("limit deve ser maior ou igual a zero")
        offset = 0
        yielded = 0
        while limit is None or yielded < limit:
            page = self.list_page(doctype, offset=offset, filters=filters)
            documents = page["documents"]
            for doc in documents:
                yield doc
                yielded += 1
                if limit is not None and yielded >= limit:
                    return
            offset += len(documents)
            if not documents or not page["summary"]["hasMoreItems"]:
                return

    @staticmethod
    def file_id(doc: dict) -> str | None:
        url = doc.get("mainDocumentDownloadURL")
        if not url:
            return None
        path = urlsplit(url).path.rstrip("/")
        return path.rsplit("/", 1)[-1] or None

    def download(self, doc: dict, dest_dir: str | Path) -> Path:
        file_id = self.file_id(doc)
        if not file_id:
            raise ValueError("Documento sem mainDocumentDownloadURL válido")
        dest = Path(dest_dir) / f"{file_id}.pdf"
        if dest.exists():
            logger.info("Arquivo já existe: %s", dest)
            return dest
        content = self._request("GET", f"download/{file_id}").content
        if not content.startswith(b"%PDF"):
            raise ValueError(f"Download DRS não é PDF: {file_id}")
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(content)
        logger.info("PDF salvo: %s", dest)
        return dest


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--doctype", default="AC")
    parser.add_argument("--limit", type=int, default=1)
    parser.add_argument("--download", action="store_true")
    parser.add_argument("--filter", action="append", default=[], metavar="CAMPO=VALOR")
    args = parser.parse_args()
    if args.limit < 1:
        parser.error("--limit deve ser maior que zero")
    filters = {}
    for expression in args.filter:
        key, separator, value = expression.partition("=")
        if not separator or not key or not value:
            parser.error("--filter deve ter o formato CAMPO=VALOR")
        filters.setdefault(key, []).append(value)

    logging.basicConfig(level=logging.INFO)
    cfg = get_config()
    client = DRSClient(cfg)
    try:
        for doc in client.iter_documents(args.doctype, filters=filters or None,
                                         limit=args.limit):
            print(f"{doc.get('drs:documentNumber', '')} | "
                  f"{doc.get('drs:title', doc.get('title', ''))} | "
                  f"{client.file_id(doc)}")
            if args.download:
                client.download(doc, cfg["paths"]["processed_dir"] / "drs_smoke")
    finally:
        client.session.close()


if __name__ == "__main__":
    main()
