"""Lazy, cached document-case registry for cross-case conversations.

The registry owns every discovered case under ``test_documents/<case_dir>`` and
lazily builds + caches each case's analysis payload (``analysis.build``) on first
use, so a PDF-heavy case is only parsed when it is actually referenced.

It also answers the routing question the single-case code could not: *which case
does this question reference?* By matching every parent/child document number
across all discovered cases, a question such as "analyze 81440885 J vs H impact"
is resolved to the 81440885 case even when the conversation's default case is
st1126-2. Unambiguous matches win; a number shared by several cases returns the
first current/active case to avoid silent misrouting.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
import re

from analysis import build
from library_discovery import discover_all, to_scenario


@dataclass
class RegistryCase:
    case_dir: str
    scenario: dict
    data: dict | None = field(default=None, init=False)
    loading: bool = field(default=False, init=False)


class CaseRegistry:
    def __init__(self, root: Path, demo_dir: Path):
        self.root = root
        self.demo_dir = demo_dir
        self._by_dir: dict[str, RegistryCase] = {}
        for case in discover_all(root):
            scenario = to_scenario(case)
            self._by_dir[case.case_dir] = RegistryCase(case_dir=case.case_dir, scenario=scenario)

    # ------------------------------------------------------------------ #
    # Inventory
    # ------------------------------------------------------------------ #
    def case_dirs(self) -> list[str]:
        return sorted(self._by_dir)

    def has(self, case_dir: str) -> bool:
        return case_dir in self._by_dir

    def scenario(self, case_dir: str) -> dict:
        return self._by_dir[case_dir].scenario

    # ------------------------------------------------------------------ #
    # Lazy loading
    # ------------------------------------------------------------------ #
    def load(self, case_dir: str) -> dict:
        """Return (and cache) the built analysis payload for a case directory."""
        entry = self._by_dir.get(case_dir)
        if entry is None:
            raise KeyError(case_dir)
        if entry.data is None:
            if entry.loading:
                raise RuntimeError(f"Re-entrant case load for {case_dir}")
            entry.loading = True
            try:
                entry.data = build(
                    self.root, self.demo_dir,
                    scenario=entry.scenario,
                )
            finally:
                entry.loading = False
        return entry.data

    def ensure_loaded(self, case_dir: str) -> dict:
        return self.load(case_dir)

    # ------------------------------------------------------------------ #
    # Document-number indexes for routing
    # ------------------------------------------------------------------ #
    def _number_to_cases(self) -> dict[str, list[str]]:
        """Map each document number (upper) to the case dirs that contain it."""
        index: dict[str, list[str]] = {}
        for case_dir, entry in self._by_dir.items():
            scenario = entry.scenario
            names = [scenario["parent_old"], scenario["parent_new"]]
            names.extend(scenario.get("children", []))
            for name in names:
                if not name:
                    continue
                number = self._number(name)
                index.setdefault(number, []).append(case_dir)
        return index

    @staticmethod
    def _number(filename: str) -> str:
        stem = filename.rsplit(".", 1)[0]
        base, _, _ = stem.rpartition("_")
        return (base or stem).upper()

    def resolve_case(self, text: str, current: str | None = None) -> str | None:
        """Resolve which case a question references, or None if no match.

        The scope of discovery is *case registration only*; resolving a case from
        free text is a routing helper used by the app entry point. When a document
        number matches several cases, the current case wins (ties are not split).
        """
        number_index = self._number_to_cases()
        cands: list[str] = []
        for number, case_dirs in number_index.items():
            if len(number) < 4:
                continue
            pattern = r"(?<![A-Z0-9])" + re.escape(number) + r"(?![A-Z0-9])"
            if re.search(pattern, text, re.I):
                for case_dir in case_dirs:
                    if case_dir not in cands:
                        cands.append(case_dir)
        if not cands:
            return None
        if len(cands) == 1:
            return cands[0]
        if current in cands:
            return current
        return None  # ambiguous away from current; require explicit scope

    def resolve_and_load(
        self, text: str, current: str | None = None,
    ) -> tuple[str | None, dict | None]:
        """Resolve a referenced case and return its loaded payload (if resolvable).

        Returns ``(case_dir, None)`` when a case is named but its payload cannot
        be loaded, ``(None, None)`` when no case is determinable from the text.
        """
        case_dir = self.resolve_case(text, current)
        if case_dir is None:
            return None, None
        try:
            return case_dir, self.load(case_dir)
        except Exception:
            return case_dir, None