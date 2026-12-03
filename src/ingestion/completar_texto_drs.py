"""Obtém texto SC/NPRM pela API do Federal Register, preservando campos originais.

python -m src.ingestion.completar_texto_drs --types SC --limit 1 --apply
python -m src.ingestion.completar_texto_drs --types SC,NPRM --limit 1

O padrão é dry-run, inclusive para a fila de revisão manual. Apenas URLs do
Federal Register são aceitas. Falha ou dúvida não altera o registro do corpus.
"""

from __future__ import annotations

import argparse
import csv
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from html import unescape
import json
import io
from pathlib import Path
import re
import shutil
import time
import unicodedata
from urllib.parse import urljoin, urlsplit
from uuid import uuid4

from bs4 import BeautifulSoup
import requests

from src.ingestion.download_ac import extract_html_text
from utils.config import get_config


TYPES = {
    "SC": ("sc_sections.jsonl", "rule_text", "sc_number"),
    "NPRM": ("nprm.jsonl", "regulatory_text", "notice_number"),
}
NEW_FIELDS = {"full_text", "full_text_source", "full_text_chars", "has_text", "fr_document_number",
              "fr_related_documents", "full_text_corrections", "correction_supersedes_rule",
              "docket_fr", "docket_divergence"}
MIN_CHARS = 500
FR_API = "https://www.federalregister.gov/api/v1/documents"
SC_FR_OVERRIDES = {"25-607-SC": "2016-01581", "25-770-SC": "2020-13760"}
DIVERGENT_SC_DOCKETS = {"25-602-SC", "25-677-SC", "25-702-SC"}


def fr_urls(value: str) -> list[str]:
    return re.findall(r"https?://[^\s<>]+", value.replace("\\n", " ").replace("\\r", " "))


def check_fr_url(url: str, https_only: bool = False) -> None:
    parsed = urlsplit(url)
    host = (parsed.hostname or "").lower()
    if (parsed.scheme not in (("https",) if https_only else ("http", "https"))
            or not (host == "federalregister.gov" or host.endswith(".federalregister.gov"))
            or parsed.username is not None or parsed.password is not None
            or parsed.port not in (None, 443)):
        raise ValueError("URL não pertence ao domínio federalregister.gov permitido")


def fr_number_from_url(url: str) -> str:
    if re.findall(r"https?://[^\s<>]+", url) != [url.strip()]:
        raise ValueError("Número FR ausente ou ambíguo na URL")
    check_fr_url(url)
    numbers = set(re.findall(r"(?<![A-Z0-9])(?:C\d+-)?(?:\d{4}|[A-Z]\d|\d{2})-\d{3,6}(?!\d)",
                             urlsplit(url).path, re.I))
    if len(numbers) != 1:
        raise ValueError("Número FR ausente ou ambíguo na URL")
    return numbers.pop()


def source_references(kind: str, row: dict) -> list[tuple[str, str]]:
    value = row[TYPES[kind][1]]
    urls = fr_urls(value)
    if not urls or (kind == "SC" and len(urls) != 1) or len(urls) > 2:
        raise ValueError("Múltiplos links de SC/correção ou origem ambígua; requer revisão")
    references = [(fr_number_from_url(url), url) for url in urls]
    if len(set(number for number, _ in references)) != len(references):
        raise ValueError("Links FR duplicados/ambíguos")
    return references


class FederalRegisterClient:
    """Sessão pública separada: nenhuma credencial DRS é enviada ao FR."""

    def __init__(self, cfg: dict):
        settings = cfg.get("federal_register", cfg.get("drs", {}))
        self.timeout = settings.get("timeout_s", 60)
        self.delay = settings.get("request_delay_s", 0.5)
        self.session = requests.Session()
        self.session.headers.update({"User-Agent": "RAG_14_CFR_Part_25"})
        self._next_request_at = 0.0

    def get(self, url: str):
        for _ in range(6):
            check_fr_url(url, https_only=True)
            for attempt in range(3):
                delay = self._next_request_at - time.monotonic()
                if delay > 0:
                    time.sleep(delay)
                try:
                    response = self.session.get(url, timeout=self.timeout, allow_redirects=False)
                finally:
                    self._next_request_at = time.monotonic() + self.delay
                if response.status_code != 429 or attempt == 2:
                    break
                wait = retry_after_seconds(response.headers.get("Retry-After"), attempt)
                response.close()
                self._next_request_at = max(self._next_request_at, time.monotonic() + wait)
                print(f"FR: HTTP 429; aguardando {max(wait, self.delay):g} s "
                      f"antes da tentativa {attempt + 2}/3 | {url}", flush=True)
            if response.status_code in (301, 302, 303, 307, 308):
                location = response.headers.get("Location")
                response.close()
                if not location:
                    raise ValueError("Redirecionamento FR sem destino")
                url = urljoin(url, location)
                continue
            try:
                response.raise_for_status()
            except Exception:
                response.close()
                raise
            return response
        raise ValueError("Excesso de redirecionamentos do Federal Register")


