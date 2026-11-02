from __future__ import annotations

import base64
from copy import deepcopy
import hashlib
import json
import re
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor, TimeoutError
from pathlib import Path
from typing import Callable, Protocol

from chat import ChatService, SessionStore, now, validate_shape
from llm import ChatError, WRS_PLAN_SCHEMA
from wrs import WrsClient, latest_major_pair, latest_major_versions, prepare_case, prepare_documents

CASE_ID = "wrs-conversation-v1"
NUMBER = "ST1126-2"


class BrowserConnection(Protocol):
    def open(self) -> None: ...
    def check(self) -> bool: ...
    def request(self, url: str, binary: bool) -> dict: ...
    def tree(self, document: dict) -> dict: ...
    def close(self) -> None: ...

TREE_READ = r"""() => {
  const panel = document.getElementById("table__whereUsed.view_TABLE");
  if (!panel) return {error:"Document Tree has not loaded."};
  const store = window.Ext?.getCmp("whereUsed.view")?.getStore();
  const rows = Array.from(panel.querySelectorAll(".x-grid3-row"));
  const total = store?.getTotalCount(), loaded = store?.getCount();
  if (!Number.isInteger(total) || total !== loaded || total !== rows.length || !total)
    return {error:"Document Tree is incomplete or still loading."};
  const filters = Array.from(panel.querySelectorAll('input[type="text"]')).map(n=>n.value);
  if (!filters.includes("Latest")) return {error:"Document Tree must use its Latest view."};
  return {total, nodes:rows.map(row => ({
    level:Number(row.className.match(/ux-maximgb-tg-level-(\d+)/)?.[1] ?? -1),
    number:row.querySelector(".x-grid3-col-number")?.textContent.trim(),
    versions:Array.from(row.querySelectorAll(".x-grid3-col-groupedVersions a")).map(a=>a.textContent.trim())
  }))};
}"""


def tree_selection(raw: dict, number: str) -> list[dict]:
    if raw.get("error"):
        raise ChatError(raw["error"], 502)
    nodes = raw.get("nodes")
    if not isinstance(nodes, list) or raw.get("total") != len(nodes):
        raise ChatError("Document Tree returned an invalid node count.", 502)
    roots = [node for node in nodes if node.get("level") == 0]
    if len(roots) != 1 or roots[0].get("number") != number:
        raise ChatError("Document Tree root does not match the selected parent.", 502)
    children = []
    seen = {number}
    for node in nodes:
        if node.get("level") == 0:
            continue
        if node.get("level") != 1:
            raise ChatError("The demo requires the initial, direct-child Document Tree view.", 422)
        versions = node.get("versions")
        child = node.get("number")
        if (
            not isinstance(child, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,79}", child)
            or child in seen or not isinstance(versions, list) or len(versions) != 1
            or not isinstance(versions[0], str) or not re.fullmatch(r"[A-Z0-9]+\.[1-9]\d*", versions[0])
        ):
            raise ChatError("A tree node has an ambiguous document/version. No source was substituted.", 422)
        seen.add(child)
        children.append({"number": child, "version": versions[0]})
    if len(children) > 10:
        raise ChatError("Document Tree exceeds the ten-downstream-file demo limit; no partial analysis was made.", 422)
    return children


