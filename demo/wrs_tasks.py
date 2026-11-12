from __future__ import annotations

from copy import deepcopy
import hashlib
import json
import re
import time
import uuid
from collections.abc import Callable

from chat import now, validate_shape
from llm import ChatError, WRS_READ_TASK_SCHEMA

MAX_TARGETS = 12
MAX_REQUESTS = 60
MAX_SECONDS = 90


class ReadTaskStop(ChatError):
    pass


class ReadTaskLimit(ReadTaskStop):
    pass


def selections(items: list[dict]) -> list[dict]:
    result = []
    seen = set()
    for item in items:
        number, version = item["number"].upper(), item["version"]
        if not re.fullmatch(r"[A-Z0-9][A-Z0-9._-]{0,79}", number):
            raise ChatError("The read task contains an invalid document number.", 422)
        if len(version) > 80 or (version and not re.fullmatch(r"[A-Z]+(?:\.[1-9]\d*)?", version)):
            raise ChatError("The read task contains an unsupported version.", 422)
        key = (number, version)
        if key in seen:
            raise ChatError("The read task repeated a document/version target.", 422)
        seen.add(key)
        result.append({"number": number, "version": version})
    return result


def relation_groups(session: dict) -> dict[str, dict]:
    groups: dict[str, dict] = {}

    def add(label: str, targets: list[dict]) -> None:
        if not targets or len(groups) >= 8:
            return
        targets = [{"number": item["number"], "version": item["version"]} for item in targets]
        identity = hashlib.sha256(json.dumps(targets, sort_keys=True).encode()).hexdigest()[:20]
        groups.setdefault(identity, {"id": identity, "label": label, "count": len(targets), "targets": targets})

    draft = session.get("read_task_draft")
    if draft:
        add("Pending requested documents: " + draft["goal"][:240], draft["targets"])
    task = session.get("read_task")
    if task:
        add("Previous read task roots", task["targets"])
    for turn in reversed(session["turns"]):
        add("Previously requested documents", turn.get("wrs_plan", {}).get("selections", []))
        task = turn.get("task_evidence")
        if task:
            for step in reversed(task["steps"]):
                for row in step["rows"]:
                    if row["status"] == "succeeded":
                        result = row["result"]
                        add(f"Relations of {result['number']} {result['version']}",
                            result.get("children", []))
        tree = turn.get("tree_evidence")
        if tree:
            add(f"{tree['root_number']} {tree['root_version']} {tree['direction']}", tree["children"])
    tree = session.get("wrs_context", {}).get("tree")
    if tree:
        add(f"{tree['root_number']} {tree['root_version']} {tree['direction']}", tree["children"])
    return groups