def retry_after_seconds(value: str | None, attempt: int) -> float:
    if value:
        try:
            return max(0.0, float(int(value)))
        except ValueError:
            try:
                date = parsedate_to_datetime(value)
                if date.tzinfo is None:
                    date = date.replace(tzinfo=timezone.utc)
                return max(0.0, (date - datetime.now(timezone.utc)).total_seconds())
            except (TypeError, ValueError, OverflowError):
                pass
    return (10, 30, 60)[min(attempt, 2)]


def read_jsonl(content: bytes) -> list[dict]:
    rows = [json.loads(line) for line in content.decode("utf-8-sig").splitlines() if line.strip()]
    if any(not isinstance(row, dict) for row in rows):
        raise ValueError("JSONL contém valor que não é um registro")
    return rows


def normalized(value: str) -> str:
    text = unicodedata.normalize("NFKC", value).upper()
    text = text.translate(str.maketrans({"–": "-", "—": "-", "‐": "-", "‑": "-", "\xad": ""}))
    return re.sub(r"\s*-\s*", "-", re.sub(r"\s+", " ", text)).strip()


def contains_identifier(text: str, identifier: str) -> bool:
    return bool(re.search(r"(?<![A-Z0-9])" + re.escape(normalized(identifier))
                          + r"(?![A-Z0-9])", normalized(text)))


def docket_id(row: dict) -> str | None:
    docket = row.get("docket")
    if not isinstance(docket, str) or not docket.strip():
        return None
    if (re.fullmatch(r"\s*\d{2}/\d{2}/\d{4}\s+\d{2}:\d{2}:\d{2}\s*", docket)
            or re.match(r"\s*FR\s+Doc\b", docket, re.I)):
        return None
    match = re.search(r"FAA-\d{4}-\d+", docket, flags=re.I)
    return match.group() if match else docket.strip()


def title_key(title: str) -> str:
    title = re.sub(r"^\s*CORRECTION\s*:\s*", "", unescape(title), flags=re.I)
    title = title.replace("\\n", " ").replace("\\r", " ")
    # Alias empresarial redundante: "The Boeing Company (Boeing)".
    def company_alias(match):
        company, alias = match.group(1), match.group(2)
        return company if re.search(r"\b" + re.escape(alias) + r"\b", company, re.I) else match.group()
    title = re.sub(r"\b([\w ]+\bCompany)\s*\((\w+)\)", company_alias, title, flags=re.I)
    return re.sub(r"[^\w]+", " ", normalized(title)).strip()


def titles_match(local: str, official: str) -> bool:
    local_key, official_key = title_key(local), title_key(official)
    return bool(local_key and official_key and f" {local_key} " in f" {official_key} ")


def validate_fr_metadata(kind: str, row: dict, doc: dict, number: str,
                         *, check_title: bool = True, official_heading: str = "") -> None:
    if not isinstance(doc, dict) or doc.get("document_number") != number:
        raise ValueError("Documento FR retornado diferente do número solicitado")
    title, expected = doc.get("title"), row.get("title")
    if check_title and (not isinstance(title, str) or not isinstance(expected, str) or not title.strip()
            or not (titles_match(expected, title) or titles_match(expected, official_heading))):
        raise ValueError("Título FR diferente do registro; identidade duvidosa")
    ids = doc.get("docket_ids") or []
    if not isinstance(ids, list) or any(not isinstance(value, str) for value in ids):
        raise ValueError("docket_ids do FR inválido")
    identifiers = "\n".join(ids)
    sc = row.get("sc_number") if kind == "SC" else None
    docket = docket_id(row)
    sc_matches = isinstance(sc, str) and contains_identifier(identifiers, sc)
    docket_matches = bool(docket) and contains_identifier(identifiers, docket)
    if not (sc_matches or docket_matches):
        raise ValueError("Número SC/docket do FR não corresponde ao registro")
    if kind == "SC" and docket is None and not sc_matches:
        raise ValueError("Docket local inválido: número SC do FR precisa corresponder")
    # Uma correspondência não deve encobrir outro identificador contraditório.
    if docket and re.search(r"FAA-\d{4}-\d+", normalized(identifiers)) and not docket_matches:
        raise ValueError("Docket FR contradiz o registro")
    if sc and re.search(r"\b25-\d+(?:-\d+)?[A-Z]?-SC\b", normalized(identifiers)) and not sc_matches:
        raise ValueError("Número SC do FR contradiz o registro")


