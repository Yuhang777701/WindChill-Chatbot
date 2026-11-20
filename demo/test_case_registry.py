import unittest
from pathlib import Path
import tempfile
from unittest.mock import patch

from case_registry import CaseRegistry


def make_case(root: Path, case: str, parents: list[str], children: list[str]):
    d = root / "test_documents" / case
    d.mkdir(parents=True, exist_ok=True)
    for name in parents:
        (d / name).write_bytes(b"x")
    if children:
        ch = d / "children"
        ch.mkdir(exist_ok=True)
        for name in children:
            (ch / name).write_bytes(b"x")


class CaseRegistryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        make_case(self.root, "81440885",
                  ["81440885_H.3.pdf", "81440885_J.3.pdf"],
                  ["D2000050811_A.4.xlsx"])
        make_case(self.root, "st1126-2",
                  ["ST1126-2_AC.docx", "ST1126-2_AD.docx"],
                  ["RQIDC001_AV.docx"])
        self.reg = CaseRegistry(self.root, self.root / "demo")

    def tearDown(self):
        self.tmp.cleanup()

    def test_inventory(self):
        self.assertEqual(set(self.reg.case_dirs()), {"81440885", "st1126-2"})

    def test_resolve_unique_parent(self):
        self.assertEqual(self.reg.resolve_case("analyze 81440885 J vs H impact"), "81440885")

    def test_resolve_unique_child(self):
        self.assertEqual(self.reg.resolve_case("what about D2000050811"), "81440885")
        self.assertEqual(self.reg.resolve_case("check RQIDC001_AV"), "st1126-2")

    def test_resolve_absent(self):
        self.assertIsNone(self.reg.resolve_case("summarize the change"))

    def test_resolve_current_wins_on_tie(self):
        # both numbers are present; when the current case is among the matches
        # it wins (no silent reroute to the other case)
        self.assertEqual(
            self.reg.resolve_case("81440885 and st1126-2", current="81440885"),
            "81440885",
        )

    @patch("case_registry.build")
    def test_lazy_load_builds_and_caches(self, build):
        build.return_value = {"case_id": "x", "changes": [], "scenario": {}}
        data = self.reg.load("st1126-2")
        self.assertIn("changes", data)
        self.assertIs(self.reg.load("st1126-2"), data)  # cached
        build.assert_called_once()

    @patch("case_registry.build",
           return_value={"case_id": "y", "changes": [], "scenario": {}, "parents": {}})
    def test_resolve_and_load(self, build):
        case_dir, data = self.reg.resolve_and_load("analyze 81440885", current="st1126-2")
        self.assertEqual(case_dir, "81440885")
        self.assertIsNotNone(data)
        self.assertIn("parents", data)

    def test_unknown_case_raises(self):
        with self.assertRaises(KeyError):
            self.reg.load("does-not-exist")


if __name__ == "__main__":
    unittest.main()