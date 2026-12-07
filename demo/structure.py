from __future__ import annotations

from collections import Counter
from dataclasses import asdict, dataclass
from datetime import date, datetime
import hashlib
import json
from pathlib import Path
import re
import uuid
from xml.etree import ElementTree as ET
import zipfile

from documents import W, detect_format, paragraph_text
from llm import ChatError
from storage import source_identity


ROLES = ("body", "revision_history", "approval_cover", "table_of_contents", "references", "unknown")
LABELS = {
    "body": ("purpose", "scope", "procedure", "procedures", "responsibilities", "definitions",
             "requirements", "process", "instructions", "objective", "objectives", "introduction"),
    "revision_history": ("revision history", "revision record", "revision records", "change history", "history of changes"),
    "approval_cover": ("approvals", "approval", "approval page", "cover page", "document approval"),
    "table_of_contents": ("table of contents", "contents"),
    "references": ("references", "reference documents", "related documents", "bibliography"),
}
STYLE_ROLES = {
    "revlist": "revision_history", "revisionhistory": "revision_history",
    "revtablecell": "revision_history", "revtablecellhead": "revision_history",
    "signature": "approval_cover", "signature1": "approval_cover",
    "body": "body", "bodytext": "body", "bodytextindent": "body",
    "bibliography": "references",
}
OFFSETS = "Python Unicode code points in the immutable block text; zero-based, start inclusive, end exclusive."


@dataclass(frozen=True)
class StructurePolicy:
    version: str = "structure-v1"


def digest(value: object) -> str:
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()


def reference(block: dict) -> dict:
    return {"block_id": block["id"], "start": 0, "end": len(block["text"])}


def identity(document: dict, policy: StructurePolicy, native: bool) -> dict:
    blocks = document["blocks"]
    if not blocks or any(not isinstance(b.get("id"), str) or not isinstance(b.get("text"), str) for b in blocks):
        raise ChatError("Structure needs nonempty immutable blocks with string identities and text.", 422)
    if len({b["id"] for b in blocks}) != len(blocks):
        raise ChatError("Duplicate immutable block IDs cannot be mapped safely.", 422)
    source = asdict(source_identity(document))
    source.update(object_id=document.get("provenance", {}).get("object_id"), document_id=document["id"])
    return {
        "source": source,
        "representation": {
            "parser": document.get("extractor_version", "unknown"),
            "sha256": digest({name: document.get(name) for name in ("blocks", "format", "extractor_version", "stats", "warnings")}),
        },
        "policy": {**asdict(policy), "rules_sha256": digest([LABELS, STYLE_ROLES, OFFSETS])},
        "metadata_mode": "verified_original" if native else "retained_only",
    }


def label_role(text: str) -> tuple[str | None, str]:
    label = re.sub(r"^\s*(?:\d+(?:\.\d+)*[.)]?|[IVX]+[.)])\s+", "", text, flags=re.I)
    label = " ".join(label.strip(" \t:：.").casefold().split())
    return next((role for role, labels in LABELS.items() if label in labels), None), label


def style_role(style: str) -> str | None:
    key = re.sub(r"[^a-z0-9]", "", style.casefold())
    if re.fullmatch(r"toc[1-9]?", key):
        return "table_of_contents"
    return STYLE_ROLES.get(key)


def heading_level(style: str) -> int | None:
    match = re.fullmatch(r"heading\s*([1-9])", style, re.I)
    return int(match[1]) if match else None


