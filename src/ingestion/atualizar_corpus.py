"""Atualiza somente GUIDs faltantes; padrão dry-run, grava apenas com --apply.

python -m src.ingestion.atualizar_corpus --types AC --limit 1
python -m src.ingestion.atualizar_corpus --types AC --limit 1 --apply

JSONL recebe novas linhas. Arrays JSON recebem inserções antes do fechamento,
sem serializar novamente os registros anteriores. Cada arquivo tem backup
antes da primeira alteração. Índices derivados existentes são só reportados.
"""

from __future__ import annotations

import argparse
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import re
import shutil
from urllib.parse import urlsplit

from src.ingestion import capture_nprm, capture_part25, capture_sc
from src.ingestion import download_ac, download_elos, download_exemptions
from src.ingestion import fix_policies_meta
from src.ingestion.descartes_drs import FAR_DESCARTES_CONHECIDOS, excluded_guids
from src.ingestion.drs_client import DRSClient
from src.ingestion.inventario_drs import LOCAL_SOURCES, filters_for, normalize_guid
from utils.config import get_config


# metadata, index, campo GUID, pasta de arquivos, campo de texto.
FORMATS = {
    "AC": ("ac_metadata.json", "ac_index.jsonl", "doc_guid", "ac_raw", "conteudo_ac"),
    "ELOS": ("elos_metadata.json", "elos_index.jsonl", "guid", "elos_raw", "conteudo_elos"),
    "AIR_POLICY": ("policies_metadata.json", "policies_index.jsonl", "doc_guid", "policies_raw", "conteudo_policy"),
    "EXEMPTION": ("exemptions_metadata.json", "exemptions_index.jsonl", "guid", "exemptions_raw", "conteudo_exemption"),
    "SCFINAL": (None, "sc_sections.jsonl", "doc_guid", None, None),
    "NPRM": (None, "nprm.jsonl", "doc_guid", None, None),
    "FAR": (None, "far_sections.jsonl", "doc_guid", None, None),
}
RAW_SOURCES = {
    "AC": "ac_raw.json", "AIR_POLICY": "policies_raw.json",
    "SCFINAL": "sc_raw.json", "NPRM": "nprm_raw.json", "FAR": "far_part25_raw.json",
}
DERIVED = {
    "SCFINAL": ["sc_index.jsonl"],
    "NPRM": ["relacoes_far_nprm.jsonl"],
    "FAR": ["far_catalog.jsonl", "far_relacoes.jsonl", "relacoes_far_nprm.jsonl"],
}


def load_records(path: Path) -> list[dict]:
    if not path.exists():
        return []
    with path.open(encoding="utf-8-sig") as stream:
        rows = ([json.loads(line) for line in stream if line.strip()]
                if path.suffix == ".jsonl" else json.load(stream))
    if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
        raise ValueError(f"{path.name}: esperado array de registros ou JSONL")
    return rows


def by_guid(rows: list[dict], field: str) -> dict[str, dict]:
    result = {}
    for row in rows:
        guid = normalize_guid(row.get(field))
        if guid in result and result[guid] != row:
            raise ValueError(f"GUID duplicado com registros diferentes: {guid}")
        result[guid] = row
    return result


def append_records(path: Path, rows: list[dict], backup_dir: Path) -> None:
    """Mantém o prefixo existente intacto, inclusive espaços e registros antigos."""
    if not rows:
        return
    original = path.read_bytes() if path.exists() else b""
    if path.suffix == ".jsonl":
        load_records(path)  # Não acrescentar dados a um índice inválido.
        addition = (b"\n" if original and not original.endswith(b"\n") else b"")
        addition += "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows).encode("utf-8")
        position = len(original)
    else:
        previous = load_records(path)
        closing = len(original.rstrip()) - 1
        if original and original[closing:closing + 1] != b"]":
            raise ValueError(f"{path.name}: array JSON sem fechamento")
        entries = ",\n".join(
            "\n".join("  " + line for line in json.dumps(row, ensure_ascii=False, indent=2).splitlines())
            for row in rows
        ).encode("utf-8")
        addition = (b",\n" if previous else b"\n") + entries + b"\n"
        position = closing if original else 1
        addition += original[closing:] if original else b"]\n"
    if path.exists():
        backup_dir.mkdir(parents=True, exist_ok=True)
        backup = backup_dir / path.name
        if not backup.exists():
            shutil.copy2(path, backup)
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists() and path.suffix != ".jsonl":
        path.write_bytes(b"[")
    with path.open("r+b" if path.exists() else "w+b") as stream:
        stream.seek(position)
        stream.write(addition)


