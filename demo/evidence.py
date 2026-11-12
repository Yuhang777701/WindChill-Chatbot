from __future__ import annotations

from copy import deepcopy
import hashlib
import json

from llm import ChatError

class VerifiedEvidence:
    """Program-produced facts, separate from model prose and recent history."""

    def __init__(self, session: dict, origin: str):
        self.origin = origin
        retained = session.setdefault("verified_evidence", {"origin": origin, "records": {}})
        if retained["origin"] != origin:
            raise ChatError("Verified evidence belongs to another Windchill origin.", 500)
        self.records: dict[str, dict] = retained["records"]

    def retain(self, turn: dict) -> None:
        if turn.get("status") != "complete":
            return
        for field in ("tool_evidence", "tree_evidence", "version_evidence"):
            value = turn.get(field)
            if value:
                # Identity includes the complete program facts, not a model-written summary.
                key = field + ":" + hashlib.sha256(
                    json.dumps(value, sort_keys=True, ensure_ascii=False).encode("utf-8")
                ).hexdigest()
                self.records.pop(key, None)
                self.records[key] = {"kind": field, "value": deepcopy(value)}
        for source in turn.get("sources", []):
            key = "source:" + turn.get("snapshot_id", "") + ":" + source["id"]
            self.records.pop(key, None)
            self.records[key] = {
                "kind": "content", "snapshot_id": turn.get("snapshot_id", ""),
                "value": deepcopy(source),
            }

    def context(self, limit: int = 24000) -> dict:
        result: dict = {
            "origin": self.origin,
            "scope": "Previously verified historical evidence, not a fresh permission or latest-version check.",
            "records": [], "omitted_records": 0,
        }
        ordered = list(reversed(list(self.records.values())))
        ordered.sort(key=lambda item: item["kind"] == "content")
        for record in ordered:
            candidate = {**result, "records": [*result["records"], record]}
            if len(json.dumps(candidate, ensure_ascii=False)) > limit:
                result["omitted_records"] += 1
            else:
                result["records"].append(record)
        return result