class CachedClient(WrsClient):
    def __init__(self, base: str, request: Callable, directory: Path, known: list[dict] | None = None):
        super().__init__(base, request)
        self.directory = directory
        self.known = known if known is not None else []

    def resolve(self, number: str, version: str) -> dict:
        matches = [doc for doc in self.known if doc["Number"] == number and doc["Version"] == version]
        if matches:
            if len({doc["ID"] for doc in matches}) != 1:
                raise ChatError("The retained object identity is ambiguous.", 422)
            return matches[0]
        document = super().resolve(number, version)
        self.known.append(document)
        return document

    def download(self, document: dict, directory: Path) -> tuple[str, dict]:
        key = hashlib.sha256(document["ID"].encode()).hexdigest()
        folder = self.directory / key
        manifest = folder / "source.json"
        if manifest.exists():
            try:
                cached = json.loads(manifest.read_text(encoding="utf-8"))
                provenance = cached["provenance"]
                filename = cached["filename"]
                if Path(filename).name != filename:
                    raise ValueError("Invalid cache filename")
                body = (folder / filename).read_bytes()
                if hashlib.sha256(body).hexdigest() != provenance["sha256"]:
                    raise ValueError("Invalid cache hash")
                if provenance["object_id"] != document["ID"] or provenance["version"] != document["Version"]:
                    raise ValueError("Invalid cache identity")
                metadata = {
                    "ID": provenance["content_id"], "FileName": provenance["original_filename"],
                    "FileSize": provenance["bytes"],
                }
            except (ValueError, KeyError, TypeError):
                raise ChatError("The retained source cache failed validation. Ask for a fresh version check to reacquire files.", 422) from None
            name, _ = self.store_file(document, metadata, {"encoded": base64.b64encode(body).decode()}, directory)
            return name, provenance
        folder.mkdir(parents=True, exist_ok=True)
        name, provenance = super().download(document, directory)
        (folder / name).write_bytes((directory / name).read_bytes())
        temporary = manifest.with_suffix(".tmp")
        temporary.write_text(json.dumps({"filename": name, "provenance": provenance}), encoding="utf-8")
        temporary.replace(manifest)
        return name, provenance


def empty_case() -> dict:
    return {
        "case_id": CASE_ID, "parents": {}, "children": [], "changes": [], "pairs": [],
        "missing_references": [], "scenario": {
            "version_source": "No source acquired.", "relationship_source": "No tree queried.",
        },
    }


def validate_wrs_plan(plan: dict) -> None:
    validate_shape(plan, WRS_PLAN_SCHEMA, "routing")
    if not 0 < len(plan["query"].strip()) <= 6000 or len(plan["clarification"]) > 1000:
        raise ChatError("The router returned an invalid query or clarification.")
    if (plan["mode"] == "clarification") != bool(plan["clarification"].strip()):
        raise ChatError("The router returned an inconsistent clarification.")
    seen = set()
    for selection in plan["selections"]:
        number, version = selection["number"], selection["version"]
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,79}", number):
            raise ChatError("The router returned an invalid document number.")
        if version and not re.fullmatch(r"[A-Z]+(?:\.[1-9]\d*)?", version):
            raise ChatError("The router returned an unsupported document version.")
        key = (number.upper(), version)
        if key in seen:
            raise ChatError("The router repeated a source selection.")
        seen.add(key)
    if plan["mode"] in {"conversation", "clarification", "follow_up"} and (
        plan["selections"] or plan["freshness"] != "reuse"
    ):
        raise ChatError("A conversational answer cannot request source acquisition.")


def plain_turn(question: str, title: str, summary: str, mode: str, *, limitations: list[str] | None = None) -> dict:
    return {
        "id": uuid.uuid4().hex, "question": question, "created_at": now(),
        "status": "complete", "mode": mode, "model": "Program-computed metadata",
        "duration_ms": 0, "sources": [], "coverage": [], "validation_errors": [],
        "answer": {
            "title": title, "summary": summary, "citations": [], "parent_changes": [], "documents": [],
            "recommended_actions": [], "limitations": limitations or [],
            "follow_up_questions": [],
        },
    }