def validate_text(kind: str, row: dict, text: str, number: str) -> None:
    if not text.strip():
        raise ValueError("Download com texto vazio")
    if len(text) < MIN_CHARS:
        raise ValueError(f"Texto com menos de {MIN_CHARS} caracteres ({len(text)})")
    if not contains_identifier(text, number):
        raise ValueError("Número FR não encontrado no texto baixado")
    sc = row.get("sc_number") if kind == "SC" else None
    docket = docket_id(row)
    if not ((isinstance(sc, str) and contains_identifier(text, sc))
            or (docket and contains_identifier(text, docket))):
        raise ValueError("Texto baixado não confirma número SC/docket esperado")
    if (sc and re.search(r"\b25-\d+(?:-\d+)?[A-Z]?-SC\b", normalized(text))
            and not contains_identifier(text, sc)):
        raise ValueError("Número SC no texto baixado contradiz o registro")
    if (docket and re.search(r"FAA-\d{4}-\d+", normalized(text))
            and not contains_identifier(text, docket)):
        raise ValueError("Docket no texto baixado contradiz o registro")
    # Rejeitar também um eventual resumo com URL em lugar da seção normativa.
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    normative_labels = {
        "THE SPECIAL CONDITIONS", "THE PROPOSED SPECIAL CONDITIONS",
        "REGULATORY TEXT", "THE PROPOSED RULE", "THE PROPOSED RULES",
    }
    for index, line in enumerate(lines):
        if normalized(line.rstrip(":")) in normative_labels:
            following = lines[index + 1] if index + 1 < len(lines) else ""
            if not following or following.startswith(("http://", "https://")):
                raise ValueError("Download incompleto: seção normativa vazia ou contendo apenas URL")
    if re.fullmatch(r"https?://\S+", text.strip()):
        raise ValueError("Download contém apenas URL, sem texto completo")


def extract_download(response) -> str:
    """raw_text_url pode trazer HTML <pre> mesmo com Content-Type text/plain."""
    content = response.content
    mime = response.headers.get("Content-Type", "").lower()
    if "html" in mime or content.lstrip().startswith(b"<"):
        soup = BeautifulSoup(content, "html.parser")
        pre = soup.find("pre")
        if pre is not None:
            content = str(pre).encode("utf-8")
        return extract_html_text(content).replace("\x00", "").strip()
    if "text/plain" in mime:
        match = re.search(r"charset=([\w-]+)", mime)
        return content.decode(match.group(1) if match else "utf-8-sig").replace("\x00", "").strip()
    raise ValueError("raw_text_url não retornou HTML ou texto")


