"""Derived technical-change inventory builder.

Iteration 1 of the impact-analysis repair: on top of the deterministic paragraph
diff produced by :mod:`analysis.compare`, detect whether each raw change hunk
carries substantive technical content (defect thresholds, disposition rules,
inspection/process criteria) that is currently buried under reproduction stamps,
page numbers and revision labels.

The raw CHG ids are preserved. Each raw change is mapped to a list of *derived
units*; derived units isolate the authoritative technical clauses so they can be
ranked, retrieved against children and judged, instead of being lost to stamp
noise or misclassified as ``content``.

Revision-history lines are marked ``revision_hint`` and never treated as a
current clause (see ``test_history_is_not_classified_as_a_requirement``).
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Sequence

# --------------------------------------------------------------------------
# Noise patterns: reproduction stamps and page furniture that carry no
# business requirement. Matching is intentionally conservative; a hunk made
# only of these lines is non-substantive.
# --------------------------------------------------------------------------

PRINTED_ON = re.compile(r"Printed\s+on\s*:", re.IGNORECASE)
PAGE_N_OF_M = re.compile(r"\bPage\s+\d+\s+of\s+\d+\b", re.IGNORECASE)
NO_DESCRIBING = re.compile(r"No\s+Describing\s+Parts", re.IGNORECASE)
PROCESS_HEADER = re.compile(
    r"Process\s+(?:Number|Title|Revision)\s*:|All\s+printed\s+copies\s+are\s+"
    r"UNCONTROLLED|Revision\s*:\s*[A-Z]{1,3}(?P<rest>[.\d]*)",
    re.IGNORECASE,
)
SEAGATE_CLASS = re.compile(
    r"Seagate\s+(?:General\s+Information|Internal|Company|Proprietary|Confidential)",
    re.IGNORECASE,
)
DASHED = re.compile(r"-{2,}|\*{2,}|_{2,}", re.IGNORECASE)
REVISION_ODOMETER = re.compile(
    r"\b(?:Rev(?:ision)?|PCA|ECN|ECR)\b.{0,40}\b(?:AA|AB|AC|AD|AE|AF)\b"
    r"(?:\.\d+)?(?:[ ;,]|\b)",
    re.IGNORECASE,
)

NOISE_TOKEN_HINTS = (
    PRINTED_ON, PAGE_N_OF_M, NO_DESCRIBING, PROCESS_HEADER, SEAGATE_CLASS, DASHED,
)

# --------------------------------------------------------------------------
# Substantive signals.
# --------------------------------------------------------------------------

DISPOSITION = re.compile(
    r"\b(?:rework|return|reject|scrap|accept|disposition|dispose|re\-work)\b",
    re.IGNORECASE,
)
THRESHOLD = re.compile(
    r"(?:[≤≥<>]=?|[<>])\s*\d+(?:\.\d+)?(?:\s*(?:slider|defect|bar|pc|cassette|ea)"
    r"s?|\s*[%µm\"]+|\s*in\.?|\s*mm)?"
    r"|\d+(?:\.\d+)?\s*(?:[%µm\"]+|in\.?|mm)\s*(?:each|long|wide|max)?\b"
    r"|\d+(?:\.\d+)?\s*(?:Max(?:imum)?|Min(?:imum)?)\b"
    r"|\b(?:Max(?:imum)?|Min(?:imum)?)\s+of\s+\d+(?:\.\d+)?\b"
    r"|\d+(?:\.\d+)?\s*(?:slider|defect|bar|pc|cassette|ea)s?\b",
    re.IGNORECASE,
)
SECTION_CRITERIA = re.compile(
    r"(?:\b(?:inspection|acceptance|tolerance|limit)\s+\S{0,20})?\b(?:criteria|"
    r"inspection\s+criteria|criterion|specification|work\s+procedure|procedure|"
    r"instruction|acceptance\s+criteria|tolerance|limit)\b"
    r"|\binspection\s+(?:process|procedure|criteria)\b"
    r"|(?:during|during\s+the)\s+inspection",
    re.IGNORECASE,
)
REVISION_HINT = re.compile(
    r"\b(?:Update|revised?|added?|removed?|changed?|modified?)\b.{0,120}"
    r"\(?[Ss]ection|Description\s+of\s+change|Revision\s+(?:PCA|ECN|ECR)\b",
    re.IGNORECASE,
)
PROCESS_RULE = re.compile(
    r"\b(?:shall|must|required|mandatory|effectivity|duration|calendar\s+days|"
    r"approval|approve[ds]?|responsibilities|exception|unless|only\s+if)\b",
    re.IGNORECASE,
)


def _is_noise_line(text: str) -> bool:
    """True when a line is only reproduction stamp / page furniture."""
    stripped = text.strip()
    if not stripped:
        return True
    # Preserve lines that pair a stamp with real content (e.g. a header row).
    content = stripped
    for pattern in (PRINTED_ON, PAGE_N_OF_M, NO_DESCRIBING):
        content = pattern.sub(" ", content)
    # A line with only furniture tokens and the like is noise.
    leftovers = "".join(ch for ch in content if ch.isalnum())
    return not leftovers


def _normalize(text: str) -> str:
    """Return text with reproduction-stamp furniture stripped."""
    value = text
    for pattern in (PRINTED_ON, PAGE_N_OF_M, NO_DESCRIBING, PROCESS_HEADER,
                    SEAGATE_CLASS, DASHED):
        value = pattern.sub(" ", value)
    return re.sub(r"\s+", " ", value).strip()


def _has_threshold(text: str) -> bool:
    return bool(THRESHOLD.search(text))


def _has_disposition(text: str) -> bool:
    return bool(DISPOSITION.search(text))


def _strip_only_stamps(text: str) -> str:
    """Strip only framing stamps; leave clause text intact."""
    value = text
    for pattern in (PRINTED_ON, PAGE_N_OF_M, NO_DESCRIBING, PROCESS_HEADER,
                    SEAGATE_CLASS, DASHED):
        value = pattern.sub(" ", value)
    return re.sub(r"\s+", " ", value).strip()


def _word_norm(text: str) -> str:
    return " ".join(re.findall(r"[a-z0-9]+", text.lower()))


def _is_revision_history(text: str) -> bool:
    norm = _word_norm(text)
    return ("revision history" in norm or "description of change" in norm
            or "pca" in norm and ("release date" in norm or "rel date" in norm))


def _revision_change_fragment(text: str) -> str:
    """Best-effort extraction of the revision row that names the actual change.

    We look for the ``Description of change`` / ``- Update ...`` fragment. This is
    a hint to find the real clause; it is not itself a requirement.
    """
    match = re.search(
        r"Description\s+of\s+change.{0,30}?- ([^A-Z]{4,400})", text,
        re.IGNORECASE | re.DOTALL,
    )
    if match:
        return re.sub(r"\s+", " ", match.group(1)).strip()
    match = re.search(r"- ([A-Za-z][^.;]{10,400})", text)
    return re.sub(r"\s+", " ", match.group(1)).strip() if match else _normalize(text)


def _has_any_signal(text: str) -> bool:
    """True if the (stamp-stripped) text still has a technical or disposition/criteria
    signal beyond page furniture."""
    if not _strip_only_stamps(text):
        return False
    return bool(DISPOSITION.search(text) or THRESHOLD.search(text)
                or SECTION_CRITERIA.search(text)
                or PROCESS_RULE.search(text)
                or REVISION_HINT.search(text))


@dataclass(frozen=True)
class DerivedUnit:
    """One independently analyzable technical clause parsed from a raw change."""

    id: str                     # e.g. "CHG-09#D1"
    parent_change_id: str       # originating CHG id (preserved)
    category: str               # requirement / defect_threshold / disposition_rule /
                                #   section_criteria / reference / revision_hint / noise
    title: str
    old_text: str
    new_text: str
    coverage: str               # analyzed / not_analyzed / unresolvable
    note: str
    order: int = 0


def classify_unit(old: str, new: str) -> tuple[str, str, str]:
    """Classify a normalized derived clause.

    Returns ``(category, title, note)``. The classifier is deliberately
    conservative: numbers alone do not prove a rule conflict (see iteration 3
    contract ``>15`` vs ``>=5``); here we only surface that a threshold /
    disposition clause exists so retrieval can be targeted.
    """
    text = (new + " " + old).strip()

    if _is_noise_line(text) or not _has_any_signal(text):
        return "administrative", "Cover / page furniture / stamps", (
            "Only reproduction stamps, page numbers, revision labels or "
            "classification-marking text were recovered; no business clause.")

    if REVISION_HINT.search(text) or REVISION_ODOMETER.search(text):
        return "revision_hint", "Revision-history entry", (
            "A revision-history row may name the changed section but is not the current "
            "clause. Do not treat historical descriptions as a new requirement.")

    has_disp = _has_disposition(text)
    has_thr = _has_threshold(text)

    if has_disp and has_thr:
        return "disposition_rule", "Defect threshold with disposition", (
            "A defect-mode row pairs a numeric threshold with a disposition "
            "(Rework/Return/Scrap). The exact product/process scope, units and "
            "applicability must be verified against the current clause before judging "
            "a conflict; a numeric difference alone is not a conflict.")
    if has_thr:
        return "defect_threshold", "Defect threshold / limit row", (
            "A row states a threshold or limit. Its disposition path and applicable "
            "condition are not confirmed from this line alone.")
    if SECTION_CRITERIA.search(text):
        return "section_criteria", "Inspection / process criteria section", (
            "A named criteria/inspection/procedure section. Check its referenced "
            "sub-clauses and accompanying figure/text for the concrete rule.")
    return "requirement", "Extracted technical text change", (
        "Engineering/process wording change; manually confirm the old vs new rule "
        "before drawing an impact conclusion.")


def split_units(change: dict) -> list[DerivedUnit]:
    """Split a raw change hunk into derived units.

    The hunk's ``new_text`` is the source of truth for clauses that were added or
    rewritten (the ``old_text`` is used to classify edits). The split is
    conservative:

    * Pure cover page / reproduction-stamp / page-furniture hunks fold into a
      single ``administrative`` unit, never into spurious threshold rows.
    * A revision-history block folds into a single ``revision_hint`` unit; its
      ``note`` points at the changed section but it is never treated as a current
      clause.
    * Only hunks that contain distinctly separated technical clauses (e.g. the
      defect-mode disposition table of CHG-09) are split into multiple units.
    * If no signal is recovered, a single ``requirement`` unit with
      ``coverage=unresolvable`` is returned so the caller never silently drops it.
    """
    new_text = change.get("new_text", "")
    old_text = change.get("old_text", "")
    source_text = new_text or old_text
    stripped = _strip_only_stamps(source_text)
    normalized = _normalize(source_text)

    # Revision history present -> single hint unit (never a current clause).
    if _is_revision_history(normalized):
        hint = _revision_change_fragment(normalized)
        return [DerivedUnit(
            id=f"{change['id']}#D1", parent_change_id=change["id"],
            category="revision_hint", title="Revision-history entry",
            old_text=_normalize(old_text), new_text=hint,
            coverage="not_analyzed",
            note=("The changed section is named in the revision history (e.g. "
                  "'Update ... criteria (section N)') but the revision row is not "
                  "the current clause. Fetch the named section from the NEW version "
                  "for the authoritative rule; do not treat this as a confirmed "
                  "requirement."),
            order=1,
        )]

    # Pure cover-page / furniture change -> single administrative unit.
    if not _has_any_signal(stripped):
        if change.get("category") in {"requirement", "terminology", "reference"}:
            return [DerivedUnit(
                id=f"{change['id']}#D1", parent_change_id=change["id"],
                category="requirement" if change["category"] == "terminology" else change["category"],
                title=change["title"], old_text=old_text, new_text=new_text,
                coverage="analyzed", note="Retained classified clause; applicability is not verified.",
                order=1,
            )]
        category, title, note = classify_unit(old_text, new_text)
        coverage = "not_analyzed" if category in {"noise", "administrative"} \
            else "unresolvable"
        return [DerivedUnit(
            id=f"{change['id']}#D1", parent_change_id=change["id"],
            category="administrative", title="Cover / page furniture / stamps",
            old_text=_normalize(old_text), new_text=_normalize(new_text),
            coverage=coverage,
            note=("Derived from a change whose only recovered difference is "
                  "reproduction stamps, page numbers, revision labels or "
                  "classification-marking text; no business clause was isolated."),
            order=1,
        )]

    # Otherwise split out technical clauses and keep only real ones.
    clauses = _clause_rows(normalized)
    real = [c for c in clauses if _has_any_signal(c) and not _is_noise_line(c)]
    if not real:
        category, title, note = classify_unit(old_text, new_text)
        return [DerivedUnit(
            id=f"{change['id']}#D1", parent_change_id=change["id"],
            category=category, title=title,
            old_text=_normalize(old_text), new_text=_normalize(new_text),
            coverage="unresolvable",
            note=note + " No isolated technical clause was parsed; verify the "
                 "original page/table directly.",
            order=1,
        )]

    units: list[DerivedUnit] = []
    for index, clause in enumerate(real, 1):
        category, title, note = classify_unit("", clause)
        units.append(DerivedUnit(
            id=f"{change['id']}#D{index}", parent_change_id=change["id"],
            category=category, title=title,
            old_text=_matching_old(old_text, clause) if new_text else clause,
            new_text=clause if new_text else "",
            coverage="analyzed" if category != "noise" else "not_analyzed",
            note=note, order=index,
        ))
    return units


def _clause_rows(text: str) -> list[str]:
    """Best-effort split of normalized text into clause-sized fragments.

    This is intentionally coarse: we split on sentence terminators and on runs of
    table-like ``<label> <value>`` tokens that differ from noise. A fragment that
    contains a threshold+disposition is kept whole so numbers/units survive.
    """
    if not text:
        return []
    pieces = re.split(r"(?<=[.;])\s+|\s{2,}", text)
    out: list[str] = []
    for piece in pieces:
        piece = piece.strip()
        if not piece:
            continue
        if out and "rework" in piece.lower() and "rework" not in out[-1].lower() \
                and len(out[-1].split()) < 12:
            out[-1] = out[-1] + " " + piece
        else:
            out.append(piece)
    return out


def _matching_old(old_text: str, clause: str) -> str:
    """Approximate the old-side clause corresponding to ``clause``.

    Not an exact reconstruction: if no token overlap is found we return {} (the
    clause is new). Exactness is deliberately not claimed.
    """
    if not old_text or not clause:
        return old_text
    keys = {w.lower() for w in re.findall(r"[A-Za-z]{4,}", clause)}
    if len(keys) < 3:
        return ""
    sentences = re.split(r"(?<=[.;])\s+", old_text)
    best, best_ratio = "", 0
    for sentence in sentences:
        s_keys = {w.lower() for w in re.findall(r"[A-Za-z]{4,}", sentence)}
        if not s_keys:
            continue
        overlap = len(keys & s_keys)
        ratio = overlap / len(keys)
        if ratio > best_ratio:
            best_ratio, best = ratio, sentence
    return best if best_ratio >= 0.5 else ""


# --------------------------------------------------------------------------
# Iteration 2: unit-scoped queries for Child-rule seeking.
# --------------------------------------------------------------------------

# Object / defect / process nouns that are strong technical carriers. These steer
# the retrieval query toward the *current rule* rather than document-number or
# revision stamps. Over-inclusion is fine; the ranker still scores by overlap.
TECHNO_NOUNS = re.compile(
    r"\b(?:sliders?|defects?|pinholes?|pin-holes?|pins?|islands?|bubbles?|lines?|"
    r"carriers?|wafers?|bars?|cavities?|cassettes?|platings?|glues?|glue[-\s]lines?"
    r"|transitions?|alignments?|overlays?|over-lays?|boxes?|pedestals?|poles?|pits?"
    r"|holes?|scratches?|residues?|corrosion|stains?|chipping|fins?|blades?|radius"
    r"|inspection|criterion|criteria|rework|returns?|rejects?|scraps?|acceptance|"
    r"tolerances?|limits?|thresholds?|procedures?|processes?|steps?|travelers?|"
    r"units?|areas?|mills?|uniformity|dimensions?|flatness|thickness|warpage|"
    r"out-of-spec|specifications?)\b",
    re.IGNORECASE,
)
# Numeric/unit/direction tokens that pin a concrete rule (thresholds, ranges).
TECHNO_VALUE = re.compile(
    r"\b\d+(?:\.\d+)?\s*(?:mils?|mm|um|[%µm\"'‹x]|in\.?)?\b"
    r"|\b(?:max|min|maximum|minimum|greater|less|more|least|at\s+least|up\s+to|"
    r"below|above|within|over\s+or\s+under)\b",
    re.IGNORECASE,
)
# Revision odometers (e.g. "AB.2", "AA.5 -> AB.3") are not rule content.
REVISION_ODO = re.compile(
    r"\b(?:rev(?:ision)?\.?|pca|ecr|ecn)\b[.\s]*[A-Z]{1,2}\d*\.?\d*"
    r"|\b[A-Z]{1,2}\d*\.?\d*\s*[;,]?\s*->?\s*[A-Z]{1,2}\d*\.?\d*\b",
    re.IGNORECASE,
)
DOC_NUMBER = re.compile(r"\b\d{7,}\b")
FIGURE_REF = re.compile(r"\bfigure\s+\d+\b", re.IGNORECASE)
# Timestamps / dates ("09 Nov 2026 at 16:03 GMT+08:00" -> stray number runs).
TIMESTAMP = re.compile(
    r"\b\d{1,2}\s+(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)\w*"
    r"[^.:;]{0,40}\b\d{1,2}[:h]\d{2}\b|\b\d{4}\s+(?:gmt|utc|pst|mst|cst|est)\b",
    re.IGNORECASE,
)


def _unit_field(unit, name: str, default: str = "") -> str:
    """Read ``name`` from a DerivedUnit dataclass or an equivalent dict."""
    value = getattr(unit, name, None)
    if value is not None:
        return str(value)
    if isinstance(unit, dict):
        return str(unit.get(name, default))
    return default


def unit_query(unit) -> str:
    """Build a compact technical query from a derived unit for Child-rule seeking.

    The unit may be a :class:`DerivedUnit` dataclass or the equivalent dict from
    the built inventory. The query keeps object/action/defect/disposition nouns
    and numeric/unit tokens while dropping document numbers, revision odometers,
    figure pointers, dates and reproduction stamps. Lexical rankers and the hybrid
    embedder both benefit from a clause that names the rule being changed instead
    of a large hunk that names the parent document.
    """
    category = _unit_field(unit, "category")
    new_text = _unit_field(unit, "new_text")
    old_text = _unit_field(unit, "old_text")
    text = (new_text + " " + old_text).strip()
    stripped = TIMESTAMP.sub(" ", DOC_NUMBER.sub(" ", REVISION_ODO.sub(
        " ", FIGURE_REF.sub(" ", _strip_only_stamps(text)))))
    if category in {"requirement", "reference"}:
        return stripped
    nouns = sorted({m.group(0).lower() for m in TECHNO_NOUNS.finditer(stripped)})
    # Prefer category words when available so the query names the rule type.
    if category in {"defect_threshold", "disposition_rule"} \
            and category.replace("_", " ") not in stripped.lower():
        nouns.insert(0, category.replace("_", " "))
    values = [m.group(0).lower() for m in TECHNO_VALUE.finditer(stripped)]
    terms = list(dict.fromkeys([*nouns, *values]))
    # A bare threshold row may have few words ("0.001\" Max each").
    return " ".join(terms[:24]) if terms else _normalize(stripped)


def change_units_for(change: dict, inventory: dict) -> list[dict]:
    """Return the derived technical units for ``change`` id, or []."""
    if not inventory:
        return []
    for entry in inventory.get("per_change", []):
        if entry.get("change_id") == change["id"]:
            return [u for u in entry.get("units", [])
                    if u.get("coverage") == "analyzed"]
    return []

def change_priority(change: dict, inventory: dict | None = None) -> int:
    """Order processing, not severity; all original changes remain in the ledger."""
    if change["category"] in {"administrative", "editorial"}:
        return 5
    if change["category"] == "reference":
        return 4
    units = change_units_for(change, inventory or {})
    categories = {u["category"] for u in units} if units else {
        u.category for u in split_units(change) if u.coverage == "analyzed"
    }
    if "disposition_rule" in categories:
        return 0
    if change["category"] in {"requirement", "terminology"} or categories & {"defect_threshold", "requirement"}:
        return 1
    if "section_criteria" in categories:
        return 2
    if categories:
        return 3
    text = change.get("new_text", "") + " " + change.get("old_text", "")
    return 5 if _is_revision_history(text) or any(
        pattern.search(text) for pattern in NOISE_TOKEN_HINTS
    ) else 3


def is_cover_or_revision_only(inventory: dict, change_id: str) -> bool:
    """True when a change's only recovered units are non-current-clause categories.

    Used so a cover page / revision-history parent change is surfaced as needing
    the *current clause* to be fetched rather than forced into an impact claim.
    """
    if not inventory:
        return False
    for entry in inventory.get("per_change", []):
        if entry.get("change_id") != change_id:
            continue
        units = entry.get("units", [])
        if not units:
            return False
        return all(u.get("category") in {"administrative", "revision_hint", "noise"}
                   for u in units)
    return False


def build_inventory(changes: Sequence[dict]) -> dict:
    """Build the complete Parent technical-change inventory.

    Returns a ledger suitable for iteration 1 acceptance: every raw CHG id is
    represented, every recovered technical clause gets a derived unit, and each
    unit is marked ``analyzed`` / ``not_analyzed`` / ``unresolvable`` with the
    reason. No change is silently dropped.
    """
    entries = []
    counts = {"analyzed": 0, "not_analyzed": 0, "unresolvable": 0, "noise": 0}
    for change in changes:
        units = split_units(change)
        covered = [u for u in units if u.coverage == "analyzed"]
        entries.append({
            "change_id": change["id"],
            "category": change["category"],
            "title": change["title"],
            "operation": change["operation"],
            "units": [{
                "id": u.id, "parent_change_id": u.parent_change_id,
                "category": u.category, "title": u.title,
                "old_text": u.old_text, "new_text": u.new_text,
                "coverage": u.coverage, "note": u.note, "order": u.order,
            } for u in units],
            "has_technical_unit": bool(covered),
            "technical_unit_count": len(covered),
        })
        for u in units:
                    if u.category == "noise":
                        counts["noise"] += 1
                    elif u.coverage == "analyzed":
                        counts["analyzed"] += 1
                    elif u.coverage == "not_analyzed":
                        counts["not_analyzed"] += 1
                    else:
                        counts["unresolvable"] += 1
    return {
        "policy": "change-inventory-v2",
        "scope": "Derived analysis units on top of the deterministic paragraph diff; "
                 "the original CHG ids remain authoritative and unmodified.",
        "per_change": entries,
        "summary": {
            "raw_changes": len(changes),
            "raw_changes_with_technical_unit": sum(
                1 for e in entries if e["has_technical_unit"]),
            "derived_units": sum(len(e["units"]) for e in entries),
            "technical_units": sum(e["technical_unit_count"] for e in entries),
            "counts": counts,
        },
        "limitations": [
            "Derived units are text-derived signals, not verified business rules. "
            "Numbers/units are preserved verbatim; their semantics still require the "
            "iteration-3 comparability check.",
            "Old-side clause matching is approximate and only used to classify the "
            "edit; it is not an exact reconstruction.",
        ],
    }