def joined(value):
    if isinstance(value, list):
        values = [str(v) for v in value if v not in (None, "", "_EMPTY_")]
        return " | ".join(values) or None
    return value if value not in (None, "", "_EMPTY_") else None


def old_date(value):
    if not value:
        return None
    try:
        return datetime.strptime(value, "%Y-%m-%d").strftime("%m/%d/%Y")
    except ValueError:
        return value


def legacy_meta(kind: str, raw: dict) -> dict:
    """Adapta a API aos builders originais que antes recebiam linhas XLSX."""
    guid = raw["documentGuid"]
    document_url = raw.get("documentURL")
    versioned = urlsplit(document_url).path.rsplit("/", 1)[-1] if document_url else guid
    file_id = DRSClient.file_id(raw)
    common = {
        "guid": versioned,
        "Service/Office": joined(raw.get("drs:documentOwner")),
        "Office of Primary Responsibility": joined(raw.get("drs:primaryRespOffice")),
        "CAR Reference": joined(raw.get("drs:CARReference")),
        "SFAR Reference": joined(raw.get("drs:SFARReference")),
    }
    if kind == "ELOS":
        rec = {**common, "finding_number": raw.get("drs:documentNumber"),
               "Subject": raw.get("drs:title"), "Status": raw.get("drs:status"),
               "CFR Part Reference": joined(raw.get("drs:partNumber")),
               "CFR Section Reference": joined(raw.get("drs:sectionNumber")),
               "CFR Subpart/Appendix Reference": joined(raw.get("drs:subPart")),
               "Document Issue Date": old_date(raw.get("drs:elosDate")),
               "Applicant": joined(raw.get("drs:elosApplicant")),
               "Make": joined(raw.get("drs:elosMake")),
               "Model/Series": joined(raw.get("drs:elosModel")),
               "AB Reference": joined(raw.get("drs:ABReference")),
               "AD Reference": joined(raw.get("drs:ADReference")),
               "Exemption Reference": joined(raw.get("drs:EXReference")),
               "Comments": raw.get("drs:comments")}
        meta = download_elos.build_meta(rec, file_id, raw.get("mainDocumentFileName"))
        meta = {key: None if value == "" else value for key, value in meta.items()}
    else:
        rec = {**common, "exemption_number": raw.get("drs:documentNumber"),
               "Regulation/CFR Reference": joined(raw.get("drs:exemptionRegulationDescription")),
               "Company Name": joined(raw.get("drs:exemptionCompanyName")),
               "Disposition": joined(raw.get("drs:exemptionDisposition")),
               "Expiration Date": old_date(raw.get("drs:exemptionExpireDate")),
               "Effective Date": old_date(raw.get("drs:exemptionEffectiveDate")),
               "Docket Number": joined(raw.get("drs:docketNumber")),
               "Petitioner Name": joined(raw.get("drs:exemptionPetitionerName")),
               "Equipment": joined(raw.get("drs:exemptionEquipmentDesc")),
               "Petition Date": old_date(raw.get("drs:exemptionPetitionDate"))}
        meta = download_exemptions.build_meta(rec, file_id, raw.get("mainDocumentFileName"))
    meta["source_url"] = document_url
    return meta


def find_documents(kind: str, wanted: set[str], client: DRSClient, cfg: dict) -> dict:
    if not wanted:
        return {}
    paths = cfg["paths"]
    cached = []
    if kind == "EXEMPTION":
        cached = [paths["processed_dir"] / name for name in
                  ("exemptions_all_drs.json", "exemptions_part25_drs.json")]
    elif kind in RAW_SOURCES:
        cached = [paths["corpus_dir"] / RAW_SOURCES[kind]]
    result = {}
    for path in cached:
        for raw in load_records(path):
            guid = normalize_guid(raw.get("documentGuid"))
            if guid in wanted:
                result[guid] = raw
        if result.keys() >= wanted:
            return result
    print(f"{kind}: consultando metadados para {len(wanted - result.keys())} GUIDs", flush=True)
    for raw in client.iter_documents(kind, filters=filters_for(kind)):
        guid = normalize_guid(raw.get("documentGuid"))
        if guid in wanted:
            result[guid] = raw
        if result.keys() >= wanted:
            break
    return result