def get_full_text(client: FederalRegisterClient, kind: str, row: dict,
                  related_documents: list | None = None) -> tuple[str, str]:
    references = source_references(kind, row)
    documents = []
    for number, url in references:
        response = client.get(f"{FR_API}/{number}.json")
        try:
            doc = response.json()
        finally:
            response.close()
        if not isinstance(doc, dict) or doc.get("document_number") != number:
            raise ValueError("Documento FR retornado diferente do número solicitado")
        documents.append((number, url, doc))
    related = []
    if len(documents) == 2:
        extensions = [item for item in documents if re.search(r"extension of comment period",
                       str(item[2].get("action") or ""), re.I)]
        if len(extensions) != 1:
            raise ValueError("NPRM com dois links sem extensão de comentários única")
        extension = extensions[0]
        primary = next(item for item in documents if item is not extension)
        validate_fr_metadata("NPRM", row, extension[2], extension[0])
        if not docket_id(row):
            raise ValueError("NPRM/extensão sem docket local válido")
        if any(item[2].get("type") not in (None, "Proposed Rule") for item in documents):
            raise ValueError("Links NPRM/extensão não são Proposed Rule")
        related = [{"fr_document_number": extension[0], "relation": "comment_period_extension",
                    "url": extension[1]}]
        number, _, doc = primary
    else:
        number, _, doc = documents[0]
    heading_required = False
    try:
        validate_fr_metadata(kind, row, doc, number)
    except ValueError as exc:
        # Metadado do FR pode estar abreviado: confirmar no cabeçalho oficial.
        if (kind != "SC" or "Título FR" not in str(exc)
                or not titles_match(str(doc.get("title") or ""), str(row.get("title") or ""))):
            raise
        validate_fr_metadata(kind, row, doc, number, check_title=False)
        heading_required = True
    raw_url = doc.get("raw_text_url")
    if not isinstance(raw_url, str) or fr_number_from_url(raw_url) != number:
        raise ValueError("raw_text_url ausente ou referente a outro documento")
    response = client.get(raw_url)
    try:
        text = extract_download(response)
    finally:
        response.close()
    if heading_required:
        heading = text.split("AGENCY:", 1)[0]
        match = re.search(r"Special\s+Conditions\s*:", heading, re.I)
        if not match or "AGENCY:" not in text:
            raise ValueError("Título abreviado do FR sem cabeçalho oficial verificável")
        validate_fr_metadata(kind, row, doc, number, official_heading=heading[match.start():])
    validate_text(kind, row, text, number)
    if related_documents is not None:
        related_documents.extend(related)
    return text, number


def valid_source_fields(row: dict, kind: str) -> bool:
    if kind == "SC":
        sc, primary = row.get("sc_number"), row.get("fr_document_number")
        if "docket_divergence" in row or "docket_fr" in row:
            if (sc not in DIVERGENT_SC_DOCKETS or row.get("docket_divergence") is not True
                    or not isinstance(row.get("docket_fr"), str)
                    or not re.fullmatch(r"FAA-\d{4}-\d+", row["docket_fr"])
                    or docket_id(row) == row["docket_fr"]):
                return False
        if "correction_supersedes_rule" in row and not (
                sc == "25-611-SC" and row["correction_supersedes_rule"] is True
                and row.get("full_text_corrections")):
            return False
        if "full_text_corrections" in row:
            numbers = [fr_number_from_url(url) for url in fr_urls(row["rule_text"])]
            corrections = row["full_text_corrections"]
            if (len(numbers) != 2 or len(set(numbers)) != 2 or primary not in numbers
                    or not isinstance(corrections, list) or len(corrections) != 1
                    or row.get("fr_related_documents")):
                return False
            for correction in corrections:
                if (not isinstance(correction, dict)
                        or set(correction) != {"fr_document_number", "publication_date", "text"}
                        or correction["fr_document_number"] != next(n for n in numbers if n != primary)
                        or not isinstance(correction["text"], str) or len(correction["text"]) < MIN_CHARS
                        or not contains_identifier(correction["text"], correction["fr_document_number"])):
                    return False
                try:
                    datetime.strptime(correction["publication_date"], "%Y-%m-%d")
                except (TypeError, ValueError):
                    return False
            return sc != "25-611-SC" or row.get("correction_supersedes_rule") is True
        if sc in SC_FR_OVERRIDES:
            return primary == SC_FR_OVERRIDES[sc] and not row.get("fr_related_documents")
    references = source_references(kind, row)
    primary = row.get("fr_document_number")
    if primary not in {number for number, _ in references}:
        return False
    related = row.get("fr_related_documents", [])
    expected = [{"fr_document_number": number, "relation": "comment_period_extension", "url": url}
                for number, url in references if number != primary]
    return related == expected


