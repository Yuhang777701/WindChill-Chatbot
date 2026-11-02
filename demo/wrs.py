from __future__ import annotations

import base64
import hashlib
import io
import json
import re
import shutil
import struct
import uuid
import zipfile
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlsplit
from xml.etree import ElementTree as ET

from analysis import build, verified_parent_sample
from llm import ChatError

MAX_FILE_BYTES = 20 * 1024 * 1024
COMPONENT = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,79}")

FETCH = r"""async ({url, binary, limit}) => {
  let response;
  try {
    response = await fetch(url, {
      headers: binary ? {} : {Accept: "application/json"},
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
      return {error: "File exceeds the 20 MiB demo limit."};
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
    if not isinstance(children, list) or len(children) > 10:
        raise ChatError("Supply at most ten downstream documents.", 400)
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


class WrsClient:
    def __init__(self, base: str, request: Callable[[str, bool], dict]):
        parsed = urlsplit(base)
        if (
            parsed.scheme != "https" or not parsed.hostname
            or not parsed.hostname.endswith(".seagate.com") or parsed.port not in {None, 443}
            or parsed.username or parsed.password or parsed.query or parsed.fragment
            or parsed.path.rstrip("/") != "/Windchill"
        ):
            raise ChatError("Use an approved HTTPS *.seagate.com/Windchill server URL.", 400)
        self.base = base.rstrip("/")
        self.api = self.base + "/servlet/odata/v7/DocMgmt"
        self.request = request

    def json(self, url: str) -> dict:
        if urlsplit(url).netloc != urlsplit(self.base).netloc or not url.startswith(self.api + "/"):
            raise ChatError("An API pagination URL left the configured DocMgmt service.", 502)
        result = self.request(url, False)
        if result.get("error"):
            raise ChatError(result["error"], 502)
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
        fields = "ID,Number,Name,Revision,Version,State,MasterID,LastModified"
        return self.collection(f"{self.api}/Documents?$filter={query}&$select={fields}&$count=true")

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

    def download(self, document: dict, directory: Path) -> tuple[str, dict]:
        metadata = self.json(self.document_url(document) + "/PrimaryContent")
        filename = metadata.get("FileName")
        suffix = Path(filename).suffix.lower() if isinstance(filename, str) else ""
        if suffix not in {".doc", ".docx"}:
            raise ChatError("This demo supports Word DOCX/DOC primary files only.", 422)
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
            raise ChatError("Primary file size is unavailable or exceeds the 20 MiB demo limit.", 422)
        result = self.request(url, True)
        if result.get("error"):
            raise ChatError(f"{document['Number']} {document['Version']}: {result['error']}", 502)
        return self.store_file(document, metadata, result, directory)

    def store_file(self, document: dict, metadata: dict, result: dict, directory: Path) -> tuple[str, dict]:
        self.document_url(document)
        filename = metadata.get("FileName")
        suffix = Path(filename).suffix.lower() if isinstance(filename, str) else ""
        if suffix not in {".doc", ".docx"}:
            raise ChatError("This demo supports Word DOCX/DOC primary files only.", 422)
        expected = metadata.get("FileSize")
        if isinstance(expected, bool) or not isinstance(expected, (int, float)) or not 0 < expected <= MAX_FILE_BYTES:
            raise ChatError("Primary file size is unavailable or exceeds the 20 MiB demo limit.", 422)
        encoded = result.get("encoded")
        if not isinstance(encoded, str) or len(encoded) > (MAX_FILE_BYTES * 4 // 3 + 8):
            raise ChatError("The file response was missing or oversized.", 502)
        try:
            body = base64.b64decode(encoded, validate=True)
        except ValueError:
            raise ChatError("The file response was not valid binary content.", 502) from None
        if len(body) != expected:
            raise ChatError("Downloaded bytes did not match the declared primary file size.", 502)
        if suffix == ".docx":
            try:
                with zipfile.ZipFile(io.BytesIO(body)) as archive:
                    entries = archive.infolist()
                    if len(entries) > 5000 or sum(item.file_size for item in entries) > 64 * 1024 * 1024:
                        raise ChatError("Unpacked Word content exceeds the 64 MiB demo limit.", 422)
                    if any(item.flag_bits & 1 for item in entries):
                        raise ChatError("Encrypted Word packages are not supported.", 422)
                    if not {"[Content_Types].xml", "word/document.xml"}.issubset(archive.namelist()) or archive.testzip():
                        raise ChatError("The downloaded file is not a valid Word DOCX package.", 502)
            except (zipfile.BadZipFile, NotImplementedError):
                raise ChatError("The download was not a Word DOCX file; no error page was saved as a document.", 502) from None
        elif not body.startswith(bytes.fromhex("d0cf11e0a1b11ae1")):
            raise ChatError("The download was not a supported binary Word file.", 502)
        name = f"{checked_component(document['Number'], 'Returned number')}_{checked_component(document['Version'], 'Returned version')}{suffix}"
        with (directory / name).open("xb") as output:
            output.write(body)
        provenance = {
            "origin": self.base, "domain": "DocMgmt", "api_version": "7",
            "object_id": document["ID"], "master_id": document.get("MasterID", ""),
            "number": document["Number"], "name": document.get("Name", ""),
            "revision": document.get("Revision", ""), "version": document["Version"],
            "state": document.get("State", {}), "content_id": metadata.get("ID", ""),
            "original_filename": filename, "fetched_at": timestamp(),
            "bytes": len(body), "sha256": hashlib.sha256(body).hexdigest(),
        }
        return name, provenance


def prepare_documents(
    client: WrsClient, directory: Path, selections: list[dict], parent_number: str,
    progress: Callable[[str], None], tree: dict | None = None,
) -> dict:
    from documents import extract

    if not 1 <= len(selections) <= 12:
        raise ChatError("Select between one and twelve exact document versions.", 422)
    root = directory / uuid.uuid4().hex
    root.mkdir(parents=True)
    try:
        docs = []
        for selection in selections:
            document = client.resolve(selection["number"], selection["version"])
            if any(doc["provenance"]["object_id"] == document["ID"] for doc in docs):
                raise ChatError("A source object was selected twice.", 422)
            progress(f"正在获取和解析 {document['Number']} {document['Version']}…")
            name, provenance = client.download(document, root)
            doc = extract(root / name, "parent_new" if document["Number"] == parent_number else "child")
            doc["provenance"] = provenance
            docs.append(doc)
        scenario = {
            "title": "WRS document questions", "analysis_profile": "document_qa",
            "version_source": "Exact retained WRS object versions; acquisition times are recorded per source.",
            "relationship_source": "Document Tree / Latest direct children only." if tree else "No downstream relationship was queried.",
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
        (root / "snapshot.json").write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        return data
    except (ChatError, OSError):
        shutil.rmtree(root)
        raise
    except (ValueError, KeyError, ET.ParseError, struct.error, zipfile.BadZipFile):
        shutil.rmtree(root)
        raise ChatError("Downloaded Word content could not be extracted; retained sources were not replaced.", 422) from None


def prepare_case(
    client: WrsClient, directory: Path, payload: dict, progress: Callable[[str], None],
    *, tree: dict | None = None, major_revisions: bool = False,
) -> dict:
    request = validate_request(payload)
    root = directory / uuid.uuid4().hex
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
        identities: set[str] = set()
        for index, selection in enumerate(selections):
            progress(f"Fetching {index + 1}/{len(selections)}: {selection['number']} {selection['version']}")
            document = client.resolve(selection["number"], selection["version"])
            if document["ID"] in identities:
                raise ChatError("One Windchill object was selected more than once.", 422)
            identities.add(document["ID"])
            folder = root / ("parent_document" if index < 2 else "child_document")
            name, provenance = client.download(document, folder)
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
        if major_revisions and verified_parent_sample(sources[names[0]], sources[names[1]]):
            scenario["analysis_profile"] = "verified_st1126_ac_ad"
            scenario["analysis_profile_source"] = (
                "Both parent SHA-256 hashes match the previously validated ST1126-2 AC/AD sample. "
                "Only its change classification is reused; downstream impacts are not prefilled."
            )
            scenario["required_references"] = ["D2000034047", "D2000034046"]
        if major_revisions or tree is not None:
            scenario["version_source"] = (
                "Latest two distinct letter revisions; latest visible numeric iteration within each. "
                "States are informational, not a released-only filter. Exact files are retained for this conversation."
            )
        if tree is not None:
            scenario["relationship_source"] = (
                "Windchill Document Tree / Latest: initial direct downstream scope, "
                "read through the authenticated UI adapter and resolved to exact WRS objects. "
                "Not a recursive impact assessment or a generic reference-link list."
            )
            scenario["document_tree"] = tree
        (root / "scenario.json").write_text(json.dumps(scenario, ensure_ascii=False, indent=2), encoding="utf-8")
        progress("Extracting text and computing deterministic changes")
        data = build(root, root)
        if len(data["changes"]) > 40:
            raise ChatError("This pair exceeds the 40-change demo limit. The current workspace was not replaced.", 422)
        data["source_mode"] = "wrs_snapshot"
        (root / "snapshot.json").write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        return data
    except (ChatError, OSError):
        shutil.rmtree(root)
        raise
    except (ValueError, KeyError, ET.ParseError, struct.error, zipfile.BadZipFile):
        shutil.rmtree(root)
        raise ChatError("Downloaded Word content could not be extracted. The current workspace was not replaced.", 422) from None