def create_task(spec: dict, route: dict, groups: dict, previous: dict | None, origin: str) -> dict:
    validate_shape(spec, WRS_READ_TASK_SCHEMA, "read_task")
    definitions = spec["steps"]
    for index, step in enumerate(definitions):
        source = step["source"]
        if source == "targets":
            if step["take"] != "roots" or step["condition"] != "all":
                raise ChatError("The complete initial task scope cannot be filtered.", 422)
        else:
            source_index = int(source[-1]) - 1
            if source_index >= index:
                raise ChatError("Read task steps may only reference earlier results; cycles are forbidden.", 422)
            parent = definitions[source_index]
            if (step["take"] == "children" or step["condition"] == "nonempty") and parent["tool"] != "relations":
                raise ChatError("This read task step requires prior relation results.", 422)
            if step["take"] == "children" and step["condition"] != "all":
                raise ChatError("A child scope cannot use a root-count filter.", 422)
        if step in definitions[:index]:
            raise ChatError("The read task repeated an identical step.", 422)
    if definitions[0]["source"] != "targets":
        raise ChatError("The first step must cover every task target.", 422)
    if spec["scope"] == "resume":
        if spec["targets"] or spec["group_id"] or not previous or previous["origin"] != origin:
            raise ChatError("No matching read task is available to resume.", 422)
        if previous["status"] == "complete" or definitions != [step["definition"] for step in previous["steps"]]:
            raise ChatError("Resume must preserve the unfinished task and its required steps.", 422)
        task = deepcopy(previous)
    else:
        if spec["scope"] == "group":
            if spec["targets"] or spec["group_id"] not in groups:
                raise ChatError("The read task referenced an unavailable document group.", 422)
            targets = selections(groups[spec["group_id"]]["targets"])
        else:
            if spec["group_id"]:
                raise ChatError("Explicit read targets cannot also select a group.", 422)
            targets = selections(spec["targets"])
        if not 1 <= len(targets) <= MAX_TARGETS:
            raise ChatError(f"Read tasks support 1-{MAX_TARGETS} targets per step. Narrow the scope explicitly; no targets were dropped.", 422)
        task = {
            "id": uuid.uuid4().hex, "origin": origin, "goal": spec["goal"], "created_at": now(),
            "targets": targets, "api_requests": 0,
            "steps": [{"definition": deepcopy(step), "rows": [], "status": "pending"} for step in definitions],
        }
    requested = selections(route["selections"])
    actual = task["targets"]
    def covered(item: dict) -> bool:
        for target in actual:
            if target["number"] != item["number"]:
                continue
            version = item["version"]
            if not version or target["version"] == version:
                return True
            if "." not in version and target["version"].startswith(version + "."):
                return True
        return False

    if requested and (len(requested) != len(actual) or not all(covered(item) for item in requested)):
        raise ChatError("The task plan omitted or changed an explicit requested target/version.", 422)
    task.update(status="running", error="", updated_at=now(), attempt_api_requests=0)
    task.pop("error_status", None)
    return task


class ReadBudget:
    def __init__(self, request: Callable[[str, bool], dict], task: dict):
        self.request = request
        self.task = task
        self.started = time.monotonic()

    def check(self) -> None:
        if time.monotonic() - self.started >= MAX_SECONDS:
            raise ReadTaskLimit("The read task retrieval time budget was reached. Completed results are saved; ask to continue.", 422)

    def __call__(self, url: str, binary: bool) -> dict:
        self.check()
        if binary or "/PrimaryContent" in url:
            raise ChatError("Metadata/relation tasks cannot request original content.", 403)
        if self.task["attempt_api_requests"] >= MAX_REQUESTS:
            raise ReadTaskLimit("The read task API request budget was reached. Completed results are saved; ask to continue.", 422)
        self.task["api_requests"] += 1
        self.task["attempt_api_requests"] += 1
        return self.request(url, False)


def step_targets(task: dict, definition: dict) -> list[dict]:
    if definition["source"] == "targets":
        return deepcopy(task["targets"])
    parent = task["steps"][int(definition["source"][-1]) - 1]
    targets = {}
    for row in parent["rows"]:
        if row["status"] != "succeeded":
            continue
        result = row["result"]
        if definition["condition"] == "nonempty" and result["direct_child_count"] == 0:
            continue
        values = result["children"] if definition["take"] == "children" else [result]
        for item in values:
            key = (item["number"], item["version"])
            targets.setdefault(key, {"number": key[0], "version": key[1]})
    return list(targets.values())


def update_progress(task: dict) -> None:
    rows = [row for step in task["steps"] for row in step["rows"]]
    unresolved = sum(len(step.get("pending_targets", [])) for step in task["steps"])
    task["progress"] = {
        "total": len(rows) + unresolved,
        "succeeded": sum(row["status"] == "succeeded" for row in rows),
        "failed": sum(row["status"] == "failed" for row in rows),
        "pending": sum(row["status"] == "pending" for row in rows) + unresolved,
        "steps_completed": sum(step["status"] == "complete" for step in task["steps"]),
        "steps_total": len(task["steps"]),
    }
    task["updated_at"] = now()


