"""Inventário DRS × corpus Part 25, sem alterar os arquivos do corpus.

Uso, a partir da raiz:
    python -m src.ingestion.inventario_drs --types AC --dry-run
    python -m src.ingestion.inventario_drs
    python -m src.ingestion.inventario_drs --ids --types AC,ELOS

O modo rápido consulta somente summary.totalItems (uma página por tipo),
exceto EXEMPTION: pagina sem filtro na API e seleciona Part 25 localmente.
O cache bruto completo fica em processed_dir/exemptions_all_drs.json;
o filtro é reaplicado nele e atualiza exemptions_part25_drs.json.
Faltantes e sobras exigem --ids.
"""

from __future__ import annotations

import argparse
import csv
import json
import re
from pathlib import Path

from src.ingestion.drs_client import DRSClient
from src.ingestion.descartes_drs import FAR_DESCARTES_CONHECIDOS, excluded_guids
from utils.config import get_config


# Arquivos e campos conferidos no corpus; cada registro representa um documento.
LOCAL_SOURCES = {
    "AC": ("ac_metadata.json", "doc_guid"),
    "ELOS": ("elos_metadata.json", "guid"),
    "SCFINAL": ("sc_sections.jsonl", "doc_guid"),
    "NPRM": ("nprm.jsonl", "doc_guid"),
    "AIR_POLICY": ("policies_metadata.json", "doc_guid"),
    "FAR": ("far_sections.jsonl", "doc_guid"),
    "EXEMPTION": ("exemptions_metadata.json", "guid"),
}
# Observado em far_part25_raw.json e validado com /FAR/filtered.
FAR_PART_25 = "Part 25 - AIRWORTHINESS STANDARDS: TRANSPORT CATEGORY AIRPLANES"
EXEMPTION_PART_25 = re.compile(r"^(Part\s*)?25([.\s(]|$)")
CSV_FIELDS = (
    "tipo", "drs_part25", "local", "faltando", "sobrando", "escopo",
    "arquivo_local", "campo_local",
    "descartes_conhecidos",
)


def filters_for(doctype: str) -> dict | None:
    if doctype == "EXEMPTION":
        return None
    if doctype == "FAR":
        return {"drs:partNumberDescription": [FAR_PART_25]}
    return {"drs:partNumber": ["Part 25"]}


def normalize_guid(value: str) -> str:
    """Alinha GUIDs do corpus aos documentGuid do DRS, sem usar números/PDFs."""
    if not isinstance(value, str) or not value.strip():
        raise ValueError("GUID ausente ou inválido")
    return re.sub(r"\.\d{4}$", "", value.strip()).upper()


def read_local(path: Path, field: str) -> tuple[int, set[str]]:
    with path.open(encoding="utf-8-sig") as stream:
        if path.suffix == ".jsonl":
            records = [json.loads(line) for line in stream if line.strip()]
        else:
            records = json.load(stream)
    if not isinstance(records, list):
        raise ValueError(f"{path.name}: esperado array JSON ou registros JSONL")
    identifiers = set()
    for index, record in enumerate(records, start=1):
        try:
            identifiers.add(normalize_guid(record[field]))
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError(
                f"{path.name}: registro {index}, campo {field} ausente ou inválido"
            ) from exc
    if len(identifiers) != len(records):
        print(f"{path.name}: {len(records)} registros / "
              f"{len(identifiers)} GUIDs únicos", flush=True)
    return len(records), identifiers


def read_drs(client: DRSClient, doctype: str,
             with_ids: bool) -> tuple[int, set[str] | None]:
    offset = 0
    page_number = 1
    total = None
    identifiers = set()
    while True:
        slow = " (NPRM pode levar ~36 s/página)" if doctype == "NPRM" else ""
        print(f"{doctype}: consultando página {page_number}, offset={offset}{slow}",
              flush=True)
        page = client.list_page(doctype, offset=offset, filters=filters_for(doctype))
        page_total = page["summary"]["totalItems"]
        if total is None:
            total = page_total
        elif total != page_total:
            raise ValueError(f"{doctype}: total DRS mudou durante a paginação; repita")
        if not with_ids:
            return total, None
        documents = page["documents"]
        for index, doc in enumerate(documents, start=offset + 1):
            try:
                identifiers.add(normalize_guid(doc["documentGuid"]))
            except (KeyError, TypeError, ValueError) as exc:
                raise ValueError(
                    f"{doctype}: documento {index} sem documentGuid válido"
                ) from exc
        offset += len(documents)
        print(f"{doctype}: {offset}/{total} registros recebidos", flush=True)
        if not page["summary"]["hasMoreItems"]:
            if offset != total:
                raise ValueError(f"{doctype}: paginação incompleta ({offset}/{total})")
            if len(identifiers) != offset:
                print(f"{doctype}: {offset} registros / "
                      f"{len(identifiers)} GUIDs únicos no DRS", flush=True)
            return total, identifiers
        if not documents or offset >= total:
            raise ValueError(f"{doctype}: paginação inconsistente ({offset}/{total})")
        page_number += 1


