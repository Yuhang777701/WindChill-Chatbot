from __future__ import annotations

import base64
import hashlib
import io
import json
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit
from xml.etree import ElementTree as ET

sys.path.insert(0, str(Path(__file__).resolve().parent))

from chat import ChatService
from analysis import categorize
from llm import ChatError
from wrs import CORE_NS, STRUCTURE_NS, MAX_FILE_BYTES, WrsClient, prepare_case, structure_nodes, validate_request

BASE = "https://unit.seagate.com/Windchill"


def word_bytes(text: str) -> bytes:
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("[Content_Types].xml", '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"/>')
        archive.writestr("word/document.xml", '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body><w:p><w:r><w:t>' + text + "</w:t></w:r></w:p></w:body></w:document>")
    return output.getvalue()


def structure_xml(root: dict, children: list[dict], *, has_children: bool = False) -> str:
    tree = ET.Element(STRUCTURE_NS + "descendantList")
    items = ET.SubElement(tree, STRUCTURE_NS + "items")
    for index, child in enumerate(children, 1):
        node = ET.SubElement(items, STRUCTURE_NS + "descendant")
        for key, value in (
            ("id", child["ID"]), ("parentId", root["ID"]),
            ("hasChildren", str(has_children).lower()), ("hasUnresolvedObjectsByAccessRights", "false"),
        ):
            ET.SubElement(node, STRUCTURE_NS + key).text = value
        obj = ET.SubElement(node, STRUCTURE_NS + "object")
        ET.SubElement(obj, STRUCTURE_NS + "id").text = child["ID"]
        attrs = ET.SubElement(obj, STRUCTURE_NS + "attributes")
        entry = ET.SubElement(attrs, CORE_NS + "entry", key="Number")
        ET.SubElement(entry, CORE_NS + "value").text = child["Number"]
        link_id = f"OR:wt.doc.WTDocumentUsageLink:{index}"
        link = ET.SubElement(ET.SubElement(node, STRUCTURE_NS + "links"), STRUCTURE_NS + "links")
        ET.SubElement(link, STRUCTURE_NS + "id").text = link_id
        path = ET.SubElement(ET.SubElement(node, STRUCTURE_NS + "paths"), STRUCTURE_NS + "paths")
        for key, value in (("parentTreeId", "/"), ("treeId", "/" + child["Number"]), ("link", link_id)):
            ET.SubElement(path, STRUCTURE_NS + key).text = value
    return ET.tostring(tree, encoding="unicode")


