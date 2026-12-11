from __future__ import annotations

import base64
import hashlib
import json
import re
import shutil
import struct
import tempfile
import uuid
import zipfile
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from contextvars import copy_context
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlsplit
from xml.etree import ElementTree as ET

from analysis import build, verified_parent_sample
from content import ContentAcquisition
from content_config import POLICY
from diagnostics import observed
from documents import detect_format
from llm import ChatError
from storage import DocumentStore

MAX_FILE_BYTES = max(POLICY.format_bytes.values())
COMPONENT = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,79}")
DOCUMENT_ID = re.compile(r"OR:wt\.doc\.WTDocument:\d+")
VERSION_ID = re.compile(r"VR:wt\.doc\.WTDocument:\d+")
STRUCTURE_NS = "{http://www.ptc.com/connected-plm}"
CORE_NS = "{http://www.ptc.com/core-data}"
RELATION_ENDPOINTS = {"downstream": "ancestors", "upstream": "descendants"}
DOCUMENT_FIELDS = "ID,VersionID,Number,Name,Revision,Version,State,MasterID,LastModified"

FETCH = r"""async ({url, binary, limit}) => {
  const xml = new URL(url).pathname.startsWith("/Windchill/servlet/rest/structure/objects/");
  let response;
  try {
    response = await fetch(url, {
      headers: binary ? {} : {Accept: xml ? "application/xml" : "application/json"},
      credentials: "same-origin", mode: "same-origin",
      redirect: binary ? "follow" : "error",
      signal: AbortSignal.timeout(45000)
    });
  } catch {
    return {error: "Network request failed or authentication redirected. Check the sign-in browser and retry."};
  }
  const type = response.headers.get("content-type") || "";
  if (!response.ok || (binary && /html|json/i.test(type))) {
    let message = `HTTP ${response.status}: Windchill did not return the requested ${binary ? "file" : "data"}.`;
    if (/html/i.test(type)) {
      const doc = new DOMParser().parseFromString(await response.text(), "text/html");
      doc.querySelectorAll("script,style,input,meta").forEach(n => n.remove());
      const text = (doc.body?.textContent || "").replace(/\s+/g, " ");
      const match = text.match(/Message:\s*(.*?)\s*(?:Current Time:|$)/);
      if (match && !/https?:|sign=|token=|AUTH_CODE|Cookie/i.test(match[1])) message += " " + match[1].slice(0,200);
    }
    return {error: message, status: response.status};
  }
  if (!binary) {
    if (xml) {
      if (!/xml/i.test(type)) return {error: "Expected structure XML, not a sign-in page.", status: response.status};
      const text = await response.text();
      if (text.length > 4 * 1024 * 1024) return {error: "Structure XML exceeds the 4 MiB response limit."};
      return {status: response.status, content_type: type, text};
    }
    if (!/json/i.test(type)) return {error: "Expected API JSON, not a sign-in page.", status: response.status};
    return {status: response.status, data: await response.json()};
  }
  const reader = response.body.getReader(), chunks = [];
  let length = 0;
  for (;;) {
    const {value, done} = await reader.read();
    if (done) break;
    length += value.length;
    if (length > limit) {
      await reader.cancel();
      return {error: `File exceeds the configured ${limit} byte limit.`};
    }
    chunks.push(value);
  }
  const bytes = new Uint8Array(length);
  let offset = 0;
  for (const chunk of chunks) { bytes.set(chunk, offset); offset += chunk.length; }
  let text = "";
  for (let i = 0; i < bytes.length; i += 32768) text += String.fromCharCode(...bytes.subarray(i, i + 32768));
  return {status: response.status, content_type: type, encoded: btoa(text)};
}"""


def timestamp() -> str:
    return datetime.now(timezone.utc).isoformat()


def checked_component(value: Any, label: str) -> str:
    if not isinstance(value, str) or not COMPONENT.fullmatch(value):
        raise ChatError(f"{label} must contain 1-80 letters, digits, dots, underscores or hyphens.", 400)
    return value