def is_exemption_part25(doc: dict) -> bool:
    values = doc.get("drs:exemptionRegulationDescription")
    if not isinstance(values, list):
        values = [values]
    return any(isinstance(value, str) and EXEMPTION_PART_25.match(value)
               for value in values)


def read_exemptions(client: DRSClient, cache_path: Path,
                    with_ids: bool, dry_run: bool) -> tuple[int, set[str] | None]:
    all_cache_path = cache_path.with_name("exemptions_all_drs.json")
    if all_cache_path.exists():
        with all_cache_path.open(encoding="utf-8-sig") as stream:
            all_documents = json.load(stream)
        if not isinstance(all_documents, list) or any(
            not isinstance(doc, dict) for doc in all_documents
        ):
            raise ValueError("Cache bruto EXEMPTION inválido: esperado array de documentos")
        selected = [doc for doc in all_documents if is_exemption_part25(doc)]
        print(f"EXEMPTION: cache bruto carregado, {len(all_documents)} registros; "
              f"{len(selected)} Part 25", flush=True)
    else:
        # O cache filtrado anterior pode ter sido produzido com outro regex.
        # Só o bruto completo permite reaplicar o filtro sem perder documentos.
        all_documents = []
        selected = []
        offset = 0
        page_number = 1
        total = None
        while True:
            print(f"EXEMPTION: consultando página {page_number}, offset={offset}",
                  flush=True)
            page = client.list_page("EXEMPTION", offset=offset, filters=None)
            page_total = page["summary"]["totalItems"]
            if total is None:
                total = page_total
            elif total != page_total:
                raise ValueError("EXEMPTION: total DRS mudou durante a paginação; repita")
            documents = page["documents"]
            all_documents.extend(documents)
            selected.extend(doc for doc in documents if is_exemption_part25(doc))
            offset += len(documents)
            print(f"EXEMPTION: página {page_number}, {offset}/{total} registros "
                  f"recebidos; {len(selected)} Part 25", flush=True)
            if not page["summary"]["hasMoreItems"]:
                if offset != total:
                    raise ValueError(f"EXEMPTION: paginação incompleta ({offset}/{total})")
                break
            if not documents or offset >= total:
                raise ValueError(f"EXEMPTION: paginação inconsistente ({offset}/{total})")
            page_number += 1
    try:
        identifiers = {normalize_guid(doc["documentGuid"]) for doc in selected}
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError("EXEMPTION: documento Part 25 sem documentGuid válido") from exc
    if len(identifiers) != len(selected):
        print(f"EXEMPTION: {len(selected)} registros / "
              f"{len(identifiers)} GUIDs únicos", flush=True)
    if not dry_run:
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        caches = [(cache_path, selected)]
        if not all_cache_path.exists():
            caches.insert(0, (all_cache_path, all_documents))
        for path, documents in caches:
            temporary = path.with_suffix(".json.tmp")
            temporary.write_text(json.dumps(documents, ensure_ascii=False, indent=2) + "\n",
                                 encoding="utf-8")
            temporary.replace(path)
            print(f"EXEMPTION: cache gravado em {path.name}", flush=True)
    return len(selected), identifiers if with_ids else None