def file_stem(kind: str, raw: dict, meta: dict) -> str:
    name = (meta["finding_number"] if kind == "ELOS" else
            re.sub(r"\s+", "_", meta["exemption_number"].strip()) if kind == "EXEMPTION" else
            raw["documentGuid"])
    if not name or re.search(r'[<>:"/\\|?*]', name) or name in (".", ".."):
        raise ValueError(f"Nome de arquivo inválido: {name!r}")
    return name


def extract_text(path: Path, cfg: dict) -> str:
    text = (download_ac.extract_pdf_text(path) if path.suffix == ".pdf"
            else download_ac.extract_html_text(path.read_bytes()))
    if not text.strip():
        fix_policies_meta.POPPLER_PATH = str(cfg["ocr"]["poppler_path"])
        fix_policies_meta.TESS_CMD = str(cfg["ocr"]["tesseract_cmd"])
        text = fix_policies_meta.ocr_pdf(path)
    if not text.strip():
        raise ValueError(f"Texto vazio após extração e OCR: {path.name}")
    return text


def download_text(kind, raw, meta, existing, client, cfg):
    folder = cfg["paths"]["corpus_dir"] / FORMATS[kind][3]
    stem = file_stem(kind, raw, meta)
    # Em ELOS, desambiguar o finding pelo GUID; manter o PDF anterior intacto.
    number_field = "finding_number" if kind == "ELOS" else "exemption_number"
    if kind in ("ELOS", "EXEMPTION"):
        for old in existing:
            if (old.get(number_field) == meta[number_field]
                    and normalize_guid(old["guid"]) != normalize_guid(meta["guid"])):
                if kind != "ELOS":
                    raise ValueError(f"Colisão de nome {stem}: pertence a outro GUID")
                guid = raw["documentGuid"]
                if not re.fullmatch(r"[A-Za-z0-9_.-]+", guid):
                    raise ValueError(f"GUID inválido para nome de arquivo: {guid!r}")
                stem += "_" + guid
                break
    for suffix in (".pdf", ".html"):
        path = folder / (stem + suffix)
        if path.exists():
            return extract_text(path, cfg), path
    file_id = client.file_id(raw)
    if not file_id:
        raise ValueError("Documento sem URL de download")
    response = client._request("GET", f"download/{file_id}")
    try:
        content = response.content
        if content.startswith(b"%PDF"):
            suffix = ".pdf"
        elif ("html" in response.headers.get("Content-Type", "").lower()
              or content.lstrip().lower().startswith((b"<!doctype html", b"<html"))):
            if kind == "ELOS":
                raise ValueError("ELOS não retornou PDF")
            suffix = ".html"
        else:
            raise ValueError("Download não é PDF nem HTML")
    finally:
        response.close()
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / (stem + suffix)
    # Escrita exclusiva: não substituir arquivos existentes.
    with path.open("xb") as stream:
        stream.write(content)
    return extract_text(path, cfg), path


def build_record(kind, raw, existing):
    if kind == "AC":
        return download_ac.parse_doc(raw)
    if kind == "AIR_POLICY":
        return fix_policies_meta.parse_doc(raw)
    if kind in ("ELOS", "EXEMPTION"):
        return legacy_meta(kind, raw)
    if kind == "SCFINAL":
        doc = capture_sc.build_doc(raw)
        if doc is None:
            raise ValueError("SC sem número")
        return doc
    if kind == "NPRM":
        return {key: value for key, value in capture_nprm.build_doc(raw).items()
                if not key.startswith("_len")}
    doc, reason = capture_part25.build_doc(raw)
    if doc is None:
        raise ValueError(f"FAR rejeitado pelo capturador: {reason}")
    if any(old["_id"].split("#")[0] == doc["_id"] for old in existing):
        doc["_id"] += f"#{doc['effective_date'] or 'na'}"
    doc.pop("_eff_for_id", None)
    capture_part25.enrich_container_names(existing + [doc])
    if any(old["_id"] == doc["_id"] for old in existing):
        raise ValueError(f"Colisão de _id FAR: {doc['_id']}")
    return doc