class FixtureTransport:
    def __init__(self):
        self.documents = [
            {"ID": "OR:wt.doc.WTDocument:1", "Number": "P100", "Name": "Synthetic parent", "Revision": "A", "Version": "A.1", "State": {"Value": "RELEASED", "Display": "Released"}},
            {"ID": "OR:wt.doc.WTDocument:2", "Number": "P100", "Name": "Synthetic parent", "Revision": "B", "Version": "B.1", "State": {"Value": "DRAFT", "Display": "Draft"}},
            {"ID": "OR:wt.doc.WTDocument:3", "Number": "D100", "Name": "Synthetic downstream", "Revision": "C", "Version": "C.1", "State": {"Value": "RELEASED", "Display": "Released"}},
        ]
        for document in self.documents:
            document["VersionID"] = document["ID"].replace("OR:", "VR:", 1)
        self.bodies = {
            "1": word_bytes("All temporary changes require review."),
            "2": word_bytes("All temporary changes require approved review."),
            "3": word_bytes("Temporary changes require process owner review."),
        }
        self.calls = []
        self.fail_file = ""
        self.wrong_size = False
        self.relations = {("2", "ancestors"): ["3"], ("3", "descendants"): ["2"]}
        self.structure_error = False

    def __call__(self, url: str, binary: bool) -> dict:
        self.calls.append((url, binary))
        if binary:
            identity = urlsplit(url).path.rsplit("/", 1)[-1].split(".")[0]
            if identity == self.fail_file:
                return {"error": "HTTP 500: Content file not found", "status": 500}
            return {"status": 200, "encoded": base64.b64encode(self.bodies[identity]).decode()}
        if "/servlet/rest/structure/objects/" in url:
            if self.structure_error:
                return {"error": "Tree unavailable", "status": 502}
            identity = url.split("WTDocument:", 1)[1].split("/", 1)[0]
            direction = urlsplit(url).path.rsplit("/", 1)[-1]
            root = next(row for row in self.documents if row["ID"].endswith(":" + identity))
            ids = self.relations.get((identity, direction), [])
            children = [row for row in self.documents if row["ID"].rsplit(":", 1)[-1] in ids]
            return {"status": 200, "text": structure_xml(root, children, has_children=True)}
        if "/PrimaryContent" in url:
            identity = url.split("WTDocument:", 1)[1].split("'", 1)[0]
            return {"status": 200, "data": {
                "@odata.type": "#PTC.ApplicationData", "ID": "content-" + identity,
                "FileName": "synthetic.docx", "FileSize": len(self.bodies[identity]) + int(self.wrong_size),
                "Content": {"URL": BASE + "/files/" + identity + ".docx?sign=synthetic-test-signature"},
            }}
        if "/Versions" in url:
            return {"status": 200, "data": {"value": self.documents}}
        query = parse_qs(urlsplit(url).query)["$filter"][0]
        if query.startswith("ID eq"):
            ids = [part.split("'")[1] for part in query.split(" or ")]
            rows = [row for row in self.documents if row["ID"] in ids]
        else:
            number = query.split("'")[1]
            rows = [row for row in self.documents if row["Number"] == number]
        return {"status": 200, "data": {"@odata.count": len(rows), "value": rows}}


class StructureTests(unittest.TestCase):
    def setUp(self):
        self.transport = FixtureTransport()
        self.client = WrsClient(BASE, self.transport)
        self.root = self.transport.documents[1]

    def test_both_directions_resolve_exact_versions_without_downloading(self):
        downstream = self.client.tree(self.root)
        self.assertEqual(downstream["source"], "windchill_structure_api")
        self.assertEqual(downstream["api_direction"], "ancestors")
        self.assertEqual(downstream["children"][0]["version"], "C.1")
        self.assertEqual(downstream["children"][0]["object_id"], "OR:wt.doc.WTDocument:3")
        self.assertTrue(downstream["children"][0]["has_children"])
        upstream = self.client.tree(self.transport.documents[2], "upstream")
        self.assertEqual(upstream["api_direction"], "descendants")
        self.assertEqual(upstream["children"][0]["number"], "P100")
        self.assertFalse(any(binary for _, binary in self.transport.calls))

    def test_numeric_iterations_are_taken_from_metadata_not_old_environment(self):
        self.transport.documents[2]["Version"] = "C.12"
        tree = self.client.tree(self.root)
        self.assertEqual(tree["children"][0]["version"], "C.12")
        self.assertEqual(tree["root_version_id"], self.root["VersionID"])

    def test_empty_structure_is_valid_without_metadata_requests(self):
        self.transport.relations.clear()
        tree = self.client.tree(self.root)
        self.assertEqual(tree["children"], [])
        self.assertEqual(len(self.transport.calls), 1)

    def test_incomplete_or_mismatching_metadata_is_rejected(self):
        original = self.transport.__call__
        for rows in ([], [self.transport.documents[2]] * 2, [{**self.transport.documents[2], "Number": "WRONG"}]):
            def request(url, binary):
                if "/Documents?" in url:
                    return {"data": {"value": rows}}
                return original(url, binary)
            with self.subTest(rows=rows), self.assertRaises(ChatError):
                WrsClient(BASE, request).tree(self.root)

    def test_invalid_xml_scope_rights_and_paths_are_rejected(self):
        good = structure_xml(self.root, [self.transport.documents[2]])
        self.assertEqual(len(structure_nodes(good, self.root["ID"])), 1)
        root = ET.fromstring(good)
        invalid = [good[:-8], "<html/>", '<!DOCTYPE x><x/>']
        for name, value in (
            ("parentId", "OR:wt.doc.WTDocument:999"), ("hasUnresolvedObjectsByAccessRights", "true"),
            ("hasChildren", "unknown"), ("parentTreeId", "/deeper"),
        ):
            changed = ET.fromstring(good)
            changed.find(".//" + STRUCTURE_NS + name).text = value
            invalid.append(ET.tostring(changed, encoding="unicode"))
        child = root.find(".//" + STRUCTURE_NS + "descendant")
        items = root.find(STRUCTURE_NS + "items")
        for _ in range(200):
            items.append(ET.fromstring(ET.tostring(child, encoding="unicode")))
        invalid.append(ET.tostring(root, encoding="unicode"))
        for text in invalid:
            with self.subTest(text=text[:90]), self.assertRaises(ChatError):
                structure_nodes(text, self.root["ID"])

    def test_missing_vr_never_guesses_from_or(self):
        with self.assertRaisesRegex(ChatError, "VersionID"):
            self.client.tree({key: value for key, value in self.root.items() if key != "VersionID"})
        self.assertFalse(self.transport.calls)

    def test_duplicate_link_rows_count_a_document_once(self):
        child = self.transport.documents[2]
        xml = structure_xml(self.root, [child, child])
        def request(url, binary):
            return {"text": xml} if "/structure/" in url else self.transport(url, binary)
        tree = WrsClient(BASE, request).tree(self.root)
        self.assertEqual(len(tree["children"]), 1)
        self.assertEqual(len(tree["edges"]), 2)


class AcquisitionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.directory = Path(self.temp.name)
        self.transport = FixtureTransport()
        self.client = WrsClient(BASE, self.transport)
        self.payload = {"number": "P100", "old_version": "A.1", "new_version": "B.1", "children": [{"number": "D100", "version": "C.1"}]}

    def tearDown(self):
        self.temp.cleanup()

    def test_exact_files_build_generic_case_with_traceable_sources(self):
        data = prepare_case(self.client, self.directory, self.payload, lambda message: None)
        self.assertEqual(len(data["children"]), 1)
        self.assertEqual(data["parents"]["old"]["provenance"]["version"], "A.1")
        self.assertEqual(data["parents"]["new"]["provenance"]["state"]["Display"], "Draft")
        self.assertEqual(data["changes"][0]["category"], "content")
        self.assertEqual(data["insights"], [])
        self.assertNotIn("synthetic-test-signature", json.dumps(data))
        self.assertIn("User-declared", data["scenario"]["relationship_source"])
        self.assertTrue(list(self.directory.glob("*\\snapshot.json")))
        context = ChatService(data, self.directory / "sessions", None).index.context("Compare revisions", "", "", "change_summary", "")
        self.assertEqual(context["changes"][0]["kind"], "substantive")
        self.assertEqual(context["comparison"]["new"]["provenance"]["version"], "B.1")

    def test_missing_exact_version_never_substitutes_another_iteration(self):
        with self.assertRaisesRegex(ChatError, "No other version"):
            self.client.resolve("P100", "A.9")
        self.assertFalse(any(binary for _, binary in self.transport.calls))

    def test_verified_profile_preserves_secondary_changes_without_static_impacts(self):
        for row, revision in zip(self.transport.documents[:2], ("AC", "AD")):
            row.update(Number="ST1126-2", Revision=revision, Version=revision + ".1")
        self.payload.update(number="ST1126-2", old_version="AC.1", new_version="AD.1")
        # Localize the parent bodies to realistic approval-page content for this
        # test only; the shared bodies["1"]/["2"] fixture stays unchanged so the
        # document-library tests keep their original ST1126-2 body expectations.
        self.transport.bodies = {
            **self.transport.bodies,
            "1": word_bytes("Robert Netzer\nSr. Engineering Director, RHT Core Teams"),
            "2": word_bytes("Bob DeVries\nSr. Engineering Director, RHT Core Teams"),
        }
        digests = tuple(hashlib.sha256(self.transport.bodies[key]).hexdigest() for key in ("1", "2"))
        with patch("analysis.VERIFIED_PARENT_HASHES", digests):
            data = prepare_case(self.client, self.directory, self.payload, lambda message: None, major_revisions=True)
        self.assertEqual(data["scenario"]["analysis_profile"], "verified_st1126_ac_ad")
        self.assertEqual(data["scenario"]["required_references"], ["D2000034047", "D2000034046"])
        self.assertEqual(len(data["changes"]), 1)
        self.assertEqual(data["changes"][0]["category"], "approval")
        self.assertEqual(data["pairs"][0]["status"], "manual")
        self.assertEqual(data["pairs"][0]["evidence"], [])
        self.assertEqual(data["insights"], [])

    def test_approval_and_revision_history_are_substantive_key_changes(self):
        # Real ST1126-2 front-matter samples: an approver change and a revision
        # history row must be classified as substantive "approval", not demoted to
        # administrative by a raw block offset that varies between extractions.
        approver = categorize(
            "Robert Netzer\nSr. Engineering Director, RHT Core Teams",
            "Bob DeVries\nSr. Engineering Director", 120)
        revision_row = categorize(
            "",
            "AD\nUpdate approvers removing WB Lim, Ket Polachan & Li Lian\nvanced (ref doc#D2000034047)", 3)
        self.assertEqual(approver[0], "approval")
        self.assertEqual(revision_row[0], "approval")
        # A change at the same low offset that is still a genuine body requirement
        # keeps its specific rule priority, not the approval fallback.
        requirement = categorize(
            "All temporary changes require submission.",
            "All temporary changes shall require submission.", 1)
        self.assertEqual(requirement[0], "requirement")

    def test_punctuation_and_page_number_changes_stay_editorial_even_on_front_matter(self):
        self.assertEqual(categorize("9.5 Resolve ECN 32", "9.5 Resolve ECN 31", 2)[0], "editorial")
        self.assertEqual(categorize("Review the clause.", "Review the   clause.", 5)[0], "editorial")

    def test_same_number_and_revisions_with_unknown_content_stay_generic(self):
        for row, revision in zip(self.transport.documents[:2], ("AC", "AD")):
            row.update(Number="ST1126-2", Revision=revision, Version=revision + ".1")
        self.payload.update(number="ST1126-2", old_version="AC.1", new_version="AD.1")
        data = prepare_case(self.client, self.directory, self.payload, lambda message: None, major_revisions=True)
        self.assertEqual(data["scenario"]["analysis_profile"], "generic")
        self.assertEqual(data["changes"][0]["category"], "content")
        self.assertEqual(data["scenario"]["required_references"], [])

    def test_explicit_and_latest_pair_use_identical_content_based_classification(self):
        for row, revision in zip(self.transport.documents[:2], ("AC", "AD")):
            row.update(Number="ST1126-2", Revision=revision, Version=revision + ".1")
        self.payload.update(number="ST1126-2", old_version="AC.1", new_version="AD.1")
        digests = tuple(hashlib.sha256(self.transport.bodies[key]).hexdigest() for key in ("1", "2"))
        with patch("analysis.VERIFIED_PARENT_HASHES", digests):
            explicit = prepare_case(self.client, self.directory, self.payload, lambda message: None)
            latest = prepare_case(self.client, self.directory, self.payload, lambda message: None,
                                  major_revisions=True)
        self.assertEqual(explicit["scenario"]["analysis_profile"], latest["scenario"]["analysis_profile"])
        self.assertEqual(explicit["changes"], latest["changes"])

    def test_history_can_resolve_an_exact_nonlatest_iteration(self):
        original = self.transport.documents[0]
        self.transport.documents[0] = {**original, "ID": "OR:wt.doc.WTDocument:4", "Version": "A.2"}

        def request(url, binary):
            if "/Versions" in url:
                return {"data": {"value": [original]}}
            return self.transport(url, binary)

        self.assertEqual(WrsClient(BASE, request).resolve("P100", "A.1")["ID"], original["ID"])

    def test_failed_required_download_cleans_partial_snapshot(self):
        self.transport.fail_file = "2"
        with self.assertRaisesRegex(ChatError, "Content file not found"):
            prepare_case(self.client, self.directory, self.payload, lambda message: None)
        self.assertEqual(list(self.directory.iterdir()), [])

    def test_wrong_size_or_html_cannot_be_saved_as_word(self):
        self.transport.wrong_size = True
        with self.assertRaisesRegex(ChatError, "declared primary file size"):
            prepare_case(self.client, self.directory, self.payload, lambda message: None)
        self.transport.wrong_size = False
        self.transport.bodies["1"] = b"<html>not a word file</html>"
        with self.assertRaisesRegex(ChatError, "not a Word DOCX"):
            prepare_case(self.client, self.directory, self.payload, lambda message: None)
        self.assertEqual(list(self.directory.iterdir()), [])

    def test_empty_downstream_scope_supports_comparison_but_not_impact_claims(self):
        self.payload["children"] = []
        data = prepare_case(self.client, self.directory, self.payload, lambda message: None)
        index = ChatService(data, self.directory / "sessions", None).index
        with self.assertRaisesRegex(ChatError, "No downstream"):
            index.context("Analyze downstream impact", "", "", "impact_analysis", "")
        self.assertTrue(index.context("Compare revisions", "", "", "change_summary", "")["changes"])

    def test_generic_comparison_and_impact_use_existing_answer_validation(self):
        from test_chat import answer_for, mock_model_client
        from llm import ModelConfig

        data = prepare_case(self.client, self.directory, self.payload, lambda message: None)
        client = mock_model_client()
        client.config = ModelConfig("synthetic-test-only")
        client.complete.side_effect = lambda context, history, question: answer_for(context, model_response=True)
        service = ChatService(data, self.directory / "sessions", client)
        for mode, question in [("change_summary", "Compare the selected versions"), ("impact_analysis", "Analyze D100 impact")]:
            with self.subTest(mode=mode):
                session = service.store.create()
                saved = service.ask(session["id"], question, mode)
                self.assertEqual(saved["turns"][-1]["status"], "complete")
                self.assertTrue(saved["turns"][-1]["sources"])
                self.assertIn("provenance", saved["turns"][-1]["sources"][0])

    def test_comparison_transport_receives_category_and_authority_boundaries(self):
        from llm import ModelClient, ModelConfig

        data = prepare_case(self.client, self.directory, self.payload, lambda message: None)
        context = ChatService(data, self.directory / "sessions", None).index.context("Compare revisions", "", "", "change_summary", "")
        with patch.object(ModelClient, "_completion", return_value={}) as completion:
            ModelClient(ModelConfig("synthetic-test-only")).complete(context, [], "Compare")
        evidence = json.loads(completion.call_args.args[0][1]["content"].split("\n", 1)[1])
        self.assertEqual(evidence["changes"][0]["category"], "content")
        self.assertIn("User-declared", evidence["relationship_source"])
        self.assertEqual(evidence["comparison"]["new"]["provenance"]["version"], "B.1")

    def test_document_qa_prompt_distinguishes_acquired_files_from_latest_live_data(self):
        from llm import ModelClient, ModelConfig

        data = prepare_case(self.client, self.directory, self.payload, lambda message: None)
        context = ChatService(data, self.directory / "sessions", None).index.context(
            "Summarize this document", "", "", "document_qa", data["parents"]["new"]["id"],
        )
        with patch.object(ModelClient, "_completion", return_value={}) as completion:
            ModelClient(ModelConfig("synthetic-test-only")).complete(context, [], "Download and explain")
        messages = completion.call_args.args[0]
        self.assertIn("acquisition of those original files has already succeeded", messages[0]["content"])
        self.assertIn("not a new download or proof of the latest live version", messages[0]["content"])
        evidence = json.loads(messages[1]["content"].split("\n", 1)[1])
        self.assertTrue(evidence["sources"][0]["provenance"]["origin"])
        self.assertEqual(len(evidence["sources"][0]["provenance"]["sha256"]), 64)

    def test_execution_facts_are_included_in_qa_and_compact_comparison_prompts(self):
        from llm import ModelClient, ModelConfig

        data = prepare_case(self.client, self.directory, self.payload, lambda message: None)
        service = ChatService(data, self.directory / "sessions", None)
        facts = {"origin": BASE, "refresh_requested": True, "metadata_checks": [], "files": []}
        for mode in ("document_qa", "change_summary"):
            with self.subTest(mode=mode):
                context = service.index.context("Summarize", "", "", mode, "")
                context["execution_evidence"] = facts
                context["answer_language"] = "Chinese"
                with patch.object(ModelClient, "_completion", return_value={}) as completion:
                    ModelClient(ModelConfig("synthetic-test-only")).complete(context, [], "è¯·æ¦‚è¿°")
                messages = completion.call_args.args[0]
                self.assertIn("authoritative for actions in THIS request", messages[0]["content"])
                self.assertIn("not as a checklist to show the customer", messages[0]["content"])
                self.assertIn("Still explain a material limitation", messages[0]["content"])
                self.assertIn("Chinese", messages[0]["content"])
                evidence = json.loads(messages[1]["content"].split("\n", 1)[1])
                self.assertEqual(evidence["execution_evidence"], facts)

    def test_input_validation_and_untrusted_origins(self):
        for values in [
            {**self.payload, "number": "../outside"},
            {**self.payload, "new_version": "A.1"},
            {**self.payload, "semantic": "yes"},
            {**self.payload, "children": [{"number": "P100", "version": "A.1"}]},
        ]:
            with self.subTest(values=values), self.assertRaises(ChatError):
                validate_request(values)
        for base in ["http://unit.seagate.com/Windchill", "https://other.example/Windchill", "https://unit.seagate.com/Windchill?token=hidden"]:
            with self.subTest(base=base), self.assertRaises(ChatError):
                WrsClient(base, self.transport)

    def test_pagination_must_finish_and_remain_on_the_configured_api(self):
        for link in ["https://other.example/file", self.client.api + "/Documents"]:
            with self.subTest(link=link):
                client = WrsClient(BASE, lambda url, binary: {"data": {"value": [], "@odata.nextLink": link}})
                with self.assertRaises(ChatError):
                    client.collection(client.api + "/Documents")

    def test_exact_record_and_change_limits(self):
        for count in (200, 201):
            with self.subTest(records=count):
                client = WrsClient(BASE, lambda url, binary: {"data": {"value": [{}] * count}})
                if count == 200:
                    self.assertEqual(len(client.collection(client.api + "/Documents")), 200)
                else:
                    with self.assertRaisesRegex(ChatError, "200-record"):
                        client.collection(client.api + "/Documents")
        for count in (40, 41):
            with self.subTest(changes=count), patch("wrs.build", return_value={"changes": [{}] * count}):
                if count == 40:
                    self.assertEqual(len(prepare_case(self.client, self.directory, self.payload, lambda message: None)["changes"]), 40)
                else:
                    with self.assertRaisesRegex(ChatError, "40-change"):
                        prepare_case(self.client, self.directory, self.payload, lambda message: None)

    def test_exact_download_size_boundary(self):
        binary = bytes.fromhex("d0cf11e0a1b11ae1") + b"\x00" * (MAX_FILE_BYTES - 8)

        def request(url, is_binary):
            if is_binary:
                return {"encoded": base64.b64encode(binary).decode()}
            return {"data": {"FileName": "synthetic.doc", "FileSize": len(binary), "Content": {"URL": BASE + "/files/file.doc"}}}

        client = WrsClient(BASE, request)
        name, provenance = client.download(self.transport.documents[0], self.directory)
        self.assertEqual((self.directory / name).stat().st_size, 20 * 1024 * 1024)
        self.assertEqual(provenance["bytes"], MAX_FILE_BYTES)
        binary += b"\x00"
        with self.assertRaisesRegex(ChatError, "20 MiB"):
            client.download(self.transport.documents[1], self.directory)

if __name__ == "__main__":
    unittest.main()
