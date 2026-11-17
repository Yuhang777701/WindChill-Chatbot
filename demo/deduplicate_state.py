from __future__ import annotations

import argparse
from collections import defaultdict
from contextlib import closing
from copy import deepcopy
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import shutil
import sqlite3
import tempfile

from library import DocumentLibrary
from llm import ChatError
from state_config import state_directory


EXTENSIONS = {".doc", ".docx", ".xlsx", ".pdf"}


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def read_catalog(directory: Path) -> tuple[list[dict], set[tuple[str, str]], dict[str, dict]]:
    path = directory / "library" / "library.sqlite3"
    if not path.is_file():
        return [], set(), {}
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        records = [DocumentLibrary.record(row) for row in db.execute("SELECT * FROM documents")]
        deleted = {(row["origin"], row["object_id"]) for row in db.execute("SELECT * FROM deleted_objects")}
        retained = {}
        if db.execute("SELECT 1 FROM sqlite_master WHERE name='retained_documents'").fetchone():
            for row in db.execute("SELECT id, payload FROM retained_documents"):
                if hashlib.sha256(row["payload"].encode("utf-8")).hexdigest() != row["id"]:
                    raise ChatError("A retained document checksum failed; cleanup is not safe.", 422)
                retained[row["id"]] = json.loads(row["payload"])
    return records, deleted, retained


def snapshot_documents(data: dict, retained: dict[str, dict]) -> list[dict]:
    documents = []
    for document in [*data["parents"].values(), *data["children"]]:
        if "document_ref" in document:
            source = retained.get(document["document_ref"])
            if source is None or (
                document["block_ids"] != [block["id"] for block in source["blocks"]]
                or (document["number"], document["version"], document["sha256"]) != (
                    source["provenance"]["number"], source["provenance"]["version"], source["sha256"],
                )
            ):
                raise ChatError("A historical snapshot has unavailable block references; cleanup is not safe.", 422)
            document = {**source, "role": document["role"]}
        if document["sha256"] != document["provenance"]["sha256"]:
            raise ChatError("Historical source hashes disagree; cleanup is not safe.", 422)
        documents.append(document)
    return documents


def restored_snapshot(data: dict, retained: dict[str, dict]) -> dict:
    documents = snapshot_documents(data, retained)
    result = deepcopy(data)
    count = len(data["parents"])
    result["parents"] = dict(zip(data["parents"], documents[:count]))
    result["children"] = documents[count:]
    return result