def run_task(task: dict, query: Callable[[dict, dict], dict], persist: Callable[[], None],
             progress: Callable[[str], None]) -> None:
    def save() -> None:
        update_progress(task)
        persist()

    save()
    try:
        for index, step in enumerate(task["steps"], 1):
            targets = step_targets(task, step["definition"])
            if len(targets) > MAX_TARGETS:
                step.update(status="blocked", rows=[], pending_targets=targets)
                save()
                raise ReadTaskLimit(
                    f"Step {index} resolves to {len(targets)} targets, above the {MAX_TARGETS}-target limit. "
                    "No subset was silently selected; narrow the scope explicitly.", 422)
            step.pop("pending_targets", None)
            prior = {(row["target"]["number"], row["target"]["version"]): row for row in step["rows"]}
            step["rows"] = [
                prior.get((target["number"], target["version"]), {"target": target, "status": "pending"})
                for target in targets
            ]
            for row in step["rows"]:
                if row["status"] == "failed":
                    row["status"] = "pending"
            save()
            for item, row in enumerate(step["rows"], 1):
                if row["status"] == "succeeded":
                    continue
                progress(f"Read task step {index}/{len(task['steps'])}: document {item}/{len(targets)}")
                try:
                    result = query(row["target"], step["definition"])
                except ReadTaskStop:
                    raise
                except ChatError as error:
                    if error.status == 401:
                        raise
                    row.update(status="failed", error=str(error), error_status=error.status, attempted_at=now())
                else:
                    row.update(status="succeeded", result=result)
                    row.pop("error", None)
                    row.pop("error_status", None)
                    if step["definition"]["source"] == "targets":
                        for target in task["targets"]:
                            if target == row["target"]:
                                target["version"] = result["version"]
                        row["target"]["version"] = result["version"]
                save()
            step["status"] = "complete" if all(row["status"] == "succeeded" for row in step["rows"]) else "partial"
            save()
        task["status"] = "complete" if all(step["status"] == "complete" for step in task["steps"]) else "partial"
    except ChatError as error:
        task.update(status="blocked", error=str(error), error_status=error.status)
    finally:
        save()


def task_summary(task: dict) -> dict:
    result = {key: deepcopy(task[key]) for key in
              ("id", "goal", "status", "targets", "progress", "error", "origin", "updated_at", "api_requests")}
    result["detail_note"] = "Long text fields may be shortened here; full metadata, errors and requested lists are saved in the task evidence card and export."
    result["steps"] = []
    list_rows = []
    for step in task["steps"]:
        rows = []
        for row in step["rows"]:
            value = {key: deepcopy(row[key]) for key in ("target", "status", "error") if key in row}
            if "error" in value:
                value["error"] = value["error"][:240]
            if row["status"] == "succeeded":
                value["result"] = {
                    key: (item[:120] if isinstance(item, str) else item)
                    for key, item in row["result"].items()
                    if key not in {"number", "version", "children", "coverage", "object_id"}
                }
                if step["definition"]["view"] == "list" and "children" in row["result"]:
                    value["result"]["full_child_list"] = "Available in the saved task evidence card and answer export."
                    list_rows.append((value["result"], row["result"]["children"]))
            rows.append(value)
        result["steps"].append({"definition": step["definition"], "status": step["status"], "rows": rows,
                                "pending_target_count": len(step.get("pending_targets", []))})
    if len(json.dumps(result, ensure_ascii=False)) > 22000:
        for step in result["steps"]:
            for row in step["rows"]:
                if "result" in row:
                    for key in ("name", "state", "last_modified"):
                        row["result"].pop(key, None)
                if "error" in row:
                    row["error"] = row["error"][:160]
        result["detail_note"] = "Long metadata/error fields omitted from model context; full values are in the evidence card and export."
    for output, children in list_rows:
        output["children"] = [
            {"number": child["number"], "version": child["version"], "name": child.get("name", "")[:120]}
            for child in children
        ]
        if len(json.dumps(result, ensure_ascii=False)) > 22000:
            output.pop("children")
    return result
