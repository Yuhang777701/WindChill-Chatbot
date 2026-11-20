import unittest
from pathlib import Path
import tempfile

from library_discovery import (
    DiscoveredCase, discover_all, discover_case, to_scenario,
    version_key, _scan_files,
)


def make_tree(root: Path, case: str, parents: list[str], children: list[str]):
    case_dir = root / "test_documents" / case
    case_dir.mkdir(parents=True, exist_ok=True)
    for name in parents:
        (case_dir / name).write_bytes(b"x")
    if children:
        ch = case_dir / "children"
        ch.mkdir(exist_ok=True)
        for name in children:
            (ch / name).write_bytes(b"x")
    return case_dir


class VersionKeyTests(unittest.TestCase):
    def test_letter_dominates_numeric(self):
        self.assertLess(version_key("AA.5"), version_key("AB.3"))
        self.assertLess(version_key("AC"), version_key("AD"))
        self.assertLess(version_key("H.3"), version_key("J.3"))

    def test_numeric_ties_break_within_same_letter(self):
        self.assertLess(version_key("J.3"), version_key("J.4"))
        self.assertLess(version_key("A.1"), version_key("A.2"))

    def test_mixed_letter_and_suffix(self):
        self.assertLess(version_key("AN.4"), version_key("AP.5"))

    def test_malformed_sorts_last(self):
        self.assertGreater(version_key("??!"), version_key("A.1"))


class DiscoverTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_discovers_parents_children_and_default_pair(self):
        make_tree(self.root, "81440885",
                  ["81440885_H.3.pdf", "81440885_J.3.pdf"],
                  ["D2000050811_A.4.xlsx"])
        case = discover_case("81440885", self.root)
        s = to_scenario(case)
        self.assertEqual(s["parent_old"], "81440885_H.3.pdf")
        self.assertEqual(s["parent_new"], "81440885_J.3.pdf")
        self.assertEqual(s["children"], ["D2000050811_A.4.xlsx"])
        self.assertEqual(s["analysis_profile"], "generic")

    def test_verified_profile_for_st1126_ac_ad(self):
        make_tree(self.root, "st1126-2",
                  ["ST1126-2_AC.docx", "ST1126-2_AD.docx"],
                  ["RQIDC001_AV.docx"])
        case = discover_case("st1126-2", self.root)
        s = to_scenario(case)
        self.assertEqual(s["analysis_profile"], "verified_st1126_ac_ad")

    def test_no_children_case(self):
        make_tree(self.root, "81453343",
                  ["81453343_AN.4.pdf", "81453343_AP.5.pdf"],
                  [])
        case = discover_case("81453343", self.root)
        s = to_scenario(case)
        self.assertEqual(s["children"], [])

    def test_explicit_version_override(self):
        make_tree(self.root, "x",
                  ["X_A.1.pdf", "X_B.1.pdf", "X_C.1.pdf"], [])
        case = discover_case("x", self.root)
        old, new = case.choose_default_pair()
        self.assertEqual(old.path.name, "X_B.1.pdf")
        self.assertEqual(new.path.name, "X_C.1.pdf")
        s = to_scenario(case, old_version="A.1", new_version="C.1")
        self.assertEqual(s["parent_old"], "X_A.1.pdf")
        self.assertEqual(s["parent_new"], "X_C.1.pdf")

    def test_discover_all_ignores_meta_files(self):
        make_tree(self.root, "c1", ["N_1.pdf", "M_1.pdf"], [])
        make_tree(self.root, "c2", ["P_1.pdf", "Q_1.pdf"], [])
        (self.root / "test_documents" / "baseline.json").write_text("{}")
        cases = {c.case_dir: c for c in discover_all(self.root)}
        self.assertEqual(set(cases), {"c1", "c2"})


if __name__ == "__main__":
    unittest.main()