def _docx_metadata(body: bytes, blocks: list[dict]) -> list[dict]:
    import io
    with zipfile.ZipFile(io.BytesIO(body)) as archive:
        root = ET.fromstring(archive.read("word/document.xml"))
        styles = {}
        if "word/styles.xml" in archive.namelist():
            styles = {node.get(W + "styleId"): node for node in ET.fromstring(archive.read("word/styles.xml")).findall(W + "style")}

    def outline(node: ET.Element) -> tuple[int | None, list[dict]]:
        direct = node.find(f"{W}pPr/{W}outlineLvl")
        if direct is not None:
            value = direct.get(W + "val", "")
            return (int(value) + 1 if value.isdigit() and int(value) < 9 else None), [{"kind": "paragraph_outline", "value": value}]
        selected = node.find(f"{W}pPr/{W}pStyle")
        selected_id = selected.get(W + "val", "") if selected is not None else ""
        current, visited = selected_id, set()
        while current and current not in visited:
            visited.add(current)
            definition = styles.get(current)
            if definition is None:
                break
            explicit = definition.find(f"{W}pPr/{W}outlineLvl")
            if explicit is not None:
                value = explicit.get(W + "val", "")
                return (int(value) + 1 if value.isdigit() and int(value) < 9 else None), [
                    {"kind": "style_outline", "style_id": selected_id, "defined_by": current, "value": value}]
            named = definition.find(W + "name")
            level = heading_level(current) or heading_level(named.get(W + "val", "") if named is not None else "")
            if level is not None:
                return level, [{"kind": "heading_style", "style_id": selected_id, "defined_by": current}]
            parent = definition.find(W + "basedOn")
            current = parent.get(W + "val", "") if parent is not None else ""
        level = heading_level(selected_id)
        return level, [{"kind": "retained_heading_style", "style_id": selected_id}] if level else []

    rows = []
    table_number = 0

    def walk(node: ET.Element, location: str = "Body", table: dict | None = None) -> None:
        nonlocal table_number
        if node.tag in {W + "del", W + "moveFrom"}:
            return
        if node.tag == W + "tbl":
            table_number += 1
            number = table_number
            for row_number, row in enumerate(node.findall(W + "tr"), 1):
                header = row.find(f"{W}trPr/{W}tblHeader")
                is_header = header is not None and header.get(W + "val", "1") not in {"0", "false", "off"}
                before = row.find(f"{W}trPr/{W}gridBefore")
                column = int(before.get(W + "val", "0")) if before is not None else 0
                for cell_number, cell in enumerate(row.findall(W + "tc"), 1):
                    span = cell.find(f"{W}tcPr/{W}gridSpan")
                    width = int(span.get(W + "val", "1")) if span is not None else 1
                    if width < 1:
                        raise ChatError("Invalid native table grid; no structural substitution was made.", 422)
                    walk(cell, f"Table {number} / row {row_number} / cell {cell_number}", {
                        "table_id": f"T{number:03d}", "row": row_number, "cell": cell_number,
                        "column_start": column, "column_end": column + width, "is_header": is_header,
                    })
                    column += width
            return
        if node.tag == W + "txbxContent":
            location += " / text box"
        if node.tag == W + "p":
            text = paragraph_text(node)
            if text:
                style = node.find(f"{W}pPr/{W}pStyle")
                level, evidence = outline(node)
                rows.append({"text": text, "location": location,
                             "style": style.get(W + "val", "") if style is not None else "",
                             "level": level, "heading_evidence": evidence, "table": table})
        for child in node:
            walk(child, location, table)

    main = root.find(W + "body")
    if main is None:
        raise ChatError("Native DOCX body is absent.", 422)
    walk(main)
    if len(rows) != len(blocks) or any(
        any(row[name] != block.get(name, "") for name in ("text", "style", "location")) for row, block in zip(rows, blocks)
    ):
        raise ChatError("Native DOCX paragraphs do not exactly match the retained representation.", 422)
    return rows


