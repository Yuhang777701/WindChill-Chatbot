from pathlib import Path
from tempfile import TemporaryDirectory
import json
import unittest
from unittest.mock import patch

import app


class LocalGenerationTests(unittest.TestCase):
    def test_original_file_mode_does_not_load_test_snapshots(self):
        with TemporaryDirectory() as root, patch.object(app, "DEMO", Path(root)), \
                patch.object(app, "SQLiteStore"), \
                patch.object(app, "_historical_children") as historical, \
                patch.object(app, "build", return_value={
                    "changes": [], "children": [], "pairs": []
                }) as build:
            result = app.generate(state_dir=Path(root))
            historical.assert_not_called()
            self.assertIsNone(build.call_args.kwargs["extracted"])
            self.assertEqual(result["source_mode"], "original_files")
            self.assertEqual(json.loads((Path(root) / "web" / "report.json").read_text())["source_mode"],
                             "original_files")
            self.assertFalse((Path(root) / "web" / "data.js").exists())

    def test_historical_snapshots_require_explicit_opt_in(self):
        with TemporaryDirectory() as root, patch.object(app, "DEMO", Path(root)), \
                patch.object(app, "SQLiteStore"), \
                patch.object(app, "_historical_children", return_value={"missing.docx": {}}), \
                patch.object(app, "build", return_value={
                    "changes": [], "children": [], "pairs": []
                }) as build:
            result = app.generate(state_dir=Path(root), historical_fixtures=True)
            self.assertEqual(build.call_args.kwargs["extracted"], {"missing.docx": {}})
            self.assertEqual(result["source_mode"], "historical_test_fixtures")
            self.assertEqual(json.loads((Path(root) / "web" / "report.json").read_text())["source_mode"],
                             "historical_test_fixtures")
            self.assertFalse((Path(root) / "web" / "data.js").exists())


if __name__ == "__main__":
    unittest.main()