def print_table(rows: list[dict]) -> None:
    table = [["tipo", "DRS Part 25", "local", "faltando", "sobrando"]]
    for row in rows:
        drs = str(row["drs_part25"])
        table.append([
            row["tipo"], drs, str(row["local"]),
            str(row["faltando"]) if row["faltando"] is not None else "não apurado",
            str(row["sobrando"]) if row["sobrando"] is not None else "não apurado",
        ])
    widths = [max(len(row[i]) for row in table) for i in range(5)]
    print()
    for index, row in enumerate(table):
        print(" | ".join(value.ljust(width) for value, width in zip(row, widths)))
        if index == 0:
            print("-+-".join("-" * width for width in widths))
    if any(row["faltando"] is None for row in rows):
        print("Use --ids para apurar faltantes e sobras por GUID; "
              "a diferença de totais não identifica documentos.")
    if any(row["tipo"] == "EXEMPTION" for row in rows):
        print(f"EXEMPTION: API sem filtro; Part 25 filtrado localmente por "
              f"{EXEMPTION_PART_25.pattern}.")


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--types", default=",".join(LOCAL_SOURCES),
                        help="Tipos separados por vírgula (padrão: todos)")
    parser.add_argument("--ids", action="store_true",
                        help="Pagina todos os documentos e compara GUIDs")
    parser.add_argument("--dry-run", action="store_true",
                        help="Consulta e mostra o resultado sem gravar CSV/JSON")
    args = parser.parse_args(argv)
    doctypes = list(dict.fromkeys(item.strip().upper() for item in args.types.split(",")))
    if any(item not in LOCAL_SOURCES for item in doctypes):
        parser.error("--types aceita somente: " + ",".join(LOCAL_SOURCES))

    cfg = get_config()
    corpus_dir = cfg["paths"]["corpus_dir"]
    processed_dir = cfg["paths"]["processed_dir"]
    # Lê e valida todos os arquivos selecionados antes de consultar o DRS.
    local = {
        kind: read_local(corpus_dir / LOCAL_SOURCES[kind][0], LOCAL_SOURCES[kind][1])
        for kind in doctypes
    }
    client = DRSClient(cfg)
    rows = []
    comparisons = []
    try:
        for kind in doctypes:
            count, local_ids = local[kind]
            if kind == "EXEMPTION":
                total, remote_ids = read_exemptions(
                    client, processed_dir / "exemptions_part25_drs.json",
                    args.ids, args.dry_run,
                )
            else:
                total, remote_ids = read_drs(client, kind, args.ids)
            scope = "Part 25 (filtro local)" if kind == "EXEMPTION" else "Part 25"
            row = dict(zip(CSV_FIELDS, (
                kind, total, count, None, None, scope, *LOCAL_SOURCES[kind], None,
            )))
            if remote_ids is not None:
                discarded = (remote_ids & FAR_DESCARTES_CONHECIDOS.keys()
                             if kind == "FAR" else set())
                discarded |= remote_ids & excluded_guids(cfg, kind)
                row["descartes_conhecidos"] = len(discarded)
                remote_ids = remote_ids - discarded
                if discarded:
                    print(f"{kind}: {len(discarded)} descartes conhecidos; excluídos dos faltantes")
                missing = sorted(remote_ids - local_ids)
                extra = sorted(local_ids - remote_ids)
                row.update(faltando=len(missing), sobrando=len(extra))
                comparisons.append({
                    "tipo": kind, "escopo": scope,
                    "arquivo_local": row["arquivo_local"],
                    "campo_local": row["campo_local"],
                    "identificador_drs": "documentGuid",
                    "normalizacao": "GUID em maiúsculas, sem sufixo de versão .NNNN",
                    "total_drs": total, "total_local": count,
                    "faltantes": missing, "sobrando": extra,
                    "descartes_conhecidos": [
                        {"doc_guid": guid, "motivo": FAR_DESCARTES_CONHECIDOS.get(guid, 'Exclusão manual no config')}
                        for guid in sorted(discarded)
                    ],
                })
            rows.append(row)
    finally:
        client.session.close()

    print_table(rows)
    if args.dry_run:
        print("Dry-run: nenhum arquivo gravado.")
        return
    processed_dir.mkdir(parents=True, exist_ok=True)
    csv_path = processed_dir / "inventario_drs.csv"
    with csv_path.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=CSV_FIELDS)
        writer.writeheader()
        writer.writerows(rows)
    for comparison in comparisons:
        path = processed_dir / f"inventario_faltantes_{comparison['tipo']}.json"
        path.write_text(json.dumps(comparison, ensure_ascii=False, indent=2) + "\n",
                        encoding="utf-8")
    print(f"CSV gravado: {csv_path.relative_to(processed_dir.parent)}")


if __name__ == "__main__":
    main()
