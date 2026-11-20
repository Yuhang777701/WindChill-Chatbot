"""Historical test evidence; never used by production document acquisition."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from unittest.mock import patch

from analysis import build as build_case
from documents import extract

FIXTURES = Path(__file__).resolve().parent.parent / "tests" / "fixtures"
HISTORICAL = {"QPR00029_N.docx", "RQIDC001_AY.docx"}


def historical_extract(path: Path, role: str, root: Path) -> dict:
    legacy = root / "child_document"
    test_doc = root / "test_documents"
    if path.exists() or path.name not in HISTORICAL:
        return extract(path, role)
    child_dir = path.parent
    in_legacy_children = child_dir == legacy
    in_test_children = test_doc in child_dir.parents and child_dir.name == "children"
    if not (in_legacy_children or in_test_children):
        return extract(path, role)
    snapshot = json.loads((FIXTURES / (path.stem + ".json")).read_text(encoding="utf-8"))
    document = snapshot["document"]
    text = "\n".join(block["text"] for block in document["blocks"])
    if (
        snapshot["schema_version"] != 1 or document["filename"] != path.name
        or hashlib.sha256(text.encode("utf-8")).hexdigest() != snapshot["text_sha256"]
    ):
        raise ValueError(f"Historical test snapshot failed validation: {path.name}")
    document["role"] = role
    return document


def build(root: Path, demo_dir: Path) -> dict:
    with patch("analysis.extract", side_effect=lambda path, role: historical_extract(path, role, root)):
        return build_case(root, demo_dir)