def nprm_changes(existing, new, dockets, report):
    combined = deepcopy(existing) + new
    capture_nprm.mark_followups(combined)
    old_by_guid = by_guid(existing, "doc_guid")
    for row in combined:
        old = old_by_guid.get(normalize_guid(row["doc_guid"]))
        if old is not None and old["is_followup"] != row["is_followup"]:
            report["avisos"].append({"tipo": "NPRM", "doc_guid": row["doc_guid"],
                                     "is_followup_existente": old["is_followup"],
                                     "is_followup_calculado": row["is_followup"]})
    old_dockets = {row["_id"]: row for row in dockets}
    affected = {row["docket"] for row in new}
    additions = []
    for docket in capture_nprm.build_dockets(combined):
        if docket["_id"] not in affected:
            continue
        if docket["_id"] not in old_dockets:
            additions.append(docket)
        elif old_dockets[docket["_id"]] != docket:
            report["avisos"].append({"tipo": "NPRM", "docket_existente_desatualizado": docket["_id"]})
    return additions


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--types", default=",".join(LOCAL_SOURCES))
    parser.add_argument("--limit", type=int, help="Máximo de candidatos por tipo")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--apply", action="store_true")
    mode.add_argument("--dry-run", action="store_true", help="Padrão; não grava nenhum arquivo")
    args = parser.parse_args(argv)
    kinds = list(dict.fromkeys(value.strip().upper() for value in args.types.split(",")))
    if any(kind not in FORMATS for kind in kinds):
        parser.error("--types aceita: " + ",".join(LOCAL_SOURCES))
    if args.limit is not None and args.limit < 1:
        parser.error("--limit deve ser maior que zero")
    cfg = get_config()
    corpus = cfg["paths"]["corpus_dir"]
    processed = cfg["paths"]["processed_dir"]
    stamp = datetime.now(timezone(timedelta(hours=-3))).strftime("%Y%m%d_%H%M%S_%f")
    backup_dir = processed / f"backup_{stamp}"
    report = {"modo": "apply" if args.apply else "dry-run", "tipos": {},
              "avisos": [], "campos_sem_fonte": [], "descartes_conhecidos": [],
              "indices_potencialmente_desatualizados": [], "registros": []}
    client = DRSClient(cfg)
    try:
        for kind in kinds:
            stats = {"baixados": 0, "planejados": 0, "pulados": 0, "erros": []}
            report["tipos"][kind] = stats
            meta_name, index_name, field, _, text_field = FORMATS[kind]
            try:
                inventory = json.loads((processed / f"inventario_faltantes_{kind}.json").read_text(encoding="utf-8"))
                wanted = list(dict.fromkeys(normalize_guid(guid) for guid in inventory["faltantes"]))
                wanted = wanted[:args.limit]
                meta_rows = load_records(corpus / meta_name) if meta_name else []
                index_rows = load_records(corpus / index_name)
                meta_by_id = by_guid(meta_rows, field)
                index_by_id = by_guid(index_rows, field)
                print(f"{kind}: sobrando={len(inventory.get('sobrando', []))} (só reportado)")
                candidates = []
                for guid in wanted:
                    if guid in excluded_guids(cfg, kind):
                        report['descartes_conhecidos'].append({'doc_guid': guid, 'motivo': 'Exclusão manual no config'})
                        stats['pulados'] += 1
                    elif kind == "FAR" and guid in FAR_DESCARTES_CONHECIDOS:
                        report["descartes_conhecidos"].append({"doc_guid": guid, "motivo": FAR_DESCARTES_CONHECIDOS[guid]})
                        stats["pulados"] += 1
                    elif guid in index_by_id and (not meta_name or guid in meta_by_id):
                        stats["pulados"] += 1
                    else:
                        candidates.append(guid)
                # Um índice já completo também permite reparar metadata ausente sem rede.
                need_api = set(candidates) - index_by_id.keys()
                raw_by_id = find_documents(kind, need_api, client, cfg)
                pending = []
                for guid in candidates:
                    try:
                        if guid in index_by_id:
                            record = {k: v for k, v in index_by_id[guid].items() if k != text_field}
                            raw = None
                        else:
                            if guid not in raw_by_id:
                                raise ValueError("GUID não encontrado no DRS/cache")
                            raw = raw_by_id[guid]
                            record = build_record(kind, raw, deepcopy(index_rows) + [r for _, _, r in pending])
                            if meta_name and guid in meta_by_id:
                                if meta_by_id[guid] != record:
                                    report["avisos"].append({"tipo": kind, "doc_guid": guid,
                                        "metadata_existente_preservado": True})
                                record = deepcopy(meta_by_id[guid])
                        if normalize_guid(record.get(field)) != guid:
                            raise ValueError("GUID transformado difere do solicitado")
                        if kind == "ELOS":
                            report["campos_sem_fonte"].append({"tipo": kind, "doc_guid": guid,
                                "campos": [k for k, v in record.items() if v is None]})
                        pending.append((guid, raw, record))
                    except Exception as exc:
                        stats["erros"].append({"doc_guid": guid, "erro": str(exc)})
                dockets = load_records(corpus / "nprm_dockets.jsonl") if kind == "NPRM" else []
                if kind == "NPRM":
                    nprm_changes(index_rows, [record for _, _, record in pending], dockets, report)
                successful = []
                for guid, raw, record in pending:
                    try:
                        stats["planejados"] += 1
                        print(f"{kind}: {guid} | {record.get('ac_number') or record.get('title') or record.get('subject')}")
                        full_record = dict(record)
                        content_path = None
                        if args.apply:
                            if guid in index_by_id:
                                full_record = index_by_id[guid]
                            elif text_field:
                                text, content_path = download_text(
                                    kind, raw, record, meta_rows + index_rows + successful, client, cfg)
                                if kind == "ELOS":
                                    record["doc_name"] = content_path.name
                                    full_record.update(record)
                                full_record[text_field] = text
                            # Preparar backups de todos os arquivos do par antes do append.
                            for name in (meta_name, index_name):
                                if name and (corpus / name).exists():
                                    backup_dir.mkdir(parents=True, exist_ok=True)
                                    if not (backup_dir / name).exists():
                                        shutil.copy2(corpus / name, backup_dir / name)
                            if meta_name and guid not in meta_by_id:
                                append_records(corpus / meta_name, [record], backup_dir)
                                meta_by_id[guid] = record
                            if guid not in index_by_id:
                                append_records(corpus / index_name, [full_record], backup_dir)
                                index_by_id[guid] = full_record
                            stats["baixados"] += 1
                        successful.append(full_record)
                        report["registros"].append({"tipo": kind, "doc_guid": guid,
                            "registro": record, "campo_texto": text_field,
                            "caracteres_texto": len(full_record.get(text_field, "")) if text_field else None,
                            "arquivo": str(content_path.relative_to(corpus)) if content_path else None})
                    except Exception as exc:
                        stats["erros"].append({"doc_guid": guid, "erro": str(exc)})
                if kind == "NPRM" and successful:
                    docket_additions = nprm_changes(index_rows, successful, dockets, {"avisos": []})
                    if args.apply:
                        append_records(corpus / "nprm_dockets.jsonl", docket_additions, backup_dir)
                if successful:
                    report["indices_potencialmente_desatualizados"].extend(DERIVED.get(kind, []))
                stats["sobrando_reportados"] = inventory.get("sobrando", [])
            except Exception as exc:
                stats["erros"].append({"erro": str(exc)})
            print(f"{kind}: baixados={stats['baixados']} | planejados={stats['planejados']} "
                  f"| pulados={stats['pulados']} | erros={len(stats['erros'])}", flush=True)
    finally:
        client.session.close()
    report["indices_potencialmente_desatualizados"] = sorted(set(report["indices_potencialmente_desatualizados"]))
    report["backup"] = str(backup_dir.relative_to(processed)) if backup_dir.exists() else None
    if args.apply:
        processed.mkdir(parents=True, exist_ok=True)
        report_path = processed / f"atualizacao_corpus_{stamp}.json"
        report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(f"Relatório: {report_path.name}")
    else:
        print("Dry-run: nenhum arquivo gravado; download/extração somente com --apply.")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return report


if __name__ == "__main__":
    result = main()
    if any(stats["erros"] for stats in result["tipos"].values()):
        raise SystemExit(1)