def verify_rewrite(before: bytes, after: bytes, changes: dict[int, dict]) -> None:
    original, updated = read_jsonl(before), read_jsonl(after)
    if len(original) != len(updated):
        raise ValueError("Contagem de registros alterada na reescrita")
    for index, (old, new) in enumerate(zip(original, updated)):
        if index not in changes:
            if old != new:
                raise ValueError(f"Registro fora do alvo alterado, posição {index}")
            continue
        if new != changes[index]:
            raise ValueError(f"Registro reordenado ou diferente do esperado, posição {index}")
        if {k: v for k, v in old.items() if k not in NEW_FIELDS} != {
            k: v for k, v in new.items() if k not in NEW_FIELDS
        }:
            raise ValueError(f"Campos originais alterados, posição {index}")
        if (not isinstance(new.get("full_text"), str) or len(new["full_text"]) < MIN_CHARS
                or new.get("full_text_chars") != len(new["full_text"])
                or new.get("full_text_source") != "federal_register"
                or not valid_source_fields(new, "SC" if "rule_text" in old else "NPRM")
                or new.get("has_text") is not bool(new["full_text"])):
            raise ValueError(f"Campos de texto completo inválidos, posição {index}")


def replace_with_backup(path: Path, before: bytes, after: bytes, backup_dir: Path, verify) -> None:
    verify(before, after)
    if (path.read_bytes() if path.exists() else b"") != before:
        raise ValueError(f"{path.name} mudou durante a execução; substituição cancelada")
    if path.exists():
        backup_dir.mkdir(parents=True, exist_ok=True)
        backup = backup_dir / path.name
        if backup.exists():
            raise FileExistsError(f"Backup já existe: {backup.name}")
        shutil.copy2(path, backup)
        if backup.read_bytes() != before:
            raise ValueError("Backup difere do arquivo original")
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{uuid4().hex}.tmp")
    try:
        with temporary.open("xb") as stream:
            stream.write(after)
        verify(before, temporary.read_bytes())
        if (path.read_bytes() if path.exists() else b"") != before:
            raise ValueError(f"{path.name} mudou antes da substituição; operação cancelada")
        temporary.replace(path)
    finally:
        if temporary.exists():
            temporary.unlink()


def save_manual(path: Path, items: list[dict], backup_dir: Path, resolved=()) -> int:
    if not items and not resolved:
        return 0
    before = path.read_bytes() if path.exists() else b""
    previous = json.loads(before.decode("utf-8-sig")) if before else []
    if not isinstance(previous, list) or any(not isinstance(row, dict) for row in previous):
        raise ValueError("revisao_manual.json não é uma lista de registros")
    failed = {(item.get("tipo"), item.get("guid")) for item in items}
    resolved = set(resolved) - failed
    replacements = {(item.get("tipo"), item.get("guid")): item for item in items}
    kept = [replacements.get((item.get("tipo"), item.get("guid")), item)
            for item in previous if (item.get("tipo"), item.get("guid")) not in resolved]
    present = {(item.get("tipo"), item.get("guid")) for item in kept}
    additions = [item for key, item in replacements.items() if key not in present]
    expected = kept + additions
    removed = len(previous) - len(kept)
    if expected == previous:
        return 0
    after = (json.dumps(expected, ensure_ascii=False, indent=2) + "\n").encode("utf-8")

    def verify(_, content):
        if json.loads(content.decode("utf-8-sig")) != expected:
            raise ValueError("Fila de revisão manual divergente")

    replace_with_backup(path, before, after, backup_dir, verify)
    return removed