def validate_request(payload: dict) -> dict:
    number = checked_component(payload.get("number"), "Document number")
    old = checked_component(payload.get("old_version"), "Before version")
    new = checked_component(payload.get("new_version"), "After version")
    if old == new:
        raise ChatError("Select two different exact parent versions.", 400)
    children = payload.get("children", [])
    if not isinstance(children, list) or len(children) > POLICY.max_children:
        raise ChatError(f"Supply at most {POLICY.max_children} downstream documents.", 400)
    selected = {(number, old), (number, new)}
    cleaned = []
    for child in children:
        if not isinstance(child, dict):
            raise ChatError("Each downstream selection needs a number and exact version.", 400)
        item = {
            "number": checked_component(child.get("number"), "Downstream number"),
            "version": checked_component(child.get("version"), "Downstream version"),
        }
        key = (item["number"], item["version"])
        if key in selected:
            raise ChatError("Duplicate or parent documents cannot be added to the downstream scope.", 400)
        selected.add(key)
        cleaned.append(item)
    semantic = payload.get("semantic", False)
    if not isinstance(semantic, bool):
        raise ChatError("Semantic retrieval must be enabled explicitly.", 400)
    return {"number": number, "old_version": old, "new_version": new, "children": cleaned, "semantic": semantic}


def latest_major_versions(rows: list[dict], number: str) -> list[dict]:
    candidates = [row for row in rows if row.get("Number") == number]
    masters = {row["MasterID"] for row in candidates if row.get("MasterID")}
    if len(masters) > 1:
        raise ChatError("Multiple document identities share this number. Select a single Windchill document.", 422)
    revisions: dict[str, list[tuple[int, dict]]] = {}
    for row in candidates:
        revision = row.get("Revision")
        if isinstance(revision, str) and revision.isdigit():
            continue
        if not isinstance(revision, str) or not re.fullmatch(r"[A-Z]+", revision):
            raise ChatError("The document uses an unsupported major revision scheme.", 422)
        version = row.get("Version")
        match = re.fullmatch(re.escape(revision) + r"\.([1-9]\d*)", version) if isinstance(version, str) else None
        if not match:
            raise ChatError("WRS returned an inconsistent revision/iteration identity.", 502)
        revisions.setdefault(revision, []).append((int(match[1]), row))
    if not revisions:
        raise ChatError("No visible letter revision is available for this document.", 422)
    selected = []
    for revision in sorted(revisions, key=lambda value: (len(value), value)):
        iteration = max(value for value, _ in revisions[revision])
        exact = {row.get("ID"): row for value, row in revisions[revision] if value == iteration}
        if len(exact) != 1 or None in exact:
            raise ChatError("The latest iteration is ambiguous. No version was substituted.", 422)
        selected.append(next(iter(exact.values())))
    return selected


def latest_major_pair(rows: list[dict], number: str) -> tuple[dict, dict]:
    selected = latest_major_versions(rows, number)
    if len(selected) < 2:
        raise ChatError("Fewer than two visible letter revisions exist; no major-revision comparison baseline is available.", 422)
    return selected[-2], selected[-1]