def snapshot_digest(data: dict) -> str:
    return hashlib.sha256(json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def validate_history(directory: Path, retained: dict[str, dict]) -> dict:
    from wrs_chat import CASE_ID

    snapshots = {}
    for path in (directory / "snapshots").glob("*.json"):
        data = restored_snapshot(json.loads(path.read_text(encoding="utf-8")), retained)
        if path.stem != data["case_id"]:
            raise ChatError("A historical snapshot filename/identity disagrees; cleanup is not safe.", 422)
        snapshots[path.stem] = data
    checked = 0
    referenced = set()
    for path in (directory / "conversations").glob("*.json"):
        session = json.loads(path.read_text(encoding="utf-8"))
        refs = {session.get("wrs_context", {}).get("snapshot_id")}
        refs.update(turn.get("snapshot_id") for turn in session["turns"])
        refs.discard(None)
        if refs - snapshots.keys():
            raise ChatError(f"Conversation {session['id']} references a missing historical snapshot. Cleanup stopped.", 422)
        if refs:
            referenced.add(session["id"])
            origins = {
                doc["provenance"]["origin"] for identity in refs
                for doc in [*snapshots[identity]["parents"].values(), *snapshots[identity]["children"]]
            }
            if len(origins) != 1:
                raise ChatError("Historical conversation source environment is ambiguous. Cleanup stopped.", 422)
            expected = CASE_ID + "-" + hashlib.sha256(next(iter(origins)).encode()).hexdigest()[:12]
            if session["case_id"] not in {CASE_ID, expected}:
                raise ChatError("Historical conversation identity disagrees with its source environment. Cleanup stopped.", 422)
        for turn in session["turns"]:
            if not turn.get("snapshot_id"):
                continue
            data = snapshots[turn["snapshot_id"]]
            documents = {doc["id"]: doc for doc in [*data["parents"].values(), *data["children"]]}
            for source in turn.get("sources", []):
                document = documents.get(source["document_id"])
                block = next((block for block in document["blocks"] if block["id"] == source["anchor"]), None) if document else None
                if (
                    block is None or source["id"] != document["id"] + ":" + block["id"]
                    or source["sha256"] != document["sha256"] or source["text"] != block["text"]
                    or source.get("provenance") != document.get("provenance")
                ):
                    raise ChatError(f"Conversation {session['id']} has an unavailable or changed citation. Cleanup stopped.", 422)
                checked += 1
    return {"conversations_checked": len(referenced), "snapshots_checked": len(snapshots),
            "citation_sources_checked": checked}


def scope_legacy_history(directory: Path, retained: dict[str, dict]) -> list[dict]:
    from wrs_chat import CASE_ID

    validate_history(directory, retained)
    updates = []
    for path in (directory / "conversations").glob("*.json"):
        session = json.loads(path.read_text(encoding="utf-8"))
        if session["case_id"] != CASE_ID:
            continue
        refs = {session.get("wrs_context", {}).get("snapshot_id")}
        refs.update(turn.get("snapshot_id") for turn in session["turns"])
        refs.discard(None)
        if not refs:
            continue
        data = restored_snapshot(json.loads((directory / "snapshots" / (next(iter(refs)) + ".json")).read_text(encoding="utf-8")), retained)
        document = [*data["parents"].values(), *data["children"]][0]
        origin = document["provenance"]["origin"]
        session["case_id"] = CASE_ID + "-" + hashlib.sha256(origin.encode()).hexdigest()[:12]
        temporary = path.with_suffix(".tmp")
        temporary.write_text(json.dumps(session, ensure_ascii=False), encoding="utf-8")
        temporary.replace(path)
        updates.append({"conversation_id": session["id"], "origin": origin, "case_id": session["case_id"]})
    return updates


def dry_run(directory: Path) -> dict:
    directory = directory.resolve()
    if not directory.is_dir() or not any((directory / name).is_dir() for name in ("library", "cache", "cases")):
        raise ChatError("Select the existing WRS state directory, not the project or filesystem root.", 400)
    catalog, deleted, retained = read_catalog(directory)
    associations: dict[Path, list[dict]] = defaultdict(list)
    identities: dict[str, dict[tuple[str, str, str], dict]] = defaultdict(dict)
    metadata_files = {}
    issues = []

    def associate(path: Path, provenance: dict, document: dict, filename: str) -> None:
        path = path.resolve()
        if not path.is_relative_to(directory) or Path(filename).name != filename:
            raise ChatError("A source record points outside the selected state directory.", 422)
        if (provenance["object_id"], provenance["number"], provenance["version"]) != (
            document["ID"], document["Number"], document["Version"],
        ):
            raise ChatError("Source provenance and document identity disagree; cleanup is not safe.", 422)
        if not path.is_file() or digest(path) != provenance["sha256"] or path.stat().st_size != provenance["bytes"]:
            raise ChatError(f"A referenced original is missing or has a mismatched hash: {path}. Cleanup stopped.", 422)
        key = (provenance["origin"], provenance["number"], provenance["version"])
        if (provenance["origin"], provenance["object_id"]) in deleted and not any(
            record["provenance"]["sha256"] == provenance["sha256"]
            and record["document"]["ID"] == provenance["object_id"] for record in catalog
        ):
            issues.append({"file": str(path), "reason": "Deleted-source tombstone: do not resurrect this catalog identity."})
            return
        record = {"filename": filename, "provenance": provenance, "document": document}
        associations[path].append(record)
        previous = identities[provenance["sha256"]].get(key)
        if previous and previous["document"]["ID"] != document["ID"]:
            raise ChatError("Identical number/version labels have conflicting Windchill object identities. Resolve them before cleanup.", 409)
        identities[provenance["sha256"]][key] = record

    for record in catalog:
        source = record["provenance"]
        path = directory / "library" / "files" / (source["sha256"] + Path(record["filename"]).suffix)
        if not path.is_file() or digest(path) != source["sha256"] or path.stat().st_size != source["bytes"]:
            raise ChatError("A catalog original is missing or corrupt. Restore it before planning cleanup.", 422)
        associate(path, source, record["document"], record["filename"])
    for path in sorted((directory / "cache").glob("*/*/source.json")):
        metadata_files[str(path)] = digest(path)
        cached = json.loads(path.read_text(encoding="utf-8"))
        source, name = cached["provenance"], cached["filename"]
        document = {"ID": source["object_id"], "Number": source["number"], "Version": source["version"],
                    "Revision": source["revision"], "MasterID": source.get("master_id", ""),
                    "Name": source.get("name", ""), "State": source.get("state", {})}
        if cached.get("library_id") and (source["origin"], source["object_id"]) not in deleted:
            saved = next((row for row in catalog if row["id"] == cached["library_id"]), None)
            if saved is None or (
                saved["provenance"]["sha256"], saved["provenance"]["origin"],
                saved["document"]["ID"], saved["document"]["Number"], saved["document"]["Version"],
            ) != (source["sha256"], source["origin"], source["object_id"], source["number"], source["version"]):
                raise ChatError("A cache's shared-library reference failed source identity validation.", 422)
        elif not cached.get("library_id"):
            associate(path.parent / name, source, document, name)
    snapshots = []
    hashes_by_snapshot: dict[str, set[str]] = defaultdict(set)
    snapshot_paths = [*(directory / "snapshots").glob("*.json"),
                      *(directory / "cases").glob("*/snapshot.json")]
    for path in sorted(snapshot_paths):
        metadata_files[str(path)] = digest(path)
        data = json.loads(path.read_text(encoding="utf-8"))
        documents = snapshot_documents(data, retained)
        hashes_by_snapshot[data["case_id"]].update(doc["sha256"] for doc in documents)
        snapshots.append({"file": str(path), "sha256": metadata_files[str(path)], "snapshot_id": data["case_id"],
                          "needs_reference_update": any("blocks" in doc for doc in [*data["parents"].values(), *data["children"]])})
        if path.parent.parent.name == "cases":
            raw_documents = [*data["parents"].values(), *data["children"]]
            for raw, doc in zip(raw_documents, documents):
                if "document_ref" in raw:
                    continue
                source = doc["provenance"]
                document = {"ID": source["object_id"], "Number": source["number"], "Version": source["version"],
                            "Revision": source["revision"], "MasterID": source.get("master_id", ""),
                            "Name": source.get("name", ""), "State": source.get("state", {})}
                folder = path.parent if data["source_mode"] == "wrs_documents" else (
                    path.parent / ("child_document" if doc["role"] == "child" else "parent_document")
                )
                associate(folder / doc["filename"], source, document, doc["filename"])
    conversations = []
    for path in sorted((directory / "conversations").glob("*.json")):
        metadata_files[str(path)] = digest(path)
        session = json.loads(path.read_text(encoding="utf-8"))
        refs = {session.get("wrs_context", {}).get("snapshot_id")}
        refs.update(turn.get("snapshot_id") for turn in session["turns"])
        conversations.append({"id": session["id"], "file": str(path),
                              "snapshot_ids": sorted(ref for ref in refs if ref)})
    files_by_hash: dict[str, list[Path]] = defaultdict(list)
    for name in ("library", "cache", "cases"):
        folder = directory / name / "files" if name == "library" else directory / name
        for path in sorted(folder.rglob("*")):
            if path.is_file() and path.suffix.lower() in EXTENSIONS:
                files_by_hash[digest(path)].append(path)
    groups = []
    for sha256, paths in sorted(files_by_hash.items()):
        records = list(identities[sha256].values())
        for path in paths:
            if any(row["provenance"]["sha256"] != sha256 or row["provenance"]["bytes"] != path.stat().st_size
                   for row in associations[path]):
                raise ChatError(f"Source metadata does not match {path}; cleanup is not safe.", 422)
        canonical = directory / "library" / "files" / (sha256 + paths[0].suffix.lower())
        candidates = [path for path in paths if path != canonical and associations[path] and records]
        affected = []
        for session in conversations:
            refs = [ref for ref in session["snapshot_ids"] if sha256 in hashes_by_snapshot[ref]]
            if refs:
                affected.append({**session, "snapshot_ids": refs})
        groups.append({
            "sha256": sha256, "bytes": paths[0].stat().st_size, "existing_copies": len(paths),
            "retain": str(canonical) if records else str(paths[0]), "retain_exists": canonical in paths,
            "requires_library_import": bool(records) and canonical not in paths,
            "files": [str(path) for path in paths], "cleanup_candidates": [str(path) for path in candidates],
            "protected_files": [str(path) for path in paths if path != canonical and path not in candidates],
            "source_identities": records, "affected_conversations": affected,
            "expected_bytes_saved": max(0, (len(candidates) - int(canonical not in paths and bool(candidates)))
                                        * paths[0].stat().st_size),
        })
    fingerprint = hashlib.sha256(json.dumps(
        {"files": {str(path): sha for sha, paths in files_by_hash.items() for path in paths},
         "metadata": metadata_files, "catalog": catalog, "deleted": sorted(deleted)}, sort_keys=True,
    ).encode()).hexdigest()
    return {
        "schema_version": 1, "mode": "dry_run", "directory": str(directory), "fingerprint": fingerprint,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "summary": {"original_files": sum(len(paths) for paths in files_by_hash.values()),
                    "unique_content_hashes": len(groups),
                    "duplicate_groups": sum(group["existing_copies"] > 1 for group in groups),
                    "cleanup_candidate_files": sum(len(group["cleanup_candidates"]) for group in groups),
                    "expected_bytes_saved": sum(group["expected_bytes_saved"] for group in groups),
                    "affected_conversations": len({session["id"] for group in groups for session in group["affected_conversations"]}),
                    "snapshot_reference_updates": sum(row["needs_reference_update"] for row in snapshots)},
        "groups": groups, "snapshot_updates": snapshots, "metadata_hashes": metadata_files, "issues": issues,
        "history_validation": validate_history(directory, retained),
        "conditions": [
            "Dry run: no originals, catalog records or conversations were modified.",
            "Retain every origin/number/version/source-hash identity, even when bytes are shared.",
            "Before cleanup, import missing canonical originals and update snapshots/cache manifests to shared references.",
            "Stop the server and explicitly confirm before applying. Changed hashes invalidate this plan.",
            "Only identified binary copies under this WRS state's cache/cases are candidates; project input documents and databases are protected.",
        ],
    }


def scoped_path(directory: Path, relative: str) -> Path:
    component = Path(relative)
    path = (directory / component).resolve()
    if component.is_absolute() or ".." in component.parts or not path.is_relative_to(directory.resolve()):
        raise ChatError("A backup path is outside its recorded directory. Operation stopped.", 422)
    return path


def verify_backup(directory: Path) -> dict:
    manifest = json.loads((directory / "manifest.json").read_text(encoding="utf-8"))
    for entry in manifest["files"]:
        path = scoped_path(directory, entry["backup_path"])
        if not path.is_file() or digest(path) != entry["sha256"] or path.stat().st_size != entry["bytes"]:
            raise ChatError("Backup files are missing or corrupt. No cleanup/rollback was started.", 422)
    return manifest


def backup_state(report: dict, backup_directory: Path) -> dict:
    directory = Path(report["directory"]).resolve()
    current = dry_run(directory)
    if current["fingerprint"] != report["fingerprint"]:
        raise ChatError("State changed before backup. Generate a new plan.", 409)
    backup_directory = backup_directory.resolve()
    if backup_directory.exists() or backup_directory.is_relative_to(directory) or directory.is_relative_to(backup_directory):
        raise ChatError("Backup needs a new directory separate from the live state.", 400)
    backup_directory.mkdir(parents=True)
    paths = {Path(path) for path in report["metadata_hashes"]}
    paths.update((directory / "analysis_sessions").glob("*.json"))
    paths.update(Path(group["retain"]) for group in report["groups"] if group["cleanup_candidates"])
    files = []
    for path in sorted(paths):
        relative = str(path.relative_to(directory))
        target = scoped_path(backup_directory, str(Path("files") / relative))
        target.parent.mkdir(parents=True, exist_ok=True)
        stat = path.stat()
        shutil.copy2(path, target)
        files.append({"relative_path": relative, "backup_path": str(target.relative_to(backup_directory)),
                      "sha256": digest(target), "bytes": stat.st_size, "mtime_ns": stat.st_mtime_ns, "kind": "file"})
    for path in sorted((directory / "library").glob("*.sqlite3")):
        relative = str(path.relative_to(directory))
        target = scoped_path(backup_directory, str(Path("files") / relative))
        target.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as source:
            if source.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                raise ChatError("Source database integrity check failed. Cleanup stopped.", 422)
            with closing(sqlite3.connect(target)) as destination:
                source.backup(destination)
                if destination.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                    raise ChatError("Backup database integrity check failed. Cleanup stopped.", 422)
        files.append({"relative_path": relative, "backup_path": str(target.relative_to(backup_directory)),
                      "sha256": digest(target), "bytes": target.stat().st_size, "kind": "database"})
    copies = []
    for group in report["groups"]:
        for filename in group["cleanup_candidates"]:
            path = Path(filename)
            copies.append({"relative_path": str(path.relative_to(directory)),
                           "canonical_relative_path": str(Path(group["retain"]).relative_to(directory)),
                           "sha256": group["sha256"], "bytes": group["bytes"], "mtime_ns": path.stat().st_mtime_ns})
    manifest = {"schema_version": 1, "state_directory": str(directory), "fingerprint": report["fingerprint"],
                "created_at": datetime.now(timezone.utc).isoformat(), "files": files, "redundant_copies": copies}
    (backup_directory / "plan.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    (backup_directory / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    verify_backup(backup_directory)
    if dry_run(directory)["fingerprint"] != report["fingerprint"]:
        raise ChatError("State changed during backup. Do not apply this plan.", 409)
    return {"backup_directory": str(backup_directory), "backed_up_files": len(files),
            "rollback_binary_copies": len(copies), "backup_integrity": "verified"}


def restore_backup(backup_directory: Path) -> dict:
    backup_directory = backup_directory.resolve()
    manifest = verify_backup(backup_directory)
    directory = Path(manifest["state_directory"]).resolve()
    entries = {entry["relative_path"]: entry for entry in manifest["files"]}
    for entry in manifest["files"]:
        scoped_path(directory, entry["relative_path"])
    for copy in manifest["redundant_copies"]:
        target = scoped_path(directory, copy["relative_path"])
        if not any(target.is_relative_to(directory / name) for name in ("cache", "cases")):
            raise ChatError("Rollback original-copy paths are outside cache/cases.", 422)
        original = entries[copy["canonical_relative_path"]]
        if original["sha256"] != copy["sha256"] or original["bytes"] != copy["bytes"]:
            raise ChatError("Rollback original hash/size validation failed.", 422)
    for entry in manifest["files"]:
        source = scoped_path(backup_directory, entry["backup_path"])
        target = scoped_path(directory, entry["relative_path"])
        target.parent.mkdir(parents=True, exist_ok=True)
        if entry["kind"] == "database":
            with closing(sqlite3.connect(source.as_uri() + "?mode=ro", uri=True)) as original:
                with closing(sqlite3.connect(target)) as destination:
                    original.backup(destination)
        else:
            shutil.copy2(source, target)
            os.utime(target, ns=(entry["mtime_ns"], entry["mtime_ns"]))
    for copy in manifest["redundant_copies"]:
        original = entries[copy["canonical_relative_path"]]
        source = scoped_path(backup_directory, original["backup_path"])
        target = scoped_path(directory, copy["relative_path"])
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, target)
        os.utime(target, ns=(copy["mtime_ns"], copy["mtime_ns"]))
    restored = dry_run(directory)
    if restored["fingerprint"] != manifest["fingerprint"]:
        raise ChatError("Rollback completed writes but its final fingerprint differs. Keep the server stopped and inspect.", 422)
    return {"mode": "restored", "state_directory": str(directory),
            "restored_binary_copies": len(manifest["redundant_copies"]), "fingerprint_verified": True}


def apply_report(report: dict, *, backup_directory: Path) -> dict:
    directory = Path(report["directory"])
    current = dry_run(directory)
    if report["fingerprint"] != current["fingerprint"]:
        raise ChatError("State changed after the dry run. Generate and review a new report before cleanup.", 409)
    report = current
    if backup_directory.exists():
        backup = verify_backup(backup_directory)
        if backup["fingerprint"] != report["fingerprint"] or backup["state_directory"] != str(directory):
            raise ChatError("The backup does not match this live directory and plan. Cleanup stopped.", 409)
    else:
        backup_state(report, backup_directory)
    before_bytes = sum(path.stat().st_size for path in directory.rglob("*") if path.is_file())
    _, _, retained = read_catalog(directory)
    original_snapshots = {
        row["file"]: snapshot_digest(restored_snapshot(json.loads(Path(row["file"]).read_text(encoding="utf-8")), retained))
        for row in report["snapshot_updates"]
    }
    libraries = {}
    library_ids = {}
    for group in report["groups"]:
        if not group["retain_exists"] and not group["cleanup_candidates"]:
            continue
        for record in group["source_identities"]:
            source = record["provenance"]
            origin = source["origin"]
            if origin not in libraries:
                libraries[origin] = DocumentLibrary(directory / "library", origin)
            library = libraries[origin]
            path = Path(group["retain"]) if group["retain_exists"] else Path(group["cleanup_candidates"][0])
            # Library validation needs the original logical filename, not a numbered duplicate's path.
            if path.name != record["filename"]:
                with tempfile.TemporaryDirectory(prefix="dedup-", dir=library.directory) as temporary:
                    original = Path(temporary) / record["filename"]
                    original.write_bytes(path.read_bytes())
                    saved = library.add(original, source, record["document"])
            else:
                saved = library.add(path, source, record["document"])
            library_ids[(origin, source["object_id"], source["sha256"])] = saved["id"]
    for row in report["snapshot_updates"]:
        if not row["needs_reference_update"]:
            continue
        path = Path(row["file"])
        data = json.loads(path.read_text(encoding="utf-8"))
        documents = [*data["parents"].values(), *data["children"]]
        if documents:
            origin = documents[0]["provenance"]["origin"]
            if origin not in libraries:
                libraries[origin] = DocumentLibrary(directory / "library", origin)
            converted = libraries[origin].reference_case(data)
            if libraries[origin].restore_case(converted) != data:
                raise ChatError("Historical evidence changed during reference conversion; cleanup was stopped.", 422)
            temporary = path.with_suffix(".tmp")
            temporary.write_text(json.dumps(converted, ensure_ascii=False), encoding="utf-8")
            temporary.replace(path)
    for path in (directory / "cache").glob("*/*/source.json"):
        cached = json.loads(path.read_text(encoding="utf-8"))
        source = cached["provenance"]
        identity = library_ids.get((source["origin"], source["object_id"], source["sha256"]))
        if identity:
            cached["library_id"] = identity
            temporary = path.with_suffix(".tmp")
            temporary.write_text(json.dumps(cached, ensure_ascii=False), encoding="utf-8")
            temporary.replace(path)
    _, _, retained = read_catalog(directory)
    for filename, expected in original_snapshots.items():
        restored = restored_snapshot(json.loads(Path(filename).read_text(encoding="utf-8")), retained)
        if snapshot_digest(restored) != expected:
            raise ChatError("Persisted historical evidence changed. No redundant files were deleted.", 422)
    namespace_updates = scope_legacy_history(directory, retained)
    history = validate_history(directory, retained)
    candidates = []
    for group in report["groups"]:
        canonical = Path(group["retain"]).resolve()
        for filename in group["cleanup_candidates"]:
            path = Path(filename).resolve()
            if (
                path == canonical or not any(path.is_relative_to(directory / name) for name in ("cache", "cases"))
                or not path.is_file() or digest(path) != group["sha256"]
                or digest(canonical) != group["sha256"]
            ):
                raise ChatError("Cleanup preflight file/hash guard failed. No redundant files were deleted.", 422)
            candidates.append((path, group["bytes"]))
    removed = 0
    removed_bytes = 0
    for path, size in candidates:
        path.unlink()
        removed += 1
        removed_bytes += size
    after = dry_run(directory)
    after_bytes = sum(path.stat().st_size for path in directory.rglob("*") if path.is_file())
    return {"mode": "applied", "removed_binary_copies": removed, "removed_binary_bytes": removed_bytes,
            "remaining_original_files": after["summary"]["original_files"],
            "remaining_cleanup_candidates": after["summary"]["cleanup_candidate_files"],
            "state_bytes_before": before_bytes, "state_bytes_after": after_bytes,
            "net_state_bytes_freed": before_bytes - after_bytes,
            "historical_evidence_preserved": True, "historical_snapshots_exactly_verified": len(original_snapshots),
            "history_validation": history, "history_namespace_updates": namespace_updates,
            "backup_directory": str(backup_directory.resolve())}


def main() -> None:
    parser = argparse.ArgumentParser(description="Hash-based WRS deduplication, separate from storage-path migration.")
    parser.add_argument("--directory", type=Path)
    parser.add_argument("--report", type=Path, help="Dry-run output, or reviewed input with --apply.")
    parser.add_argument("--apply", action="store_true", help="Apply a previously reviewed plan; deletes only verified binary duplicates.")
    parser.add_argument("--backup-only", action="store_true")
    parser.add_argument("--backup-dir", type=Path, help="Required, verified backup for application.")
    parser.add_argument("--restore-backup", type=Path, help="Restore metadata/database and redundant copies from this backup.")
    parser.add_argument("--server-stopped", action="store_true")
    args = parser.parse_args()
    if (args.apply or args.backup_only or args.restore_backup) and not args.server_stopped:
        parser.error("Stop the server and confirm with --server-stopped before applying a reviewed plan.")
    if not args.restore_backup and not args.report:
        parser.error("--report is required for dry run, backup and application.")
    if (args.apply or args.backup_only) and not args.backup_dir:
        parser.error("--backup-dir is required before any application.")
    if sum(bool(mode) for mode in (args.apply, args.backup_only, args.restore_backup)) > 1:
        parser.error("Select only one of application, backup or restore.")
    try:
        if args.restore_backup:
            result = restore_backup(args.restore_backup)
        elif args.backup_only:
            result = backup_state(json.loads(args.report.read_text(encoding="utf-8")), args.backup_dir)
        elif args.apply:
            result = apply_report(json.loads(args.report.read_text(encoding="utf-8")), backup_directory=args.backup_dir)
            (args.backup_dir / "cleanup-result.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        else:
            report = dry_run(args.directory or state_directory() / "wrs-chat")
            args.report.parent.mkdir(parents=True, exist_ok=True)
            with args.report.open("x", encoding="utf-8") as output:
                json.dump(report, output, ensure_ascii=False, indent=2)
                output.write("\n")
            result = {"mode": "dry_run", "report": str(args.report), **report["summary"]}
        print(json.dumps(result, ensure_ascii=False, indent=2))
    except (ChatError, OSError, ValueError, KeyError, sqlite3.Error) as error:
        parser.exit(1, f"Deduplication failed: {error}\nNo further cleanup was performed.\n")


if __name__ == "__main__":
    main()
