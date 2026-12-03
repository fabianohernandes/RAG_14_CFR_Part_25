"""Resolve somente as 20 SCs aprovadas da revisão, preservando originais e correções.

python -m src.ingestion.resolver_revisao_sc --limit 1
python -m src.ingestion.resolver_revisao_sc --limit 1 --apply
python -m src.ingestion.resolver_revisao_sc --apply
"""

from __future__ import annotations

import argparse
import csv
from datetime import datetime, timedelta, timezone
import json
import re

from src.ingestion.completar_texto_drs import (
    DIVERGENT_SC_DOCKETS, FR_API, MIN_CHARS, SC_FR_OVERRIDES, FederalRegisterClient,
    contains_identifier, docket_id, export_manual_review, extract_download,
    fr_number_from_url, fr_urls, normalized, read_jsonl, replace_with_backup,
    save_manual, valid_source_fields, validate_fr_metadata, validate_text, verify_rewrite,
)
from utils.config import get_config


SC_NUMBER = re.compile(r"\b25-\d+(?:-\d+)?[A-Z]?-SC\b")


def fetch_metadata(client, number: str) -> dict:
    response = client.get(f"{FR_API}/{number}.json")
    try:
        doc = response.json()
    finally:
        response.close()
    if not isinstance(doc, dict) or doc.get("document_number") != number:
        raise ValueError(f"FR {number}: documento retornado diferente do solicitado")
    if doc.get("type") not in (None, "Rule"):
        raise ValueError(f"FR {number}: publicação não é Rule")
    return doc


def fetch_text(client, doc: dict) -> str:
    number, url = doc["document_number"], doc.get("raw_text_url")
    if not isinstance(url, str) or fr_number_from_url(url) != number:
        raise ValueError(f"FR {number}: raw_text_url ausente ou diferente")
    response = client.get(url)
    try:
        text = extract_download(response)
    finally:
        response.close()
    if len(text) < MIN_CHARS or not contains_identifier(text, number):
        raise ValueError(f"FR {number}: texto curto ou sem identificador da publicação")
    return text


def official_docket(doc: dict) -> str:
    ids = doc.get("docket_ids")
    if not isinstance(ids, list) or any(not isinstance(value, str) for value in ids):
        raise ValueError("docket_ids FR inválido")
    dockets = set(re.findall(r"FAA-\d{4}-\d+", normalized("\n".join(ids))))
    if len(dockets) != 1:
        raise ValueError(f"FR {doc['document_number']}: docket FAA ausente/ambíguo")
    return dockets.pop()


def publication_date(doc: dict) -> str:
    value = doc.get("publication_date")
    if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        raise ValueError("Data de publicação FR ausente/inválida")
    datetime.strptime(value, "%Y-%m-%d")
    return value