def _xlsx_metadata(path: Path, blocks: list[dict]) -> list[dict]:
    from openpyxl import load_workbook
    from openpyxl.utils import get_column_letter, column_index_from_string

    workbook = load_workbook(path, data_only=True, keep_links=False)
    formulas = None
    result = []
    try:
        formulas = load_workbook(path, data_only=False, keep_links=False)
        for sheet_index, sheet in enumerate(workbook.worksheets, 1):
            selected = [(i, b) for i, b in enumerate(blocks) if b.get("location_metadata", {}).get("sheet_index") == sheet_index]
            row_blocks = {b["location_metadata"]["row"]: b for _, b in selected}
            captions: dict[int, set[str]] = {}
            verified = True
            for _, block in selected:
                row = block["location_metadata"]["row"]
                if block["location_metadata"].get("sheet") != sheet.title or not block["text"].startswith(sheet.title + " | "):
                    raise ChatError("Native sheet identity does not match retained rows.", 422)
                projected = block["text"][len(sheet.title) + 3:]
                markers = list(re.finditer(r"(?:^| \| )([A-Z]+) \((.*?)\): ", projected))
                labels = {column_index_from_string(m[1]): m[2] for m in markers}
                cells = []
                for column, cell in enumerate(sheet[row], 1):
                    value = cell.value
                    formula = formulas[sheet.title].cell(row, column)
                    if value is None and formula.data_type == "f":
                        value = "[formula has no cached value: " + str(formula.value) + "]"
                    if value is not None:
                        if column not in labels:
                            verified = False
                            break
                        text = value.isoformat() if isinstance(value, (date, datetime)) else str(value)
                        cells.append(f"{get_column_letter(column)} ({labels[column]}): {' '.join(text.split())}")
                if " | ".join(cells) != projected:
                    verified = False
                for column, label in labels.items():
                    captions.setdefault(column, set()).add(label)
            associations = {}
            if verified:
                for column, labels in captions.items():
                    refs = []
                    if len(labels) == 1:
                        previous_row = 0
                        for label in next(iter(labels)).split(" > "):
                            matches = set()
                            for row in range(1, sheet.max_row + 1):
                                source_row, source_column = row, column
                                merged = next((r for r in sheet.merged_cells.ranges if r.min_row <= row <= r.max_row
                                               and r.min_col <= column <= r.max_col), None)
                                if merged:
                                    source_row, source_column = merged.min_row, merged.min_col
                                value = sheet.cell(source_row, source_column).value
                                if value is not None and str(value) == label:
                                    matches.add((source_row, source_column))
                            if len(matches) != 1:
                                refs = []
                                break
                            row, _ = matches.pop()
                            if row < previous_row or row not in row_blocks:
                                refs = []
                                break
                            previous_row = row
                            ref = reference(row_blocks[row])
                            if ref not in refs:
                                refs.append(ref)
                    associations[get_column_letter(column)] = {
                        "status": "inferred" if refs else "unknown", "header_refs": refs,
                        "evidence": "Exact retained header projection and unique ordered native/merged cell matches."
                        if refs else "Header labels are absent, ambiguous, or cannot be mapped to retained rows.",
                    }
            for position, block in selected:
                row = block["location_metadata"]["row"]
                tables = []
                for table in sheet.tables.values():
                    from openpyxl.utils.cell import range_boundaries
                    _, start, _, end = range_boundaries(table.ref)
                    if start <= row <= end:
                        tables.append(table.name)
                result.append({"position": position, "table": {
                    "table_id": tables[0] if len(tables) == 1 else None,
                    "sheet": sheet.title, "sheet_index": sheet_index, "row": row,
                    "header_status": "inferred" if associations and all(a["status"] == "inferred" for a in associations.values()) else "unknown",
                    "columns": associations,
                    "header_refs": list({r["block_id"]: r for a in associations.values() for r in a["header_refs"]}.values()),
                    "evidence": "Retained physical sheet/row metadata; native workbook read without saving.",
                }})
        if len(result) != len(blocks):
            raise ChatError("Not every retained sheet row maps to the native workbook.", 422)
        return [row["table"] for row in sorted(result, key=lambda row: row["position"])]
    finally:
        workbook.close()
        if formulas is not None:
            formulas.close()