def structure_nodes(text: str, root_id: str) -> list[dict]:
    if not isinstance(text, str) or len(text) > 4 * 1024 * 1024:
        raise ChatError("The structure API returned missing or oversized XML.", 502)
    if re.search(r"<!DOCTYPE|<!ENTITY", text, re.IGNORECASE):
        raise ChatError("Structure XML document types and entities are not supported.", 502)
    try:
        root = ET.fromstring(text)
    except ET.ParseError as error:
        raise ChatError("The structure API returned invalid XML.", 502) from error
    if root.tag != STRUCTURE_NS + "descendantList":
        raise ChatError("The structure API returned an unsupported response shape.", 502)
    items = root.find(STRUCTURE_NS + "items")
    if items is None or any(node.tag != STRUCTURE_NS + "descendant" for node in items):
        raise ChatError("The structure API did not return a valid relation collection.", 502)
    if len(items) > 200:
        raise ChatError("Structure lookup exceeds the 200-edge limit; no partial result was returned.", 422)
    nodes = []
    for node in items:
        identity = node.findtext(STRUCTURE_NS + "id")
        parent = node.findtext(STRUCTURE_NS + "parentId")
        has_children = node.findtext(STRUCTURE_NS + "hasChildren")
        unresolved = node.findtext(STRUCTURE_NS + "hasUnresolvedObjectsByAccessRights")
        if unresolved != "false":
            raise ChatError("Structure access-rights coverage is incomplete or unverified.", 422)
        if (
            not DOCUMENT_ID.fullmatch(identity or "") or parent != root_id
            or identity == root_id or has_children not in {"true", "false"}
            or node.findtext(STRUCTURE_NS + "object/" + STRUCTURE_NS + "id") != identity
        ):
            raise ChatError("A structure node has an inconsistent object, root or scope.", 502)
        attributes = node.find(STRUCTURE_NS + "object/" + STRUCTURE_NS + "attributes")
        numbers = [entry.findtext(CORE_NS + "value") for entry in (attributes if attributes is not None else [])
                   if entry.tag == CORE_NS + "entry" and entry.get("key") == "Number"]
        if len(numbers) != 1:
            raise ChatError("A structure node is missing an unambiguous document number.", 502)
        number = checked_component(numbers[0], "Structure document number")
        links = [link.findtext(STRUCTURE_NS + "id") for link in
                 node.findall(STRUCTURE_NS + "links/" + STRUCTURE_NS + "links")]
        paths = [{
            "parent_tree_id": path.findtext(STRUCTURE_NS + "parentTreeId"),
            "tree_id": path.findtext(STRUCTURE_NS + "treeId"),
            "link_id": path.findtext(STRUCTURE_NS + "link"),
        } for path in node.findall(STRUCTURE_NS + "paths/" + STRUCTURE_NS + "paths")]
        if (
            not links or any(not re.fullmatch(r"OR:wt\.doc\.WTDocumentUsageLink:\d+", link or "") for link in links)
            or not paths or any(path["parent_tree_id"] != "/" or
                                not isinstance(path["tree_id"], str) or
                                not path["tree_id"].startswith("/") or
                                path["link_id"] not in links for path in paths)
        ):
            raise ChatError("Structure paths do not establish a verified direct relation.", 502)
        nodes.append({
            "object_id": identity, "number": number, "parent_id": parent,
            "has_children": has_children == "true", "link_ids": links, "paths": paths,
        })
    return nodes