def compact(value: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", normalized(value))


def confirms_original(original: dict, correction: dict, text: str) -> bool:
    number = original["document_number"]
    relationship = correction.get("correction_of")
    if isinstance(relationship, str) and number in relationship:
        return True
    if contains_identifier(text, number):
        return True
    citation = re.search(r"(\d+)\s+FR\s+(\d+)", str(original.get("citation") or ""), re.I)
    if citation and compact(citation.group()) in compact(text):
        return True
    # Algumas erratas citam data e número SC em vez do número FR original.
    date = datetime.strptime(publication_date(original), "%Y-%m-%d")
    date_label = date.strftime("%B") + f" {date.day}, {date.year}"
    original_ids = set(SC_NUMBER.findall(normalized("\n".join(original.get("docket_ids") or []))))
    return compact(date_label) in compact(text) and any(contains_identifier(text, sc) for sc in original_ids)


def validate_publication(row: dict, doc: dict, text: str, sc: str,
                         *, related_correction: bool = False) -> None:
    # Copia só para validação: o docket local e o número original não são regravados.
    virtual = {**row, "sc_number": sc, "docket": official_docket(doc)}
    ids = "\n".join(doc.get("docket_ids") or [])
    if not contains_identifier(ids, sc):
        raise ValueError(f"FR {doc['document_number']}: número SC esperado {sc} ausente")
    heading = text.split("AGENCY:", 1)[0]
    match = re.search(r"Special\s+Conditions\s*:", heading, re.I)
    heading = heading[match.start():] if match and "AGENCY:" in text else ""
    try:
        validate_fr_metadata("SC", virtual, doc, doc["document_number"], official_heading=heading)
    except ValueError as exc:
        if not related_correction or "Título FR" not in str(exc):
            raise
        # A errata pode justamente corrigir o título; seu vínculo já foi comprovado.
        validate_fr_metadata("SC", virtual, doc, doc["document_number"], check_title=False)
    validate_text("SC", virtual, text, doc["document_number"])


def resolve_record(client, row: dict) -> dict:
    sc = row["sc_number"]
    if sc in SC_FR_OVERRIDES or sc in DIVERGENT_SC_DOCKETS:
        numbers = ([SC_FR_OVERRIDES[sc]] if sc in SC_FR_OVERRIDES else
                   [fr_number_from_url(url) for url in fr_urls(row["rule_text"])])
        if len(numbers) != 1:
            raise ValueError("SC com docket divergente precisa de publicação FR única")
        original = fetch_metadata(client, numbers[0])
        docket = official_docket(original)
        if sc == "25-607-SC" and docket != "FAA-2014-1076":
            raise ValueError("25-607-SC: docket FR diferente de FAA-2014-1076")
        text = fetch_text(client, original)
        validate_publication(row, original, text, sc)
        result = {**row, "full_text": text, "full_text_source": "federal_register",
                  "full_text_chars": len(text), "fr_document_number": original["document_number"], "has_text": True}
        if sc in DIVERGENT_SC_DOCKETS:
            if docket_id(row) == docket:
                raise ValueError("Divergência de docket não confirmada no FR")
            result.update(docket_fr=docket, docket_divergence=True)
        return result

    numbers = [fr_number_from_url(url) for url in fr_urls(row["rule_text"])]
    if len(numbers) != 2 or len(set(numbers)) != 2:
        raise ValueError("SC + correção exige duas publicações distintas")
    docs = [fetch_metadata(client, number) for number in numbers]
    corrections = [doc for doc in docs if doc.get("correction_of")
                   or re.search(r"\bcorrections?\b", str(doc.get("action") or ""), re.I)
                   or re.match(r"C\d+-", doc["document_number"])]
    if len(corrections) != 1:
        raise ValueError("Publicação original e correção não identificadas de forma única")
    correction = corrections[0]
    original = next(doc for doc in docs if doc is not correction)
    if publication_date(correction) < publication_date(original):
        raise ValueError("Correção anterior à publicação original")
    correction_text = fetch_text(client, correction)
    if not confirms_original(original, correction, correction_text):
        raise ValueError("Correção não comprova vínculo com a publicação original")
    validate_publication(row, correction, correction_text, sc, related_correction=True)
    original_ids = set(SC_NUMBER.findall(normalized("\n".join(original.get("docket_ids") or []))))
    if sc in original_ids:
        old_sc = sc
    else:
        cited = original_ids & set(SC_NUMBER.findall(normalized(correction_text)))
        if len(cited) != 1:
            raise ValueError("Número SC original não é atual nem antigo citado na correção")
        old_sc = cited.pop()
    local_docket = docket_id(row)
    if local_docket and local_docket not in {official_docket(original), official_docket(correction)}:
        raise ValueError("Docket local não corresponde nem ao original nem à correção")
    text = fetch_text(client, original)
    validate_publication(row, original, text, old_sc, related_correction=True)
    result = {**row, "full_text": text, "full_text_source": "federal_register",
              "full_text_chars": len(text), "fr_document_number": original["document_number"],
              "has_text": True, "full_text_corrections": [{
                  "fr_document_number": correction["document_number"],
                  "publication_date": publication_date(correction), "text": correction_text}]}
    if sc == "25-611-SC":
        proof = normalized(str(correction.get("abstract") or "") + " " + correction_text)
        if not re.search(r"REPLACES THE ENTIRE SPECIAL CONDITIONS SECTION", proof):
            raise ValueError("25-611-SC: substituição da seção normativa não confirmada")
        result["correction_supersedes_rule"] = True
    return result


def select_pending(cfg: dict, limit: int | None) -> list[dict]:
    processed, corpus = cfg["paths"]["processed_dir"], cfg["paths"]["corpus_dir"]
    with (processed / "diagnostico_revisao.csv").open(encoding="utf-8-sig", newline="") as stream:
        approved = {(item["tipo"], item["guid"]): item for item in csv.DictReader(stream)
                    if item["tipo"] == "SC" and item["avaliacao"] != "provável falso negativo"}
    queue = json.loads((processed / "revisao_manual.json").read_text(encoding="utf-8-sig"))
    selected = [item for item in queue if (item.get("tipo"), item.get("guid")) in approved][:limit]
    rows = read_jsonl((corpus / "sc_sections.jsonl").read_bytes())
    for item in selected:
        matches = [row for row in rows if row.get("doc_guid") == item["guid"]]
        evidence = approved[(item["tipo"], item["guid"])]
        if (len(matches) != 1 or matches[0].get("sc_number") != item.get("numero")
                or matches[0].get("rule_text") != evidence["url_local"]
                or matches[0].get("title") != evidence["titulo_local"]
                or (matches[0].get("docket") or "") != evidence["docket_local"]):
            raise ValueError("Revisão/diagnóstico sem correspondência única e atual no corpus")
    return selected


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--limit", type=int)
    parser.add_argument("--request-delay", type=float, default=5)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--apply", action="store_true")
    mode.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)
    if args.limit is not None and args.limit < 1:
        parser.error("--limit deve ser positivo")
    if not 0 <= args.request_delay < float("inf"):
        parser.error("--request-delay deve ser finito e não negativo")
    cfg = get_config()
    selected = select_pending(cfg, args.limit)
    path = cfg["paths"]["corpus_dir"] / "sc_sections.jsonl"
    before = path.read_bytes()
    rows = read_jsonl(before)
    changes, failures, resolved = {}, [], []
    report = {"modo": "apply" if args.apply else "dry-run", "selecionados": len(selected),
              "enriquecidos": 0, "pulados": 0, "erros": 0, "registros": [],
              "registros_antes": len(rows), "registros_depois": len(rows)}
    client = FederalRegisterClient({**cfg, "federal_register": {
        **cfg.get("federal_register", cfg.get("drs", {})), "request_delay_s": args.request_delay}})
    try:
        for i, item in enumerate(selected, 1):
            index = next(index for index, row in enumerate(rows) if row["doc_guid"] == item["guid"])
            row = rows[index]
            print(f"Revisão SC [{i}/{len(selected)}]: {row['sc_number']} | {row['doc_guid']}", flush=True)
            try:
                if row.get("full_text"):
                    verify_rewrite(before, before, {index: row})
                    report["pulados"] += 1
                    resolved.append(("SC", row["doc_guid"]))
                    continue
                result = resolve_record(client, row)
                if not valid_source_fields(result, "SC"):
                    raise ValueError("Campos novos de origem/correção inconsistentes")
                changes[index] = result
                report["registros"].append({"numero": row["sc_number"], "guid": row["doc_guid"],
                    "fr_document_number": result["fr_document_number"], "full_text_chars": result["full_text_chars"],
                    "corrections": [{k: v for k, v in correction.items() if k != "text"}
                                    for correction in result.get("full_text_corrections", [])]})
            except Exception as exc:
                reason = f"{row['sc_number']}: {exc}"
                failures.append({"tipo": "SC", "numero": row["sc_number"], "guid": row["doc_guid"],
                                 "motivo": reason, "url_drs": item.get("url_drs")})
                print(f"Revisão manual: {reason}", flush=True)
    finally:
        client.session.close()
    lines, ordinal = before.splitlines(keepends=True), 0
    for index, line in enumerate(lines):
        if not line.strip():
            continue
        if ordinal in changes:
            ending = b"\r\n" if line.endswith(b"\r\n") else b"\n"
            lines[index] = json.dumps(changes[ordinal], ensure_ascii=False).encode("utf-8") + ending
        ordinal += 1
    after = b"".join(lines)
    verify_rewrite(before, after, changes)
    stamp = datetime.now(timezone(timedelta(hours=-3))).strftime("%Y%m%d_%H%M%S_%f")
    processed = cfg["paths"]["processed_dir"]
    backup = processed / f"backup_{stamp}"
    if args.apply:
        try:
            if changes:
                replace_with_backup(path, before, after, backup, lambda old, new: verify_rewrite(old, new, changes))
                report["enriquecidos"] = len(changes)
                resolved.extend(("SC", row["doc_guid"]) for row in changes.values())
        finally:
            report["retirados_revisao_manual"] = save_manual(processed / "revisao_manual.json", failures, backup, resolved)
        report["csv_revisao_manual"] = export_manual_review(cfg, backup, refresh_reasons=False)
        report["backup"] = backup.name if backup.exists() else None
        report["erros"] = len(failures)
        report["revisao_manual"] = failures
        output = processed / f"resolucao_revisao_sc_{stamp}.json"
        output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(f"Relatório: {output.name}")
    else:
        report["enriquecimentos_planejados"] = len(changes)
        report["erros"] = len(failures)
        report["revisao_manual"] = failures
        print("Dry-run: nenhum arquivo alterado.")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return report


if __name__ == "__main__":
    result = main()
    if result["erros"]:
        raise SystemExit(1)