def build_structure(document: dict, *, original: Path | None = None, policy: StructurePolicy = StructurePolicy()) -> dict:
    key = identity(document, policy, original is not None)
    blocks = document["blocks"]
    extension = document.get("format", Path(document["filename"]).suffix.lower())
    if extension not in {".docx", ".doc", ".xls", ".xlsx", ".pdf"}:
        raise ChatError("Unsupported retained format for structural mapping.", 422)
    native: list[dict] | None = None
    excel: list[dict] | None = None
    if original is not None:
        body = original.read_bytes()
        if hashlib.sha256(body).hexdigest() != document["sha256"]:
            raise ChatError("Original checksum differs from the immutable source; structure was not built.", 422)
        if detect_format(body, original.name) != extension:
            raise ChatError("Original format differs from the retained representation.", 422)
        if extension == ".docx":
            native = _docx_metadata(body, blocks)
        elif extension == ".xlsx":
            excel = _xlsx_metadata(original, blocks)
    limitations = [
        "Structural classifications are policy inferences, not independently labeled accuracy measurements.",
        "Mapping covers retained blocks only; it does not prove complete extraction or visual content coverage.",
        "Original parser options not retained in historical data are unknown; the exact representation digest is used.",
    ]
    if extension in {".doc", ".pdf"}:
        limitations.append("DOC/PDF hierarchy and semantic regions remain unknown; standalone labels are candidates only. No OCR, conversion or visual/table recovery.")
    if extension == ".xls":
        limitations.append("Legacy XLS uses retained physical sheet/row text only; native header associations, formatting and workbook structure are not inferred.")
    if original is None:
        limitations.append("Original metadata was not read; native style definitions and explicit table headers may be unavailable.")
    if extension == ".docx":
        limitations.append("Only retained DOCX body paragraphs are mapped; images, numbering, auxiliary text and visual layout are not reconstructed.")
    if extension == ".xlsx":
        limitations.append("Header links require unique native cell matches; repeated labels/ambiguous projections remain unknown. No banner or first-N-row exclusion.")
    view = {"schema_version": 1, "identity": key, "cache_key": digest(key), "offset_convention": OFFSETS,
            "blocks": [], "sections": [], "heading_candidates": [], "limitations": limitations}
    stack: list[dict] = []
    uncertain = False
    for index, block in enumerate(blocks):
        ref = reference(block)
        direct_role = style_role(block.get("style", "")) if extension == ".docx" else None
        named_role, label = label_role(block["text"])
        level = (native[index]["level"] if native else heading_level(block.get("style", ""))) if extension == ".docx" else None
        evidence = native[index]["heading_evidence"] if native else [{"kind": "retained_heading_style", "style_id": block.get("style", "")}]
        if level is not None and direct_role != "table_of_contents":
            while stack and stack[-1]["level"] >= level:
                stack.pop()["end"] = index
            role = named_role or (stack[-1]["role"] if stack else "unknown")
            section = {"id": "SEC:" + block["id"], "title": block["text"], "heading_ref": ref,
                       "level": level, "parent_id": stack[-1]["id"] if stack else None,
                       "path": [s["id"] for s in stack] + ["SEC:" + block["id"]],
                       "hierarchy_status": "known" if level == (stack[-1]["level"] + 1 if stack else 1) else "partial",
                       "role": role, "start": index, "end": len(blocks), "evidence": evidence}
            stack.append(section)
            view["sections"].append(section)
            uncertain = False
        elif named_role is not None and direct_role != "table_of_contents":
            view["heading_candidates"].append({
                "ref": ref, "label": label, "role_hint": named_role, "level": None,
                "status": "unknown", "confidence": "low",
                "evidence": [{"kind": "exact_standalone_label", "reason": "No trustworthy heading hierarchy or boundary in retained representation."}],
            })
            uncertain = True
        if direct_role is not None and direct_role != "body":
            role, basis = direct_role, [{"kind": "explicit_semantic_style", "style_id": block["style"], "scope": "this_block_only"}]
        elif extension == ".docx" and stack and stack[-1]["role"] != "unknown" and not uncertain:
            role, basis = stack[-1]["role"], [{"kind": "structural_section", "section_id": stack[-1]["id"], "label_role": stack[-1]["role"]}]
        elif direct_role == "body" and not uncertain:
            role, basis = "body", [{"kind": "explicit_body_style", "style_id": block["style"]}]
        else:
            role, basis = "unknown", [{"kind": "insufficient_structure", "reason": "No reliable semantic style/section boundary; lexical mentions do not classify a region."}]
        table = None
        if native and native[index]["table"] is not None:
            table = {**native[index]["table"]}
            headers = [(b, row["table"]) for b, row in zip(blocks, native)
                       if row["table"] and row["table"]["table_id"] == table["table_id"] and row["table"]["is_header"]]
            header_refs = [reference(b) for b, header in headers if header["column_start"] < table["column_end"] and header["column_end"] > table["column_start"]]
            table.update(
                header_refs=header_refs, header_status="explicit" if header_refs else "unknown",
                evidence="Native w:tblHeader and grid-column overlap; repeated-header semantics, not verified business labels.",
            )
        elif excel is not None:
            table = excel[index]
        elif extension == ".docx" and (match := re.fullmatch(r"Table (\d+) / row (\d+) / cell (\d+)(?: / text box)?", block.get("location", ""))):
            table = {"table_id": "T" + match[1].zfill(3), "row": int(match[2]), "cell": int(match[3]),
                     "header_refs": [], "header_status": "unknown", "evidence": "Retained location only; header metadata unavailable."}
        elif extension == ".xls":
            location = block.get("location_metadata", {})
            if (isinstance(location.get("sheet"), str) and type(location.get("sheet_index")) is int
                    and type(location.get("row")) is int):
                table = {name: location.get(name) for name in ("sheet", "sheet_index", "row")}
                table.update(
                    table_id=None, header_refs=[], header_status="unknown",
                    evidence="Retained physical sheet/row metadata only; native XLS header associations are unavailable.",
                )
        elif extension == ".xlsx":
            location = block.get("location_metadata", {})
            table = {name: location.get(name) for name in ("sheet", "sheet_index", "row")}
            table.update(table_id=None, header_refs=[], header_status="unknown", evidence="Retained row metadata only; header associations unavailable.")
        view["blocks"].append({
            "source_id": document["id"] + ":" + block["id"], "ref": ref,
            "section_path": [s["id"] for s in stack],
            "role": {"value": role, "confidence": "unknown" if role == "unknown" else "inferred", "evidence": basis},
            "table": table, "table_status": "mapped" if table else "unknown" if extension in {".doc", ".pdf", ".xls"} else "not_applicable",
        })
    for section in view["sections"]:
        section["block_refs"] = [reference(b) for b in blocks[section.pop("start"):section.pop("end")]]
    validate_structure(view, document)
    return view


