"""Diagnóstico de revisão SC/NPRM; só grava diagnostico_revisao.csv quando solicitado.

python -m src.ingestion.diagnosticar_revisao --limit 1
python -m src.ingestion.diagnosticar_revisao --write-csv
"""

from __future__ import annotations

import argparse
from collections import Counter
import csv
from datetime import datetime, timedelta, timezone
import hashlib
import json
import re
from urllib.parse import urlsplit

from src.ingestion.completar_texto_drs import (
    FederalRegisterClient, FR_API, TYPES, check_fr_url, contains_identifier,
    normalized, read_jsonl, title_key,
)
from utils.config import get_config


FIELDS = ["tipo", "numero", "guid", "padrao", "avaliacao", "evidencia",
          "padroes_secundarios", "valor_local", "valor_fr",
          "docket_local", "dockets_fr", "titulo_local", "titulos_fr", "url_local",
          "numeros_fr", "url_api_fr", "erro_consulta", "motivo_revisao",
          "documentos_fr_json", "consultado_em"]
NUMBER = re.compile(r"(?<![A-Za-z0-9])(?:C\d+-)?(?:\d{4}|[A-Z]\d|\d{2})-\d{3,6}(?!\d)", re.I)


def document_numbers(value: str) -> list[str]:
    numbers = []
    for url in re.findall(r"https?://[^\s<>]+", value):
        check_fr_url(url)
        for match in NUMBER.finditer(urlsplit(url).path):
            if match.group() not in numbers:
                numbers.append(match.group())
    return numbers


def cleaned_title(value: str) -> str:
    return title_key(value.replace("\\n", " ").replace("\\r", " "))


def classify(row: dict, docs: list[dict], numbers: list[str], errors: list[str]) -> tuple[str, str, str]:
    if errors:
        return "Falha na consulta FR", "inconclusivo", " | ".join(errors)
    if not docs:
        return "Link sem número FR reconhecível", "dúvida real", "Nenhum número FR extraído da URL"
    docket = str(row.get("docket") or "")
    sc = row.get("sc_number")
    first = docs[0]
    ids = "\n".join(first.get("docket_ids") or [])
    sc_matches = bool(sc and contains_identifier(ids, sc))
    title_matches = cleaned_title(str(row.get("title") or "")) == cleaned_title(first.get("title") or "")
    substantive_title_matches = re.sub(r"^SPECIAL CONDITIONS\s*", "", cleaned_title(str(row.get("title") or ""))) == re.sub(
        r"^SPECIAL CONDITIONS\s*", "", cleaned_title(first.get("title") or ""))
    # Não confundir correção de numeração com um link para SC sem relação.
    foreign = []
    for doc in docs:
        doc_ids = '\n'.join(doc.get('docket_ids') or [])
        other_scs = set(re.findall(r'\b25-\d+(?:-\d+)?[A-Z]?-SC\b', normalized(doc_ids)))
        if sc and other_scs and normalized(sc) not in other_scs:
            related_correction = any(
                contains_identifier('\n'.join(other.get('docket_ids') or []), sc)
                and re.search(r'special conditions number.*(?:incorrect|error)|errors.*special conditions number',
                              other.get('abstract') or '', re.I)
                for other in docs)
            if not related_correction:
                foreign.append(doc['document_number'])
    if foreign:
        return "Link aponta para outra SC", "dúvida real", "Publicação com outro número de SC: " + ', '.join(foreign)
    if len(numbers) > 1:
        if row.get("notice_number"):
            pattern = "Múltiplos links: NPRM e extensão de comentários"
            return pattern, "provável falso negativo", "NPRM e prorrogação são publicações distintas do mesmo docket"
        elif any(doc.get("correction_of") for doc in docs[1:]) or "correction" in row.get("rule_text", "").lower():
            pattern = "Múltiplos links: SC e correção"
        else:
            pattern = "Múltiplos links: relação não confirmada"
        evidence = "Links de publicações distintas; correção oficial exige definir composição do texto"
        abstracts = ' '.join(doc.get('abstract') or '' for doc in docs[1:])
        if re.search(r'special conditions number.*(?:incorrect|error)|errors.*special conditions number', abstracts, re.I):
            evidence += "; correção altera número da SC"
        if 'error occurs in the docket number' in abstracts.lower():
            evidence += "; correção altera docket"
        if 'replaces the entire special conditions section' in abstracts.lower():
            evidence += "; correção substitui toda a seção normativa"
        return pattern, "dúvida real de composição", evidence
    if numbers and not re.fullmatch(r"\d{4}-\d{4,6}", numbers[0]):
        docket_matches = contains_identifier(ids, docket)
        return "Número FR em formato antigo", ("provável falso negativo" if title_matches and docket_matches else "dúvida real"), "Número FR válido na API, fora da expressão regular atual"
    if re.fullmatch(r"\d{2}/\d{2}/\d{4}\s+\d{2}:\d{2}:\d{2}", docket):
        return "Docket cadastrado como data/hora", ("provável falso negativo" if sc_matches and substantive_title_matches else "dúvida real"), "SC e título conferidos; campo local contém data, não docket"
    if re.search(r'\bFR\s+Doc\s+No', docket, re.I):
        return "Docket contém número FR", ("provável falso negativo" if sc_matches and title_matches else "dúvida real"), "Campo local contém número da publicação FR, não docket FAA; título também contém \\n literal"
    if title_matches and sc_matches:
        local_docket = re.search(r"FAA-(\d{4})-(\d+)", docket, re.I)
        fr_dockets = re.findall(r"FAA-(\d{4})-(\d+)", ids, re.I)
        if local_docket and not contains_identifier(ids, local_docket.group()):
            if any(local_docket.group(1) == year and local_docket.group(2).lstrip('0') == number.lstrip('0') for year, number in fr_dockets):
                return "Docket com zeros à esquerda diferentes", "provável falso negativo", "Ano e número numérico coincidem; conferir representação"
            return "Docket numérico divergente", "dúvida real", "SC/título coincidem, mas o número do docket não"
    if "\\n" in str(row.get("title", "")) and title_matches:
        return "Título com quebra de linha literal \\n", ("provável falso negativo" if sc_matches else "dúvida real"), "Após substituir \\n por espaço, títulos coincidem"
    if not title_matches:
        return "Título truncado ou com prefixo editorial", ("provável falso negativo" if sc_matches else "dúvida real"), "SC coincide; conferir abreviação do título FR ou prefixo CORRECTION no título local"
    return "Outro padrão", "dúvida real", "Comparar identificadores e metadados completos"