def prepare_type(kind: str, client: FederalRegisterClient, cfg: dict, limit: int | None,
                 target_keys: set[tuple[str, str]] | None = None):
    filename, text_field, number_field = TYPES[kind]
    path = cfg["paths"]["corpus_dir"] / filename
    before = path.read_bytes()
    rows = read_jsonl(before)
    targets = [i for i, row in enumerate(rows) if isinstance(row.get(text_field), str)
               and row[text_field].startswith("http")
               and (target_keys is None or (kind, row.get("doc_guid")) in target_keys)]
    selected = targets[:limit]
    changes, manual, already_resolved = {}, [], []
    summary = {"tipo": kind, "registros_antes": len(rows), "registros_depois": len(rows),
               "alvos_url": len(targets), "selecionados": len(selected), "enriquecidos": 0,
               "pulados": 0, "revisao_manual": 0, "registros": []}
    for position, index in enumerate(selected, 1):
        row = rows[index]
        print(f"{kind} [{position}/{len(selected)}]: {row.get(number_field)} | {row.get('doc_guid')}", flush=True)
        try:
            if "full_text" in row:
                if (isinstance(row["full_text"], str) and len(row["full_text"]) >= MIN_CHARS
                        and row.get("full_text_source") == "federal_register"
                        and valid_source_fields(row, kind)
                        and row.get("full_text_chars") == len(row["full_text"])
                        and row.get("has_text") is bool(row["full_text"])):
                    summary["pulados"] += 1
                    already_resolved.append((kind, row.get("doc_guid")))
                    continue
                raise ValueError("Campos full_text existentes inconsistentes; requer revisão")
            if not isinstance(row.get("doc_guid"), str) or not row["doc_guid"].strip():
                raise ValueError("Registro sem GUID para verificar identidade")
            related = []
            text, number = get_full_text(client, kind, row, related)
            changes[index] = {**row, "full_text": text, "full_text_source": "federal_register",
                              "full_text_chars": len(text), "has_text": bool(text),
                              "fr_document_number": number}
            if related:
                changes[index]["fr_related_documents"] = related
            summary["registros"].append({"numero": row[number_field], "guid": row["doc_guid"],
                                          "fr_document_number": number,
                                          "full_text_chars": len(text), "trecho_inicial": text[:300]})
        except Exception as exc:
            manual.append({"tipo": kind, "numero": row.get(number_field), "guid": row.get("doc_guid"),
                           "motivo": str(exc), "url_drs": row.get("document_url") or row.get("download_url")})
            print(f"{kind}: revisão manual: {exc}", flush=True)
    lines = before.splitlines(keepends=True)
    ordinal = 0
    for index, line in enumerate(lines):
        if not line.strip():
            continue
        if ordinal in changes:
            ending = b"\r\n" if line.endswith(b"\r\n") else b"\n"
            lines[index] = json.dumps(changes[ordinal], ensure_ascii=False).encode("utf-8") + ending
        ordinal += 1
    after = b"".join(lines)
    verify_rewrite(before, after, changes)
    summary["revisao_manual"] = len(manual)
    return path, before, after, changes, manual, summary, already_resolved


def select_http_429(cfg: dict, kinds: list[str], limit: int | None) -> list[dict]:
    path = cfg["paths"]["processed_dir"] / "revisao_manual.json"
    queue = json.loads(path.read_text(encoding="utf-8-sig")) if path.exists() else []
    if not isinstance(queue, list) or any(not isinstance(item, dict) for item in queue):
        raise ValueError("revisao_manual.json não é uma lista de registros")
    selected = []
    for kind in kinds:
        pending = [item for item in queue if item.get("tipo") == kind
                   and re.search(r"(?:^|\bHTTP\s+)429\b", str(item.get("motivo", "")), re.I)]
        pending = pending[:limit]
        rows = read_jsonl((cfg["paths"]["corpus_dir"] / TYPES[kind][0]).read_bytes())
        for item in pending:
            matches = [row for row in rows if row.get("doc_guid") == item.get("guid")]
            if (not isinstance(item.get("guid"), str) or not item["guid"] or len(matches) != 1
                    or not isinstance(matches[0].get(TYPES[kind][1]), str)
                    or not matches[0][TYPES[kind][1]].startswith("http")):
                raise ValueError("Pendência HTTP 429 sem correspondência única no corpus")
        if len({item["guid"] for item in pending}) != len(pending):
            raise ValueError("Pendências HTTP 429 duplicadas")
        selected.extend(pending)
    return selected


def select_false_negatives(cfg: dict, kinds: list[str], limit: int | None) -> list[dict]:
    processed = cfg["paths"]["processed_dir"]
    with (processed / "diagnostico_revisao.csv").open(encoding="utf-8-sig", newline="") as stream:
        approved = [item for item in csv.DictReader(stream) if item["avaliacao"] == "provável falso negativo"]
    keys = {(item["tipo"], item["guid"]) for item in approved}
    if len(keys) != len(approved):
        raise ValueError("Diagnóstico contém GUIDs aprovados duplicados")
    queue = json.loads((processed / "revisao_manual.json").read_text(encoding="utf-8-sig"))
    selected = []
    for kind in kinds:
        pending = [item for item in queue if item.get("tipo") == kind and (kind, item.get("guid")) in keys][:limit]
        rows = read_jsonl((cfg["paths"]["corpus_dir"] / TYPES[kind][0]).read_bytes())
        for item in pending:
            matches = [row for row in rows if row.get("doc_guid") == item["guid"]]
            evidence = next(d for d in approved if (d["tipo"], d["guid"]) == (kind, item["guid"]))
            if (len(matches) != 1 or matches[0].get(TYPES[kind][1]) != evidence["url_local"]
                    or matches[0].get("title") != evidence["titulo_local"]
                    or (matches[0].get("docket") or "") != evidence["docket_local"]):
                raise ValueError("Diagnóstico desatualizado ou sem correspondência única no corpus")
        selected.extend(pending)
    return selected