def validate_structure(view: dict, document: dict) -> None:
    blocks = {b["id"]: b for b in document["blocks"]}
    observed = view["identity"]
    expected = identity(document, StructurePolicy(observed["policy"]["version"]), observed["metadata_mode"] == "verified_original")
    if observed != expected or view["cache_key"] != digest(expected):
        raise ChatError("Structure identity differs from source, representation or policy.", 422)

    def check(ref: dict) -> None:
        block = blocks.get(ref["block_id"])
        start, end = ref["start"], ref["end"]
        if (block is None or type(start) is not int or type(end) is not int or not 0 <= start <= end <= len(block["text"])):
            raise ChatError("Structure reference does not map to immutable block character boundaries.", 422)

    if view["offset_convention"] != OFFSETS or len(view["blocks"]) != len(blocks):
        raise ChatError("Structure mapping does not cover the exact immutable representation.", 422)
    for item, block in zip(view["blocks"], document["blocks"]):
        check(item["ref"])
        if item["ref"] != reference(block) or item["source_id"] != document["id"] + ":" + block["id"] or item["role"]["value"] not in ROLES:
            raise ChatError("Structure changes immutable block identity, order or scope.", 422)
        if item["table"]:
            for ref in item["table"]["header_refs"]:
                check(ref)
    sections = {s["id"]: s for s in view["sections"]}
    if len(sections) != len(view["sections"]):
        raise ChatError("Structure section identities must be unique.", 422)
    for section in sections.values():
        check(section["heading_ref"])
        refs = section["block_refs"]
        position = next(i for i, b in enumerate(document["blocks"]) if b["id"] == section["heading_ref"]["block_id"])
        if (not refs or refs != [reference(b) for b in document["blocks"][position:position + len(refs)]]
                or not section["path"] or section["path"][-1] != section["id"]
                or any(identity not in sections for identity in section["path"])):
            raise ChatError("Section ranges/paths do not map to ordered immutable blocks.", 422)
        for ref in refs:
            check(ref)
        parent = sections.get(section["parent_id"])
        if ((section["parent_id"] is not None and parent is None)
                or (section["path"][:-1] != parent["path"] if parent else len(section["path"]) != 1)
                or type(section["level"]) is not int or not 1 <= section["level"] <= 9
                or (parent and parent["level"] >= section["level"])):
            raise ChatError("Section ancestry is inconsistent with its native outline.", 422)
    for candidate in view["heading_candidates"]:
        check(candidate["ref"])
    for item in view["blocks"]:
        expected_path = [section["id"] for section in view["sections"] if item["ref"] in section["block_refs"]]
        if item["section_path"] != expected_path:
            raise ChatError("A structural path does not match the section's immutable block range.", 422)


