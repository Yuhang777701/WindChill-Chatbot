from __future__ import annotations

import argparse
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import shutil
import sqlite3

from llm import ChatError, read_env


STATE_ENV = Path(__file__).with_name(".env.state")


def state_directory() -> Path:
    configured = os.environ.get("WC_STATE_DIR")
    if configured is None:
        configured = read_env(STATE_ENV).get("WC_STATE_DIR")
    if configured is None:
        return Path(r"C:\wc-state") if os.name == "nt" else Path.home() / ".wc-state"
    path = Path(configured.strip()).expanduser()
    if not configured.strip() or not path.is_absolute():
        raise ChatError("WC_STATE_DIR must be a nonempty absolute directory path.", 400)
    return path.resolve()


def migrate_state(source: Path, target: Path) -> dict:
    from library import DocumentLibrary

    source, target = source.resolve(), target.resolve()
    if (
        not source.is_dir() or not (source / "wrs-chat").is_dir()
        or target.is_relative_to(source) or source.is_relative_to(target)
        or (target.exists() and (not target.is_dir() or any(target.iterdir())))
    ):
        raise ChatError("Migration needs an existing state directory and an empty, separate destination. Nothing was overwritten.", 400)
    target.mkdir(parents=True, exist_ok=True)
    copied = 0
    for relative in (Path("content.sqlite3"), Path("wrs-chat") / "library" / "library.sqlite3"):
        old = source / relative
        if old.is_file():
            new = target / relative
            new.parent.mkdir(parents=True, exist_ok=True)
            with closing(sqlite3.connect(old.as_uri() + "?mode=ro", uri=True)) as original:
                with closing(sqlite3.connect(new)) as destination:
                    original.backup(destination)
            copied += 1
    folders = [
        Path("sessions"), Path("embeddings"), Path("evaluations"),
        *(Path("wrs-chat") / name for name in ("conversations", "snapshots", "analysis_sessions")),
    ]
    for relative in folders:
        old = source / relative
        if old.is_dir():
            for path in old.rglob("*"):
                if path.is_file():
                    new = target / relative / path.relative_to(old)
                    new.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(path, new)
                    copied += 1
    origins = set()
    catalog = target / "wrs-chat" / "library" / "library.sqlite3"
    if catalog.is_file():
        with closing(sqlite3.connect(catalog)) as db:
            db.row_factory = sqlite3.Row
            records = [DocumentLibrary.record(row) for row in db.execute("SELECT * FROM documents")]
        originals = {}
        for record in records:
            provenance = record["provenance"]
            origins.add(provenance["origin"])
            relative = Path("wrs-chat") / "library" / "files" / (provenance["sha256"] + Path(record["filename"]).suffix)
            originals[relative] = provenance
        for relative, provenance in originals.items():
            old = source / relative
            body = old.read_bytes()
            if hashlib.sha256(body).hexdigest() != provenance["sha256"] or len(body) != provenance["bytes"]:
                raise ChatError("An original failed migration checksum validation. Restore it before migration.", 422)
            new = target / relative
            new.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(old, new)
            copied += 1
    cache = source / "wrs-chat" / "cache"
    for manifest in cache.glob("*/*/source.json"):
        origins.add(json.loads(manifest.read_text(encoding="utf-8"))["provenance"]["origin"])
    libraries = {}
    for origin in origins:
        library = DocumentLibrary(target / "wrs-chat" / "library", origin)
        library.import_cache(cache)
        libraries[origin] = library
    converted = 0
    for path in (target / "wrs-chat" / "snapshots").glob("*.json"):
        data = json.loads(path.read_text(encoding="utf-8"))
        documents = [*data["parents"].values(), *data["children"]]
        if documents and "provenance" in documents[0]:
            origin = documents[0]["provenance"]["origin"]
            library = libraries.get(origin)
            if library is None:
                library = DocumentLibrary(target / "wrs-chat" / "library", origin)
                libraries[origin] = library
            data = library.reference_case(data)
            path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
            converted += 1
    return {"source": str(source), "destination": str(target), "copied_files": copied,
            "reference_snapshots": converted, "originals_untouched": True,
            "omitted_duplicate_directories": ["wrs-chat\\cache", "wrs-chat\\cases"]}


def main() -> None:
    parser = argparse.ArgumentParser(description="Migrate retained chat/library state without conversation file copies.")
    parser.add_argument("--migrate-from", type=Path, required=True)
    parser.add_argument("--to", type=Path, help="Empty destination; defaults to WC_STATE_DIR or C:\\wc-state.")
    parser.add_argument("--server-stopped", action="store_true", help="Confirm all servers using either directory are stopped.")
    args = parser.parse_args()
    if not args.server_stopped:
        parser.error("Stop the server first, then confirm with --server-stopped.")
    try:
        print(json.dumps(migrate_state(args.migrate_from, args.to or state_directory()), indent=2))
    except (ChatError, OSError, ValueError, KeyError, sqlite3.Error) as error:
        parser.exit(1, f"State migration failed: {error}\nSource files were not deleted. A partial destination must be inspected before reuse.\n")


if __name__ == "__main__":
    main()