def export_manual_review(cfg: dict, backup_dir: Path, *, refresh_reasons: bool = True) -> str:
    processed, corpus = cfg["paths"]["processed_dir"], cfg["paths"]["corpus_dir"]
    path = processed / "revisao_manual.json"
    before = path.read_bytes()
    queue = json.loads(before.decode("utf-8-sig"))
    with (processed / "diagnostico_revisao.csv").open(encoding="utf-8-sig", newline="") as stream:
        diagnostics = {(row["tipo"], row["guid"]): row for row in csv.DictReader(stream)}
    updated = []
    for item in queue:
        evidence = diagnostics.get((item.get("tipo"), item.get("guid")))
        if refresh_reasons and evidence and evidence["avaliacao"] != "provável falso negativo":
            reason = evidence["padrao"] + ": " + evidence["evidencia"]
            if evidence["padrao"] in ("Docket numérico divergente", "Link aponta para outra SC"):
                reason += f"; local={evidence['valor_local']}; FR={evidence['valor_fr']}"
            item = {**item, "motivo": reason}
        updated.append(item)
    if updated != queue:
        after = (json.dumps(updated, ensure_ascii=False, indent=2) + "\n").encode("utf-8")

        def verify(_, content):
            actual = json.loads(content.decode("utf-8-sig"))
            if actual != updated or [{k: v for k, v in r.items() if k != "motivo"} for r in actual] != [
                    {k: v for k, v in r.items() if k != "motivo"} for r in queue]:
                raise ValueError("Exportação alteraria identificação/ordem da revisão manual")

        replace_with_backup(path, before, after, backup_dir / "motivos_revisao", verify)
    local_rows = {kind: {row["doc_guid"]: row for row in read_jsonl((corpus / filename).read_bytes())}
                  for kind, (filename, _, _) in TYPES.items()}
    csv_rows = []
    for item in updated:
        kind = item.get("tipo")
        local = local_rows.get(kind, {}).get(item.get("guid"), {})
        source = local.get(TYPES[kind][1], "") if kind in TYPES else ""
        csv_rows.append({"tipo": kind, "numero": item.get("numero"), "motivo": item.get("motivo"),
                         "link_drs": item.get("url_drs"),
                         "links_fr": " | ".join(fr_urls(source))})
    content = io.StringIO(newline="")
    writer = csv.DictWriter(content, fieldnames=["tipo", "numero", "motivo", "link_drs", "links_fr"])
    writer.writeheader()
    writer.writerows(csv_rows)
    output = processed / "revisao_manual.csv"
    old_csv = output.read_bytes() if output.exists() else b""

    def verify_csv(_, data):
        if list(csv.DictReader(io.StringIO(data.decode("utf-8-sig")))) != [
                {k: '' if v is None else str(v) for k, v in row.items()} for row in csv_rows]:
            raise ValueError("CSV de revisão divergente")

    replace_with_backup(output, old_csv, content.getvalue().encode("utf-8-sig"), backup_dir, verify_csv)
    return output.name


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--types", default="SC,NPRM")
    parser.add_argument("--limit", type=int)
    selection = parser.add_mutually_exclusive_group()
    selection.add_argument("--retry-http-429", action="store_true",
                        help="Seleciona somente pendências HTTP 429; retira da fila antes de consultar")
    selection.add_argument("--false-negatives", action="store_true",
                           help="Só pendências aprovadas como falso negativo no diagnóstico CSV")
    parser.add_argument("--export-review", action="store_true", help="Com --apply, esclarece motivos e exporta revisão CSV")
    parser.add_argument("--request-delay", type=float, help="Intervalo entre requisições, em segundos")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--apply", action="store_true")
    mode.add_argument("--dry-run", action="store_true", help="Padrão: consulta sem gravar")
    args = parser.parse_args(argv)
    kinds = list(dict.fromkeys(item.strip().upper() for item in args.types.split(",")))
    if any(kind not in TYPES for kind in kinds):
        parser.error("--types aceita SC,NPRM")
    if args.limit is not None and args.limit < 1:
        parser.error("--limit deve ser maior que zero")
    if args.request_delay is not None and (not 0 <= args.request_delay < float("inf")):
        parser.error("--request-delay deve ser finito e não negativo")
    cfg = get_config()
    if args.request_delay is not None or args.retry_http_429:
        settings = dict(cfg.get("federal_register", cfg.get("drs", {})))
        settings["request_delay_s"] = max(2.0 if args.retry_http_429 else 0.0,
                                          args.request_delay if args.request_delay is not None else 2.0)
        cfg = {**cfg, "federal_register": settings}
    processed = cfg["paths"]["processed_dir"]
    stamp = datetime.now(timezone(timedelta(hours=-3))).strftime("%Y%m%d_%H%M%S_%f")
    backup_dir = processed / f"backup_{stamp}"
    report = {"modo": "apply" if args.apply else "dry-run", "tipos": {}, "revisao_manual": []}
    retry_items = select_http_429(cfg, kinds, args.limit) if args.retry_http_429 else []
    target_keys = {(item["tipo"], item["guid"]) for item in retry_items} if args.retry_http_429 else None
    if args.false_negatives:
        approved_items = select_false_negatives(cfg, kinds, args.limit)
        target_keys = {(item["tipo"], item["guid"]) for item in approved_items}
        report["falsos_negativos_selecionados"] = approved_items
    manual_path = processed / "revisao_manual.json"
    report_path = processed / f"texto_completo_drs_{stamp}.json"
    manual_backup = backup_dir / "apos_retirada_429" if args.retry_http_429 else backup_dir
    if args.retry_http_429:
        report.update({"reprocessamento_http_429": retry_items,
                       "request_delay_s": cfg["federal_register"]["request_delay_s"],
                       "max_tentativas": 3})
        if args.apply:
            # Manifesto e backup permitem recuperar os alvos mesmo após interrupção.
            processed.mkdir(parents=True, exist_ok=True)
            report_path.write_text(json.dumps({**report, "estado": "em_andamento"},
                                              ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            report["retirados_antes_reprocessamento"] = save_manual(
                manual_path, [], backup_dir, target_keys)
    prepared = []
    client = FederalRegisterClient(cfg)
    try:
        for kind in kinds:
            item = prepare_type(kind, client, cfg, args.limit, target_keys)
            prepared.append(item)
            report["revisao_manual"].extend(item[4])
            report["tipos"][kind] = item[5]
    except BaseException:
        if args.apply and retry_items:
            save_manual(manual_path, retry_items, manual_backup)
        raise
    finally:
        client.session.close()
    if args.apply:
        resolved = []
        try:
            for path, before, after, changes, _, summary, already_resolved in prepared:
                resolved.extend(already_resolved)
                if changes:
                    replace_with_backup(path, before, after, backup_dir,
                                        lambda old, new: verify_rewrite(old, new, changes))
                    summary["enriquecidos"] = len(changes)
                    resolved.extend((summary["tipo"], row["doc_guid"]) for row in changes.values())
        finally:
            failed = {(item.get("tipo"), item.get("guid")) for item in report["revisao_manual"]}
            unresolved = [item for item in retry_items
                          if (item["tipo"], item["guid"]) not in set(resolved) | failed]
            # Repor falhas e alvos não persistidos; preservar as outras pendências.
            report["retirados_revisao_manual"] = save_manual(
                manual_path, report["revisao_manual"] + unresolved, manual_backup, resolved)
        report["backup"] = backup_dir.name if backup_dir.exists() else None
        processed.mkdir(parents=True, exist_ok=True)
        if args.export_review:
            report["csv_revisao_manual"] = export_manual_review(cfg, backup_dir)
            report["backup"] = backup_dir.name if backup_dir.exists() else None
        report["estado"] = "concluido"
        report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(f"Relatório: {report_path.name}")
    else:
        for _, _, _, changes, _, summary, _ in prepared:
            summary["enriquecimentos_planejados"] = len(changes)
        print("Dry-run: nenhum arquivo gravado, inclusive fila de revisão manual.")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return report


if __name__ == "__main__":
    result = main()
    if result["revisao_manual"]:
        raise SystemExit(1)