def diagnose(pending: dict, row: dict, client, cache: dict) -> dict:
    url = row[TYPES[pending["tipo"]][1]]
    docs, errors = [], []
    try:
        numbers = document_numbers(url)
    except ValueError as exc:
        numbers, errors = [], [str(exc)]
    for number in numbers:
        if number not in cache:
            try:
                response = client.get(f"{FR_API}/{number}.json")
                try:
                    doc = response.json()
                finally:
                    response.close()
                if not isinstance(doc, dict) or doc.get("document_number") != number:
                    raise ValueError("Número do documento retornado não corresponde ao solicitado")
                cache[number] = {key: doc.get(key) for key in (
                    "document_number", "title", "docket_ids", "type", "action", "abstract",
                    "correction_of", "corrections", "raw_text_url", "html_url", "publication_date")}
            except Exception as exc:
                cache[number] = {"erro": str(exc)}
        if "erro" in cache[number]:
            errors.append(f"{number}: {cache[number]['erro']}")
        else:
            docs.append(cache[number])
    pattern, assessment, evidence = classify(row, docs, numbers, errors)
    secondary = []
    docket = str(row.get('docket') or '')
    if re.fullmatch(r'\d{2}/\d{2}/\d{4}\s+\d{2}:\d{2}:\d{2}', docket):
        secondary.append('docket como data/hora')
    if re.search(r'\bFR\s+Doc\s+No', docket, re.I):
        secondary.append('número FR no campo docket')
    if '\\n' in str(row.get('title') or ''):
        secondary.append('quebra de linha literal no título')
    if len(numbers) > 1:
        secondary.append('múltiplos links')
    if 'Docket' in pattern:
        local_value = docket
        fr_value = ' | '.join(', '.join(re.findall(r'FAA-\d{4}-\d+', '\n'.join(d.get('docket_ids') or []))) for d in docs)
    elif 'Título' in pattern:
        local_value = str(row.get('title') or '')
        fr_value = ' | '.join(d.get('title') or '' for d in docs)
    elif pattern == 'Link aponta para outra SC':
        local_value = str(row.get('sc_number') or '')
        fr_value = ' | '.join(d['document_number'] + ': ' + ', '.join(d.get('docket_ids') or []) for d in docs)
    else:
        local_value = ' | '.join(numbers)
        fr_value = ' | '.join(d['document_number'] + ': ' + str(d.get('action') or 'Correction') for d in docs)
    return dict(zip(FIELDS, [pending["tipo"], pending["numero"], pending["guid"], pattern,
        assessment, evidence, '; '.join(secondary), local_value, fr_value,
        row.get("docket"), json.dumps([d["docket_ids"] for d in docs], ensure_ascii=False),
        row.get("title"), json.dumps([d["title"] for d in docs], ensure_ascii=False), url,
        json.dumps(numbers), " | ".join(f"{FR_API}/{n}.json" for n in numbers), " | ".join(errors),
        pending["motivo"], json.dumps(docs, ensure_ascii=False),
        datetime.now(timezone(timedelta(hours=-3))).isoformat()]))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--limit", type=int)
    parser.add_argument("--request-delay", type=float, default=5)
    parser.add_argument("--write-csv", action="store_true", help="Grava só o CSV de diagnóstico")
    parser.add_argument("--cached", action="store_true", help="Reclassifica usando apenas o CSV existente")
    args = parser.parse_args(argv)
    if args.limit is not None and args.limit < 1:
        parser.error("--limit deve ser positivo")
    if not 0 <= args.request_delay < float('inf'):
        parser.error("--request-delay deve ser finito e não negativo")
    cfg = get_config()
    corpus, processed = cfg["paths"]["corpus_dir"], cfg["paths"]["processed_dir"]
    queue_path = processed / "revisao_manual.json"
    protected = [queue_path] + [corpus / name for name, _, _ in TYPES.values()]
    before = {path: hashlib.sha256(path.read_bytes()).digest() for path in protected}
    queue = json.loads(queue_path.read_text(encoding="utf-8-sig"))
    pending = [item for item in queue if item.get("tipo") in TYPES
               and not re.search(r"(?:^|\bHTTP\s+)429\b", str(item.get("motivo", "")), re.I)][:args.limit]
    corpus_rows = {kind: {r['doc_guid']: r for r in read_jsonl((corpus / name).read_bytes())}
                   for kind, (name, _, _) in TYPES.items()}
    output, cache = processed / "diagnostico_revisao.csv", {}
    if args.cached:
        with output.open(encoding="utf-8-sig", newline="") as stream:
            for item in csv.DictReader(stream):
                cache.update({d['document_number']: d for d in json.loads(item['documentos_fr_json'])})
        missing = {n for item in pending for n in document_numbers(corpus_rows[item['tipo']][item['guid']][TYPES[item['tipo']][1]])} - set(cache)
        if missing:
            raise ValueError(f"CSV sem metadados para: {sorted(missing)}")
    client = FederalRegisterClient({**cfg, "federal_register": {
        **cfg.get("federal_register", cfg.get("drs", {})), "request_delay_s": args.request_delay}})
    results = []
    try:
        for i, item in enumerate(pending, 1):
            print(f"Diagnóstico [{i}/{len(pending)}]: {item['tipo']} {item['numero']}", flush=True)
            results.append(diagnose(item, corpus_rows[item['tipo']][item['guid']], client, cache))
    finally:
        client.session.close()
        if any(hashlib.sha256(path.read_bytes()).digest() != value for path, value in before.items()):
            raise ValueError("Corpus/fila mudou durante o diagnóstico")
    if args.write_csv:
        with output.open("w", encoding="utf-8-sig", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=FIELDS)
            writer.writeheader()
            writer.writerows(results)
        with output.open(encoding="utf-8-sig", newline="") as stream:
            if list(csv.DictReader(stream)) != [{k: '' if v is None else str(v) for k, v in row.items()} for row in results]:
                raise ValueError("CSV gravado difere do diagnóstico")
        print(f"CSV: {output.name} | {len(results)} registros")
    print(json.dumps(dict(Counter(row['padrao'] for row in results)), ensure_ascii=True))
    if args.limit:
        print(json.dumps(results, ensure_ascii=True))
    return results


if __name__ == "__main__":
    main()