def structure_metrics(view: dict) -> dict:
    counts = Counter(item["role"]["value"] for item in view["blocks"])
    return {
        "blocks": len(view["blocks"]), "roles": {role: counts[role] for role in ROLES},
        "confirmed_sections": len(view["sections"]), "heading_candidates": len(view["heading_candidates"]),
        "unknown_role_blocks": counts["unknown"],
        "partial_hierarchy_sections": sum(s["hierarchy_status"] == "partial" for s in view["sections"]),
        "unknown_table_header_blocks": sum(bool(b["table"]) and b["table"]["header_status"] == "unknown" for b in view["blocks"]),
        "unrecoverable_table_structure_blocks": sum(b["table_status"] == "unknown" for b in view["blocks"]),
        "mapped_blocks": len(view["blocks"]), "classification_quality": "unlabeled",
        "known_label_candidates": [{"label": c["label"], "block_id": c["ref"]["block_id"], "status": c["status"]}
                                   for c in view["heading_candidates"]],
    }


class StructureCache:
    def __init__(self, directory: Path):
        self.directory = directory

    def get_or_build(self, document: dict, *, original: Path | None = None,
                     policy: StructurePolicy = StructurePolicy(), rebuild: bool = False) -> dict:
        key = identity(document, policy, original is not None)
        path = self.directory / (digest(key) + ".json")
        if path.exists() and not rebuild:
            if original is not None and hashlib.sha256(original.read_bytes()).hexdigest() != document["sha256"]:
                raise ChatError("Original checksum differs from the cached structure identity.", 422)
            try:
                saved = json.loads(path.read_text(encoding="utf-8"))
                view = saved["view"]
                if saved["sha256"] != digest(view) or view["identity"] != key or view["cache_key"] != digest(key):
                    raise ChatError("Derived structure cache failed identity/checksum validation; rebuild explicitly.", 422)
                validate_structure(view, document)
                return view
            except (KeyError, ValueError, TypeError) as error:
                raise ChatError("Derived structure cache is malformed; rebuild explicitly.", 422) from error
        view = build_structure(document, original=original, policy=policy)
        self.directory.mkdir(parents=True, exist_ok=True)
        temporary = path.with_suffix("." + uuid.uuid4().hex + ".tmp")
        try:
            temporary.write_text(json.dumps({"sha256": digest(view), "view": view}, ensure_ascii=False, sort_keys=True), encoding="utf-8")
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)
        return view