class WrsClient:
    def __init__(
        self, base: str, request: Callable[[str, bool], dict], *,
        api_root: str | None = None, structure_root: str | None = None,
        document_store: DocumentStore | None = None,
    ):
        parsed = urlsplit(base)
        if (
            parsed.scheme != "https" or not parsed.hostname
            or not parsed.hostname.endswith(".seagate.com") or parsed.port not in {None, 443}
            or parsed.username or parsed.password or parsed.query or parsed.fragment
            or parsed.path.rstrip("/") != "/Windchill"
        ):
            raise ChatError("Use an approved HTTPS *.seagate.com/Windchill server URL.", 400)
        self.base = base.rstrip("/")
        self.api = api_root or self.base + "/servlet/odata/v5/DocMgmt"
        self.structure = structure_root or self.base + "/servlet/rest/structure/objects"
        for root, pattern in (
            (self.api, r"/Windchill/(?:oauth/)?servlet/odata/v[1-9]\d*/DocMgmt"),
            (self.structure, r"/Windchill/(?:oauth/)?servlet/rest/structure/objects"),
        ):
            target = urlsplit(root)
            if (
                target.scheme != "https" or target.netloc != parsed.netloc
                or target.query or target.fragment or not re.fullmatch(pattern, target.path)
            ):
                raise ChatError("Use an explicit DocMgmt or Structure API root on the configured HTTPS Windchill origin.", 400)
        self.request = request
        self.document_store = document_store

    def json(self, url: str) -> dict:
        if urlsplit(url).netloc != urlsplit(self.base).netloc or not url.startswith(self.api + "/"):
            raise ChatError("An API pagination URL left the configured DocMgmt service.", 502)
        result = self.request(url, False)
        if result.get("error"):
            raise ChatError(result["error"], result.get("status") if result.get("status") in {401, 403, 404} else 502)
        data = result.get("data")
        if not isinstance(data, dict):
            raise ChatError("Windchill returned an invalid JSON object.", 502)
        return data

    def collection(self, url: str) -> list[dict]:
        from urllib.parse import urljoin

        values: list[dict] = []
        seen: set[str] = set()
        expected = None
        for _ in range(10):
            if url in seen:
                raise ChatError("Windchill pagination repeated a page; no complete result is available.", 502)
            seen.add(url)
            body = self.json(url)
            if "@odata.count" in body and expected is None:
                expected = body["@odata.count"]
                if isinstance(expected, bool) or not isinstance(expected, int) or expected < 0:
                    raise ChatError("Windchill returned an invalid collection count.", 502)
            rows = body.get("value")
            if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
                raise ChatError("Windchill returned an invalid document collection.", 502)
            values.extend(rows)
            if len(values) > 200:
                raise ChatError("Document lookup exceeds the 200-record demo limit; results are incomplete.", 422)
            link = body.get("@odata.nextLink")
            if not link:
                if expected is not None and len(values) != expected:
                    raise ChatError("Windchill returned an incomplete collection; no version was selected.", 422)
                return values
            if not isinstance(link, str):
                raise ChatError("Windchill returned an invalid pagination link.", 502)
            url = urljoin(url, link)
        raise ChatError("Document lookup exceeds the ten-page demo limit; results are incomplete.", 422)

    def documents(self, number: str) -> list[dict]:
        checked_component(number, "Document number")
        query = quote(f"Number eq '{number}'", safe="")
        return self.collection(f"{self.api}/Documents?$filter={query}&$select={DOCUMENT_FIELDS}&$count=true")

    def documents_by_ids(self, identities: list[str]) -> list[dict]:
        unique = list(dict.fromkeys(identities))
        if len(unique) > 200 or any(not DOCUMENT_ID.fullmatch(identity) for identity in unique):
            raise ChatError("Supply at most 200 exact document object IDs.", 400)
        result = []
        for offset in range(0, len(unique), 25):
            batch = unique[offset:offset + 25]
            query = quote(" or ".join(f"ID eq '{identity}'" for identity in batch), safe="")
            rows = self.collection(f"{self.api}/Documents?$filter={query}&$select={DOCUMENT_FIELDS}&$count=true")
            returned = [row.get("ID") for row in rows]
            if len(returned) != len(batch) or any(not isinstance(identity, str) for identity in returned) or set(returned) != set(batch):
                raise ChatError("Structure object metadata is incomplete or ambiguous; no version was substituted.", 422)
            result.extend(rows)
        return result

    def tree(self, document: dict, direction: str = "downstream") -> dict:
        if direction not in RELATION_ENDPOINTS:
            raise ChatError("Choose downstream or upstream structure relations.", 400)
        self.document_url(document)
        version_id = document.get("VersionID")
        if not isinstance(version_id, str) or not VERSION_ID.fullmatch(version_id):
            raise ChatError("A verified VersionID is required for structure lookup. Refresh this document's metadata.", 422)
        api_direction = RELATION_ENDPOINTS[direction]
        url = f"{self.structure}/{version_id}/{api_direction}?$select=Number,Name,Version"
        response = self.request(url, False)
        if response.get("error"):
            raise ChatError(response["error"], response.get("status") if response.get("status") in {401, 403, 404} else 502)
        nodes = structure_nodes(response.get("text"), document["ID"])
        records = {row["ID"]: row for row in self.documents_by_ids([node["object_id"] for node in nodes])}
        children = []
        seen = set()
        for node in nodes:
            record = records[node["object_id"]]
            if (
                record.get("Number") != node["number"]
                or not isinstance(record.get("Version"), str)
                or not isinstance(record.get("Revision"), str)
                or not re.fullmatch(re.escape(record["Revision"]) + r"\.[1-9]\d*", record["Version"])
                or not isinstance(record.get("VersionID"), str)
                or not VERSION_ID.fullmatch(record["VersionID"])
            ):
                raise ChatError("Structure and WRS identities or versions disagree.", 502)
            if record["ID"] not in seen:
                children.append({
                    "number": record["Number"], "version": record["Version"],
                    "object_id": record["ID"], "version_id": record["VersionID"],
                    "name": record.get("Name", ""), "state": record.get("State", {}),
                    "has_children": node["has_children"],
                })
                seen.add(record["ID"])
        return {
            "source": "windchill_structure_api", "origin": self.base, "view": "API default",
            "scope": "direct_relations", "direction": direction, "api_direction": api_direction,
            "root_id": document["ID"], "root_version_id": version_id,
            "root_number": document["Number"], "root_version": document["Version"],
            "fetched_at": timestamp(), "children": children, "edges": nodes,
            "documents": list(records.values()),
            "coverage": "Returned accessible direct relations under the API's version configuration; not a full recursive tree or a permission-independent completeness guarantee.",
        }

    def resolve(self, number: str, version: str) -> dict:
        checked_component(version, "Document version")
        rows = self.documents(number)
        exact = [row for row in rows if row.get("Number") == number and row.get("Version") == version]
        if not exact:
            seeds = [row for row in rows if isinstance(row.get("Revision"), str)
                     and version.startswith(row["Revision"] + ".")]
            if len(seeds) > 5:
                raise ChatError("Historical lookup has too many candidate revisions; select a narrower scope.", 422)
            history = []
            for seed in seeds:
                history.extend(self.collection(self.document_url(seed) + "/Versions"))
            exact = [row for row in history if row.get("Number") == number and row.get("Version") == version]
        unique = {row.get("ID"): row for row in exact}
        if len(unique) != 1 or None in unique:
            raise ChatError(f"{number} {version}: exact version was not uniquely available. No other version was substituted.", 422)
        return next(iter(unique.values()))

    def document_url(self, document: dict) -> str:
        identity = document.get("ID")
        if not isinstance(identity, str) or not re.fullmatch(r"OR:wt\.doc\.WTDocument:\d+", identity):
            raise ChatError("Windchill returned an unsupported document identity.", 502)
        return f"{self.api}/Documents('{identity}')"

    @observed("download")
    def download(self, document: dict, directory: Path) -> tuple[str, dict]:
        metadata = self.json(self.document_url(document) + "/PrimaryContent")
        filename = metadata.get("FileName")
        if not isinstance(filename, str) or not filename:
            raise ChatError("Primary content has no filename.", 422)
        content = metadata.get("Content")
        url = content.get("URL") if isinstance(content, dict) else None
        parsed = urlsplit(url) if isinstance(url, str) else None
        if (
            parsed is None or parsed.scheme != "https"
            or parsed.netloc != urlsplit(self.base).netloc or parsed.username or parsed.password
            or not parsed.path.startswith("/Windchill/")
        ):
            raise ChatError("No primary download URL exists on the configured HTTPS Windchill origin.", 502)
        expected = metadata.get("FileSize")
        if isinstance(expected, bool) or not isinstance(expected, (int, float)) or not 0 < expected <= MAX_FILE_BYTES:
            raise ChatError(f"Primary file size is unavailable or exceeds the {MAX_FILE_BYTES // (1024 * 1024)} MiB configured limit.", 422)
        result = self.request(url, True)
        if result.get("error"):
            raise ChatError(f"{document['Number']} {document['Version']}: {result['error']}", 502)
        return self.store_file(document, metadata, result, directory)

    def store_file(self, document: dict, metadata: dict, result: dict, directory: Path) -> tuple[str, dict]:
        self.document_url(document)
        filename = metadata.get("FileName")
        if not isinstance(filename, str) or not filename:
            raise ChatError("Primary content has no filename.", 422)
        expected = metadata.get("FileSize")
        if isinstance(expected, bool) or not isinstance(expected, (int, float)) or not 0 < expected <= MAX_FILE_BYTES:
            raise ChatError(f"Primary file size is unavailable or exceeds the {MAX_FILE_BYTES // (1024 * 1024)} MiB configured limit.", 422)
        encoded = result.get("encoded")
        if not isinstance(encoded, str) or len(encoded) > (MAX_FILE_BYTES * 4 // 3 + 8):
            raise ChatError("The file response was missing or oversized.", 502)
        try:
            body = base64.b64decode(encoded, validate=True)
        except ValueError:
            raise ChatError("The file response was not valid binary content.", 502) from None
        if len(body) != expected:
            raise ChatError("Downloaded bytes did not match the declared primary file size.", 502)
        try:
            suffix = detect_format(body, filename, strict_package=True)
        except ValueError as error:
            prefix = "The download was not a Word DOCX or other registered document. " if Path(filename).suffix.lower() == ".docx" else ""
            raise ChatError(prefix + str(error), 422) from error
        name = f"{checked_component(document['Number'], 'Returned number')}_{checked_component(document['Version'], 'Returned version')}{suffix}"
        with (directory / name).open("xb") as output:
            output.write(body)
        provenance = {
            "origin": self.base, "domain": "DocMgmt", "api_version": self.api.rsplit("/", 2)[-2][1:],
            "object_id": document["ID"], "master_id": document.get("MasterID", ""),
            "number": document["Number"], "name": document.get("Name", ""),
            "revision": document.get("Revision", ""), "version": document["Version"],
            "state": document.get("State", {}), "content_id": metadata.get("ID", ""),
            "original_filename": filename, "fetched_at": timestamp(),
            "bytes": len(body), "sha256": hashlib.sha256(body).hexdigest(), "format": suffix,
        }
        return name, provenance


def prepare_documents(
    client: WrsClient, directory: Path, selections: list[dict], parent_number: str,
    progress: Callable[[str], None], tree: dict | None = None, *, allow_partial: bool = False,
) -> dict:
    if selections or not allow_partial:
        ContentAcquisition.check_count(len(selections))
    root = (Path(tempfile.gettempdir()) if client.document_store is not None else directory) / uuid.uuid4().hex
    root.mkdir(parents=True)
    try:
        docs = []
        failures = []
        acquisition = ContentAcquisition(client)
        for selection in selections:
            try:
                document = client.resolve(selection["number"], selection["version"])
                if any(doc["provenance"]["object_id"] == document["ID"] for doc in docs):
                    raise ChatError("A source object was selected twice.", 422)
                progress(f"Retrieving and parsing {document['Number']} {document['Version']}…")
                doc = acquisition.acquire(document, root, "parent_new" if document["Number"] == parent_number else "child")
                docs.append(doc)
            except (ChatError, OSError, ValueError, KeyError, ET.ParseError, struct.error, zipfile.BadZipFile) as error:
                if not allow_partial or isinstance(error, ChatError) and error.status in {401, 403, 409}:
                    raise
                failures.append({**selection, "stage": "acquisition_parsing", "error_type": type(error).__name__,
                                 "reason": "Document acquisition/extraction failed; no summary was generated."})
        scenario = {
            "title": "WRS document questions", "analysis_profile": "document_qa",
            "version_source": "Exact retained WRS object versions; acquisition times are recorded per source.",
            "relationship_source": "Structure API direct relations with exact WRS identities." if tree else "No downstream relationship was queried.",
        }
        if tree:
            scenario["document_tree"] = tree
        identity = json.dumps([scenario, [doc["provenance"] for doc in docs]], sort_keys=True)
        data = {
            "schema_version": 1, "case_id": hashlib.sha256(identity.encode()).hexdigest()[:20],
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "scenario": scenario, "source_mode": "wrs_documents",
            "parents": {doc["id"]: doc for doc in docs if doc["role"] != "child"},
            "children": [doc for doc in docs if doc["role"] == "child"],
            "changes": [], "pairs": [], "insights": [], "missing_references": [],
        }
        if allow_partial and failures:
            data["summary_failures"] = failures
            data["case_id"] = hashlib.sha256(json.dumps([data["case_id"], failures], sort_keys=True).encode()).hexdigest()[:20]
        data["case_id"] = snapshot_identity(data)
        if client.document_store is None:
            (root / "snapshot.json").write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        return data
    except (ChatError, OSError):
        shutil.rmtree(root)
        raise
    except (ValueError, KeyError, ET.ParseError, struct.error, zipfile.BadZipFile):
        shutil.rmtree(root)
        raise ChatError("Downloaded content could not be extracted; retained sources were not replaced.", 422) from None
    finally:
        if client.document_store is not None and root.exists():
            shutil.rmtree(root)


def snapshot_identity(data: dict) -> str:
    payload = {key: value for key, value in data.items() if key not in {"case_id", "generated_at"}}
    encoded = json.dumps(payload, sort_keys=True, ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(b"wrs-snapshot-representation-v2|" + encoded).hexdigest()[:20]


def prepare_case(
    client: WrsClient, directory: Path, payload: dict, progress: Callable[[str], None],
    *, tree: dict | None = None, major_revisions: bool = False,
    allow_batched_changes: bool = False, allow_partial_children: bool = False,
) -> dict:
    request = validate_request(payload)
    root = (Path(tempfile.gettempdir()) if client.document_store is not None else directory) / uuid.uuid4().hex
    root.mkdir(parents=True)
    try:
        for name in ("parent_document", "child_document"):
            (root / name).mkdir()
        sources = {}
        names = []
        selections = [
            {"number": request["number"], "version": request["old_version"]},
            {"number": request["number"], "version": request["new_version"]},
            *request["children"],
        ]
        ContentAcquisition.check_count(len(selections))
        identities: set[str] = set()
        acquisition = ContentAcquisition(client)
        extracted = {}
        missing_children = []
        total_selections = len(selections)
        for index in range(2):
            selection = selections[index]
            progress(f"Fetching {index + 1}/{total_selections}: {selection['number']} {selection['version']}")
            document = client.resolve(selection["number"], selection["version"])
            if document["ID"] in identities:
                raise ChatError("One Windchill object was selected more than once.", 409 if allow_partial_children else 422)
            identities.add(document["ID"])
            doc = acquisition.acquire(document, root / "parent_document", "parent_old" if index == 0 else "parent_new")
            name, provenance = doc["filename"], doc["provenance"]
            extracted[name] = doc
            names.append(name)
            sources[name] = provenance

        child_selections = selections[2:]
        resolved_children: list[tuple[int, dict, dict | None, BaseException | None]] = []
        for offset, selection in enumerate(child_selections, start=2):
            try:
                document = client.resolve(selection["number"], selection["version"])
            except (ChatError, OSError, ValueError, KeyError, ET.ParseError, struct.error, zipfile.BadZipFile) as error:
                if not allow_partial_children or isinstance(error, ChatError) and error.status in {401, 403, 409}:
                    raise
                resolved_children.append((offset, selection, None, error))
                continue
            if document["ID"] in identities:
                raise ChatError("One Windchill object was selected more than once.", 409 if allow_partial_children else 422)
            identities.add(document["ID"])
            resolved_children.append((offset, selection, document, None))

        def _acquire_child(offset: int, selection: dict, document: dict) -> dict:
            progress(f"Fetching {offset + 1}/{total_selections}: {selection['number']} {selection['version']}")
            return acquisition.acquire(document, root / "child_document", "child")

        to_fetch = [(offset, selection, document) for offset, selection, document, err in resolved_children if document is not None]
        fetched_by_offset: dict[int, tuple[dict | None, BaseException | None]] = {}
        if len(to_fetch) <= 1:
            for offset, selection, document in to_fetch:
                try:
                    fetched_by_offset[offset] = (_acquire_child(offset, selection, document), None)
                except (ChatError, OSError, ValueError, KeyError, ET.ParseError, struct.error, zipfile.BadZipFile) as error:
                    fetched_by_offset[offset] = (None, error)
        else:
            workers = min(4, len(to_fetch))
            with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="wrs-child-fetch") as pool:
                futures = {
                    offset: pool.submit(copy_context().run, _acquire_child, offset, selection, document)
                    for offset, selection, document in to_fetch
                }
                for offset, fut in futures.items():
                    try:
                        fetched_by_offset[offset] = (fut.result(), None)
                    except (ChatError, OSError, ValueError, KeyError, ET.ParseError, struct.error, zipfile.BadZipFile) as error:
                        fetched_by_offset[offset] = (None, error)

        for offset, selection, document, resolve_error in resolved_children:
            doc, fetch_error = (None, resolve_error) if resolve_error is not None else fetched_by_offset[offset]
            if fetch_error is not None:
                if not allow_partial_children or isinstance(fetch_error, ChatError) and fetch_error.status in {401, 403, 409}:
                    raise fetch_error
                missing_children.append({
                    **selection,
                    "stage": "acquisition_parsing",
                    "error_type": type(fetch_error).__name__,
                    "reason": "Primary file unavailable in Windchill; review this document manually.",
                })
                continue
            assert doc is not None
            name, provenance = doc["filename"], doc["provenance"]
            extracted[name] = doc
            names.append(name)
            sources[name] = provenance
        scenario = {
            "title": f"{request['number']} {request['old_version']} to {request['new_version']}",
            "parent_old": names[0], "parent_new": names[1], "children": names[2:],
            "analysis_profile": "generic", "wrs_sources": sources,
            "relationship_source": "User-declared downstream scope. Link types, direction and completeness have not been verified through WRS.",
            "version_source": "Exact object versions fetched through WRS. Before/after ordering is explicitly user-selected, not proof of effective lifecycle order.",
            "required_references": [],
        }
        if verified_parent_sample(sources[names[0]], sources[names[1]]):
            scenario["analysis_profile"] = "verified_st1126_ac_ad"
            scenario["analysis_profile_source"] = (
                "Both parent SHA-256 hashes match the previously validated ST1126-2 AC/AD sample. "
                "Only its change classification is reused; downstream impacts are not prefilled."
            )
            scenario["required_references"] = ["D2000034047", "D2000034046"]
        if major_revisions or tree is not None:
            scenario["version_source"] = (
                "Latest two distinct letter revisions; latest visible numeric iteration within each. "
                "States are informational, not a released-only filter. Exact files are retained in the shared library."
            )
        if tree is not None:
            scenario["relationship_source"] = (
                "Windchill Structure API: returned direct downstream (where-used / ancestors) scope, "
                "resolved to exact WRS objects under the API's version configuration. "
                "Not a recursive impact assessment or a generic reference-link list."
            )
            scenario["document_tree"] = tree
        (root / "scenario.json").write_text(json.dumps(scenario, ensure_ascii=False, indent=2), encoding="utf-8")
        progress("Extracting text and computing deterministic changes")
        data = build(root, root, extracted=extracted)
        if missing_children:
            data["missing_children"] = missing_children
            data["case_id"] = hashlib.sha256(json.dumps([data["case_id"], missing_children], sort_keys=True).encode()).hexdigest()[:20]
        if len(data["changes"]) > POLICY.max_changes and not allow_batched_changes:
            raise ChatError(f"This pair exceeds the {POLICY.max_changes}-change demo limit. The current workspace was not replaced.", 422)
        data["source_mode"] = "wrs_snapshot"
        data["case_id"] = snapshot_identity(data)
        if client.document_store is None:
            (root / "snapshot.json").write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        return data
    except (ChatError, OSError):
        shutil.rmtree(root)
        raise
    except (ValueError, KeyError, ET.ParseError, struct.error, zipfile.BadZipFile):
        shutil.rmtree(root)
        raise ChatError("Downloaded content could not be extracted. The current workspace was not replaced.", 422) from None
    finally:
        if client.document_store is not None and root.exists():
            shutil.rmtree(root)
