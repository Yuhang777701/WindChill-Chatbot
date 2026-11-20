"""Document-library discovery for the demo/offline case source.

Discovers comparison cases from the shared document library layout instead of a
hand-written preset ``scenario.json``. Each case lives under
``test_documents/<case_dir>/``: parent documents sit directly in the case folder
and downstream documents under ``<case_dir>/children/``. Version strings are
parsed from file names via ``number, _, version = path.stem.rpartition("_")``.

Discovery is *registration only*: it decides which files are available and which
version pair is the default comparison. It never decides what a given chat
question should analyze - that remains request-scoped routing.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
import re

# --------------------------------------------------------------------------- #
# Version ordering
# --------------------------------------------------------------------------- #

_LETTER_PART = re.compile(r"^([A-Za-z]+)(\d*)$")


def version_key(version: str) -> tuple[float, int, int, str]:
    """Return a sortable key for a Windchill-style version string.

    Supports mother-letter revisions (``AC``, ``J``) and letter.numeric mixed
    revisions (``H.3``, ``AN.4``, ``J.3``). Letter case is normalised to upper
    and mapped A=1, B=2, ...; the letter value is the primary ordering so a
    newer letter revision always sorts ahead regardless of its iteration. The
    optional trailing integer and the ``.N`` suffix break ties only between
    revisions that share the same letter value.
    """
    letter = version.upper()
    suffix_num = 0
    if "." in letter:
        letter, _, suffix = letter.partition(".")
        try:
            suffix_num = int(suffix)
        except ValueError:
            suffix_num = 0

    m = _LETTER_PART.match(letter)
    if not m:
            # Unrecognised revision: sort last (inf) so a malformed name never wins.
            return (float("inf"), 0, suffix_num, version.upper())
    letters, trailing = m.group(1), m.group(2)
    value = 0
    for i, ch in enumerate(letters):
        value += (ord(ch) - ord("A") + 1) * (26 ** (len(letters) - 1 - i))
    try:
        trailing_num = int(trailing) if trailing else 0
    except ValueError:
        trailing_num = 0
    return (value, trailing_num, suffix_num, "")


@dataclass
class DiscoveredFile:
    path: Path
    number: str
    version: str
    version_key: tuple


@dataclass
class DiscoveredCase:
    case_dir: str
    folder: Path
    parents: list[DiscoveredFile] = field(default_factory=list)
    children: list[DiscoveredFile] = field(default_factory=list)

    @property
    def title(self) -> str:
        if not self.parents:
            return self.case_dir
        number = self.parents[0].number or self.case_dir
        return f"{number} document change impact analysis"

    def choose_default_pair(self):
        """Return (old, new) parent files using highest vs next-highest version."""
        ordered = sorted(self.parents, key=lambda f: f.version_key, reverse=True)
        if len(ordered) >= 2:
            return ordered[1], ordered[0]  # next-highest -> highest
        if len(ordered) == 1:
            return None, ordered[0]
        return None, None


def _scan_files(folder: Path) -> list[DiscoveredFile]:
    files: list[DiscoveredFile] = []
    if not folder.is_dir():
        return files
    for path in folder.iterdir():
        if path.is_dir() or path.name.startswith(".") or path.name.lower() in {
            "manifest.json", "readme.md", "baseline.json", "scenario.json",
        }:
            continue
        number, _, version = path.stem.rpartition("_")
        files.append(DiscoveredFile(
            path=path, number=number or path.stem,
            version=version, version_key=version_key(version),
        ))
    return files


def discover_case(case_dir: str, root: Path) -> DiscoveredCase:
    """Discover one case folder under ``root / test_documents / case_dir``."""
    folder = root / "test_documents" / case_dir
    case = DiscoveredCase(case_dir=case_dir, folder=folder)
    case.parents = [
        f for f in _scan_files(folder)
        if f.path.parent == folder
    ]
    child_folder = folder / "children"
    case.children = _scan_files(child_folder) if child_folder.is_dir() else []
    return case


def discover_all(root: Path) -> list[DiscoveredCase]:
    """Discover every case under ``root / test_documents``."""
    base = root / "test_documents"
    if not base.is_dir():
        return []
    return sorted(
        (discover_case(item.name, root)
         for item in base.iterdir() if item.is_dir()),
        key=lambda c: c.case_dir,
    )


def to_scenario(
    case: DiscoveredCase,
    *,
    old_version: str | None = None,
    new_version: str | None = None,
) -> dict:
    """Build a scenario-shaped dict from discovery (library-driven, no preset).

    ``analysis_profile`` is ``generic`` for non-ST1126 cases; ST1126 AC/AD is
    detected from the chosen file names and gets the verified profile. The
    ``version_source`` / ``relationship_source`` strings are derived metadata,
    not hand-authored facts.
    """
    old, new = case.choose_default_pair()
    if old_version is not None:
        old = next((f for f in case.parents if f.version == old_version), old)
    if new_version is not None:
        new = next((f for f in case.parents if f.version == new_version), new)

    if new is None:
        raise ValueError(f"No parent document found for case {case.case_dir}")

    parent_old = old.path.name if old else None
    parent_new = new.path.name
    names = [n for n in (parent_old, parent_new) if n]
    children = sorted(c.path.name for c in case.children)

    profile = "generic"
    if parent_old == "ST1126-2_AC.docx" and parent_new == "ST1126-2_AD.docx":
        profile = "verified_st1126_ac_ad"

    version_source = (
        f"Document library discovery for {case.case_dir}: compared versions "
        f"{parent_old} and {parent_new}. Old/new ordering chosen by the newest "
        "versus next-newest version unless the user explicitly selected revisions."
    )
    relationship_source = (
        "Downstream scope from the shared document library folder "
        f"test_documents/{case.case_dir}/children. Link types, direction and "
        "completeness have not been verified through an API."
    )

    return {
        "title": case.title,
        "case_dir": case.case_dir,
        "parent_old": parent_old,
        "parent_new": parent_new,
        "children": children,
        "analysis_profile": profile,
        "version_source": version_source,
        "relationship_source": relationship_source,
        "required_references": [],
        "library_discovered": True,
    }


def write_scenario(case: DiscoveredCase, demo_dir: Path, **kwargs) -> dict:
    """Persist a discovered case as ``scenario.json`` under the demo folder.

    Kept for backward compatibility with code that reads ``demo/scenario.json``
    while discovery is rolled out; the on-disk file is derived output, not a
    hand-authored preset.
    """
    scenario = to_scenario(case, **kwargs)
    (demo_dir / "scenario.json").write_text(
        json.dumps(scenario, ensure_ascii=False, indent=2), encoding="utf-8")
    return scenario


def scenario_for(case_dir: str, root: Path, **kwargs) -> dict:
    """Return the library-discovered scenario dict for one case directory.

    Convenience used by callers that build an analysis from discovery instead of
    a committed preset: ``analysis.build(root, demo, scenario=scenario_for(...))``.
    """
    return to_scenario(discover_case(case_dir, root), **kwargs)