class WrsConversation:
    def __init__(
        self, base: str, directory: Path, service_factory: Callable[[dict], ChatService],
        browser_factory: Callable[[str], BrowserConnection],
    ):
        self.base = WrsClient(base, lambda url, binary: {}).base
        self.directory = directory
        self.store = SessionStore(directory / "conversations", CASE_ID)
        self.service_factory = service_factory
        self.browser_factory = browser_factory
        self.browser: BrowserConnection | None = None
        self._client: WrsClient | None = None
        self.stage = "问题理解"
        self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="wrs-chat")
        self.lock = threading.Lock()
        self.state = {"busy": False, "connected": False, "message": "连接已登录的 Windchill 页面后直接提问；无需导入文件。"}

    def status(self) -> dict:
        with self.lock:
            return dict(self.state)

    def progress(self, message: str) -> None:
        with self.lock:
            self.state["message"] = message

    def snapshot(self, session_id: str, requested: str = "") -> dict | None:
        session = self.store.load(session_id)
        snapshot_id = session.get("wrs_context", {}).get("snapshot_id")
        if requested:
            allowed = {turn.get("snapshot_id") for turn in session["turns"]} | {snapshot_id}
            if requested not in allowed:
                raise ChatError("This source snapshot does not belong to the conversation.", 403)
            snapshot_id = requested
        if not snapshot_id:
            return None
        if not re.fullmatch(r"[a-f0-9]{20}", snapshot_id):
            raise ChatError("The conversation contains an invalid snapshot identity.", 500)
        path = self.directory / "snapshots" / (snapshot_id + ".json")
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (ValueError, OSError):
            raise ChatError("The retained source snapshot cannot be read.", 500) from None
        return data

    def ask(self, session_id: str, question: str) -> dict:
        if not isinstance(question, str) or not 0 < len(question.strip()) <= 6000:
            raise ChatError("Enter a question between 1 and 6,000 characters.", 400)
        self.store.load(session_id)
        with self.lock:
            if self.state["busy"]:
                raise ChatError("A WRS answer is already in progress. Wait before retrying.", 409)
            self.state.update(busy=True, message="正在理解问题和对话上下文…")
        future = self.executor.submit(self._ask, session_id, question.strip())
        try:
            return future.result(timeout=280)
        except TimeoutError:
            raise ChatError("WRS is still processing. Reopen this conversation after completion; do not submit a duplicate.", 504) from None

    def _connect(self) -> WrsClient:
        if self.browser is None:
            self.browser = self.browser_factory(self.base)
        self.browser.open()
        if not self.browser.check():
            raise ChatError("连接的 Windchill 页面尚未通过登录验证。请检查该页面的公司登录后重试；无需导入文件。", 401)
        with self.lock:
            self.state["connected"] = True
        return WrsClient(self.base, self.browser.request)

    def _live(self) -> WrsClient:
        if self._client is None:
            self.stage = "Windchill 连接／读取"
            self.progress("正在连接已有 Windchill 页面并读取所需数据…")
            self._client = self._connect()
        return self._client

    def _root(self, context: dict) -> dict:
        if not context.get("rows") and context.get("old") and context.get("new"):
            context["rows"] = [context["old"], context["new"]]
        if not context.get("rows"):
            rows = self._live().documents(NUMBER)
            latest = latest_major_versions(rows, NUMBER)[-1]
            # Older sessions may already pin a version; do not silently move that pin.
            if context.get("new") and context["new"]["ID"] != latest["ID"]:
                raise ChatError("保留版本与当前查询不同，请明确查询最新版本后再继续。已有快照未替换。", 409)
            context.update(rows=rows, new=latest, queried_at=now())
        context.setdefault("cache_id", uuid.uuid4().hex)
        return context["new"]

    def _pair(self, context: dict) -> tuple[dict, dict]:
        self._root(context)
        old, new = latest_major_pair(context["rows"], NUMBER)
        context.update(old=old, new=new)
        return old, new

    def _tree(self, context: dict) -> dict:
        root = self._root(context)
        if "tree" not in context:
            self._live()
            if self.browser is None:
                raise ChatError("Windchill 页面未连接。", 401)
            self.stage = "Document Tree 读取"
            self.progress("正在读取 Document Tree / Latest 的直接下游…")
            tree = self.browser.tree(root)
            if tree.get("root_id") != root["ID"] or tree.get("view") != "Latest" or tree.get("scope") != "direct_children":
                raise ChatError("Document Tree 的根节点、版本或范围不匹配。", 502)
            children = tree.get("children")
            if not isinstance(children, list):
                raise ChatError("Document Tree 未返回完整节点列表。", 502)
            tree_selection({"total": len(children) + 1, "nodes": [
                {"level": 0, "number": NUMBER},
                *[{"level": 1, "number": child.get("number"), "versions": [child.get("version")]} for child in children],
            ]}, NUMBER)
            context["tree"] = {**tree, "fetched_at": tree.get("fetched_at") or now()}
        return context["tree"]

    def _selections(self, plan: dict, context: dict) -> list[dict]:
        requested = plan["selections"]
        if not requested:
            requested = (
                self._tree(context)["children"] if plan["mode"] == "impact_analysis"
                else context.get("active_selections") or [{"number": NUMBER, "version": ""}]
            )
        result = []
        for selection in requested:
            number, version = selection["number"].upper(), selection["version"]
            if number == NUMBER:
                self._root(context)
                if version:
                    rows = [row for row in context["rows"] if (
                        row["Version"] == version if "." in version else row["Revision"] == version
                    )]
                    document = latest_major_versions(rows, NUMBER)[-1]
                else:
                    document = context["new"]
                exact = {"number": number, "version": document["Version"]}
            else:
                tree = self._tree(context)
                matches = [child for child in tree["children"] if child["number"].upper() == number]
                if len(matches) != 1:
                    raise ChatError(f"{number} 不在本次 Document Tree 的直接下游范围内；没有获取或替换其他文件。", 422)
                exact = matches[0]
                if version and version not in {exact["version"], exact["version"].split(".")[0]}:
                    raise ChatError(f"请求的 {number} {version} 不在当前树范围；当前为 {exact['version']}，未静默换版。", 422)
            if exact in result:
                raise ChatError("Multiple requested selections resolved to the same version.", 422)
            result.append(exact)
        return result

    def _cached_client(self, context: dict) -> CachedClient:
        if not re.fullmatch(r"[a-f0-9]{32}", context["cache_id"]):
            raise ChatError("Invalid retained cache identity.", 500)
        known = context.setdefault("resolved", [])
        for doc in context["rows"]:
            if not any(item["ID"] == doc["ID"] for item in known):
                known.append(doc)
        return CachedClient(
            self.base, lambda url, binary: self._live().request(url, binary),
            self.directory / "cache" / context["cache_id"], known,
        )

    def _save_snapshot(self, session: dict, context: dict, data: dict) -> None:
        snapshots = self.directory / "snapshots"
        snapshots.mkdir(exist_ok=True)
        path = snapshots / (data["case_id"] + ".json")
        temporary = path.with_suffix(".tmp")
        temporary.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        temporary.replace(path)
        context["snapshot_id"] = data["case_id"]
        session["wrs_context"] = context
        self.store.save(session)

    def _run_analysis(
        self, session: dict, question: str, data: dict, plan: dict, ids: list[str],
        previous: dict | None = None, tool_result: dict | None = None,
    ) -> dict:
        self.stage = "检索／模型生成与证据校验"
        self.progress("正在基于保留原文回答并校验引用…" if previous else "正在检索相关条款、生成答案并校验引用…")
        service = self.service_factory(data)
        service.answer_language = "Chinese" if re.search(r"[\u3400-\u9fff]", question) else "English"
        service.strict_comparison_coverage = True
        service.bind_impact_citations = True
        service.store = SessionStore(self.directory / "analysis_sessions", data["case_id"])
        service.store.save({**session, "case_id": data["case_id"]})
        legacy_mode = plan["mode"] if plan["mode"] in {
            "conversation", "clarification", "document_qa", "change_summary", "impact_analysis",
        } else "conversation"
        inner = {
            "mode": "document_qa" if previous else legacy_mode,
            "document_ids": ids, "change_ids": [], "query": plan["query"], "clarification": "",
        }
        result = service.ask(
            session["id"], question, plan=inner, evidence_turn=previous, tool_result=tool_result,
        )
        turn = result["turns"][-1]
        if data["case_id"] != CASE_ID:
            turn["snapshot_id"] = data["case_id"]
        if previous:
            turn["mode"] = "follow_up"
        elif plan["mode"] not in {
            "conversation", "clarification", "document_qa", "change_summary", "impact_analysis",
        }:
            turn["mode"] = plan["mode"]
        return turn

    def _tool_reply(
        self, session: dict, question: str, plan: dict, mode: str,
        result: dict, verified_details: list[str],
    ) -> dict:
        reply_plan = {
            **plan, "mode": "conversation", "selections": [], "freshness": "reuse",
            "query": f"Answer the user's question using the verified {mode} tool result.",
            "clarification": "",
        }
        turn = self._run_analysis(
            session, question, empty_case(), reply_plan, [],
            tool_result={"operation": mode, "result": result},
        )
        turn["mode"] = mode
        turn["tool_evidence"] = result
        summary = turn["answer"]["summary"]
        missing = [line for line in verified_details if line not in summary]
        if missing:
            turn["answer"]["summary"] = summary.rstrip() + "\n\n程序核对结果：\n" + "\n".join(missing)
        if result.get("fetched_at"):
            turn["answer"]["limitations"].append(
                f"查询范围：{result.get('scope', 'Document Tree / Latest')}；读取时间：{result['fetched_at']}。"
            )
        elif result.get("queried_at"):
            turn["answer"]["limitations"].append(
                f"元数据读取时间：{result['queried_at']}；生命周期状态不等同正式生效判定。"
            )
        if result.get("disclaimer"):
            turn["answer"]["limitations"].append(result["disclaimer"])
        return turn

    def _answer(self, session: dict, question: str, plan: dict, context: dict) -> dict:
        mode = plan["mode"]
        if mode == "clarification":
            return plain_turn(question, "确认一下", plan["clarification"], mode)
        if mode == "conversation":
            return self._run_analysis(session, question, empty_case(), plan, [])
        if mode == "follow_up":
            previous = next((turn for turn in reversed(session["turns"]) if turn["status"] == "complete"), None)
            if not previous:
                return plain_turn(question, "确认一下", "你想让我解释哪份文档或哪一条回答？", "clarification")
            if not previous.get("sources"):
                reply_plan = {**plan, "mode": "conversation"}
                turn = self._run_analysis(session, question, empty_case(), reply_plan, [])
                turn["mode"] = "follow_up"
                return turn
            data = self.snapshot(session["id"], previous["snapshot_id"])
            if data is None:
                raise ChatError("The previous answer's source snapshot is unavailable.", 500)
            return self._run_analysis(session, question, data, plan, [], previous)

        if mode in {"tree_count", "tree_list", "version_check", "change_summary"}:
            if any(item["number"].upper() != NUMBER for item in plan["selections"]):
                raise ChatError("此操作仅适用于 ST1126-2；下游正文可单独提问，未查询其他根文档。", 422)
        if mode == "version_check":
            self._root(context)
            majors = latest_major_versions(context["rows"], NUMBER)
            old = majors[-2] if len(majors) > 1 else None
            new = majors[-1]
            previous_major = session.get("wrs_context", {}).get("new", {}).get("Revision")
            result = {
                "number": NUMBER, "previous_major": old["Revision"] if old else None, "latest_major": new["Revision"],
                "old_version": old["Version"] if old else None, "latest_version": new["Version"],
                "old_state": old.get("State", {}).get("Display", "未提供") if old else None,
                "latest_state": new.get("State", {}).get("Display", "未提供"),
                "same_major_as_previous_check": previous_major == new["Revision"],
                "queried_at": context["queried_at"],
                "has_comparison_baseline": old is not None,
                "disclaimer": "当前可见版本不代表今天发布或正式生效。",
            }
            verified_details = [f"最新大版本 {new['Revision']} · {new['Version']}"]
            if old:
                verified_details.insert(0, f"{old['Revision']} → {new['Revision']}")
                verified_details.insert(1, f"{old['Version']} → {new['Version']}")
                verified_details.append(str(result["old_state"]))
            else:
                result["disclaimer"] += " 当前只看到一个大版本，不能据此比较更新前后差异。"
            turn = self._tool_reply(
                session, question, plan, mode, result, [*verified_details, str(result["latest_state"])],
            )
            turn["version_evidence"] = {"old": old, "new": new, "queried_at": context["queried_at"]}
            return turn
        if mode in {"tree_count", "tree_list"}:
            tree = self._tree(context)
            result = {
                "root": NUMBER, "view": tree["view"], "scope": tree["scope"],
                "root_excluded": True, "direct_child_count": len(tree["children"]),
                "children": tree["children"] if mode == "tree_list" else [],
                "fetched_at": tree["fetched_at"],
                "disclaimer": "仅当前树视图的直接子项，不包含根节点或更深层级。",
            }
            details = [f"直接下游数量：{len(tree['children'])}"]
            if mode == "tree_list":
                details.extend(f"{child['number']} {child['version']}" for child in tree["children"])
            turn = self._tool_reply(session, question, plan, mode, result, details)
            turn["tree_evidence"] = tree
            return turn
        if mode == "metadata":
            selections = self._selections(plan, context)
            client = self._cached_client(context)
            docs = [client.resolve(item["number"], item["version"]) for item in selections]
            records = [{
                "number": doc["Number"], "name": doc.get("Name", "名称未提供"),
                "revision": doc.get("Revision"), "version": doc["Version"],
                "state": doc.get("State", {}).get("Display", "状态未提供"),
                "last_modified": doc.get("LastModified", "未提供"),
            } for doc in docs]
            context["active_selections"] = selections
            turn = self._tool_reply(
                session, question, plan, mode,
                {"records": records, "queried_at": context["queried_at"],
                 "disclaimer": "生命周期状态是元数据，不等同正式生效判定。"},
                [
                    f"{record['number']} {record['version']} · {record['state']}"
                    for record in records
                ],
            )
            turn["version_evidence"] = {"documents": docs, "queried_at": context["queried_at"]}
            return turn

        if mode in {"change_summary", "impact_analysis"}:
            old, new = self._pair(context)
            selections = [] if mode == "change_summary" else self._selections(plan, context)
            if mode == "change_summary" and any(item["version"] and item["version"] not in {
                old["Version"], old["Revision"], new["Version"], new["Revision"],
            } for item in plan["selections"]):
                raise ChatError("只支持当前最新两个大版本的差异比较；未替换明确请求的其他版本。", 422)
            if mode == "impact_analysis" and (not selections or any(item["number"] == NUMBER for item in selections)):
                raise ChatError("没有选定可分析的直接下游；不能据此推断没有影响。请明确下游编号。", 422)
            wanted = [{"number": NUMBER, "version": old["Version"]}, {"number": NUMBER, "version": new["Version"]}, *selections]
        else:
            selections = self._selections(plan, context)
            wanted = selections
        data = self.snapshot(session["id"])
        available = {(doc["provenance"]["number"], doc["provenance"]["version"]): doc
                     for doc in [*data["parents"].values(), *data["children"]]} if data else {}
        suitable = data is not None and all((item["number"], item["version"]) in available for item in wanted)
        suitable = suitable and (mode == "document_qa" or data["source_mode"] != "wrs_documents")
        if mode == "impact_analysis":
            suitable = suitable and "document_tree" in data["scenario"]
        if not suitable or plan["freshness"] == "refresh":
            self.stage = "文件获取／解析"
            cached = self._cached_client(context)
            if mode == "document_qa":
                data = prepare_documents(cached, self.directory / "cases", wanted, NUMBER, self.progress, context.get("tree"))
            else:
                data = prepare_case(cached, self.directory / "cases", {
                    "number": NUMBER, "old_version": old["Version"], "new_version": new["Version"],
                    "children": selections,
                }, self.progress, tree=context.get("tree") if mode == "impact_analysis" else None, major_revisions=True)
            self._save_snapshot(session, context, data)
        ids = [doc["id"] for doc in [*data["parents"].values(), *data["children"]]
               if any(doc["provenance"]["number"] == item["number"] and doc["provenance"]["version"] == item["version"] for item in selections)]
        context["active_selections"] = wanted if mode == "change_summary" else selections
        session["wrs_context"] = context
        turn = self._run_analysis(session, question, data, plan, ids)
        turn["answer"]["limitations"].append("依据已获取的指定版本原文，不是实时同步。各文件获取时间见来源；如需最新资料，请明确要求刷新。")
        return turn

    def _ask(self, session_id: str, question: str) -> dict:
        started = time.monotonic()
        session = self.store.load(session_id)
        self._client = None
        self.stage = "问题理解／模型路由"
        try:
            planner = self.service_factory(empty_case())
            if not planner.client:
                raise ChatError(planner.config_error or "模型未配置，无法理解问题。", 503)
            retained = session.get("wrs_context", {})
            catalog = {"wrs_scope": NUMBER, "active_selections": retained.get("active_selections", []),
                       "parent": retained.get("new"), "tree": retained.get("tree")}
            history = []
            for saved in [turn for turn in session["turns"] if turn["status"] == "complete"][-4:]:
                answer = saved["answer"]
                points = [group.get("title", "") for group in answer.get("change_groups", [])[:6]]
                for document in answer.get("documents", [])[:7]:
                    points.append(document.get("document_id", ""))
                    points.extend(impact.get("title", "") for impact in document.get("potential_impacts", [])[:3])
                history.append({
                    "question": saved["question"], "mode": saved.get("mode"),
                    "plan": saved.get("wrs_plan"),
                    "answer": {"title": answer.get("title", ""), "summary": answer.get("summary", "")[:2400],
                               "key_points": [point for point in points if point][:12]},
                    "tool_result": saved.get("tool_evidence"),
                })
            plan = planner.client.plan(question, catalog, history)
            validate_wrs_plan(plan)
            refresh = plan["freshness"] == "refresh" or plan["mode"] == "version_check"
            context = {"number": NUMBER} if refresh else deepcopy(retained)
            if not refresh and context.get("snapshot_id") and "tree" not in context:
                snapshot = self.snapshot(session["id"])
                tree = snapshot["scenario"].get("document_tree") if snapshot else None
                if tree and tree["root_id"] == context.get("new", {}).get("ID"):
                    context["tree"] = tree
            turn = self._answer(session, question, plan, context)
            turn["wrs_plan"] = plan
            if context.get("new"):
                session["wrs_context"] = context
            turn["duration_ms"] = round((time.monotonic() - started) * 1000)
            session["turns"].append(turn)
            self.progress("回答已保存，可以继续追问或换一个问题。")
        except (ChatError, OSError) as error:
            if isinstance(error, ChatError):
                message = str(error)
            else:
                message = "本地来源或对话文件读写失败。请检查磁盘空间和权限；没有生成替代结论。"
            with self.lock:
                self.state["message"] = message
                if isinstance(error, ChatError) and error.status in {401, 403}:
                    self.state["connected"] = False
            session["turns"].append({
                "id": uuid.uuid4().hex, "question": question, "created_at": now(),
                "status": "error", "error_stage": self.stage,
                "error": f"{self.stage}未完成：{message}\n本轮未生成新结论。已保存的来源仍保留；可重试，或明确要求基于之前答案继续。",
            })
        finally:
            try:
                session["title"] = session["turns"][0]["question"][:80] if session["turns"] else session["title"]
                session["updated_at"] = now()
                self.store.save(session)
            finally:
                with self.lock:
                    self.state["busy"] = False
        return session

    def close(self) -> None:
        def close_browser() -> None:
            if self.browser is not None:
                self.browser.close()
        self.executor.submit(close_browser).result()
        self.executor.shutdown(wait=True)
