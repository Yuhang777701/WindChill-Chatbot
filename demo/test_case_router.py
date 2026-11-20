import unittest
from pathlib import Path
import tempfile
from unittest.mock import Mock

from case_router import CaseRouter
from chat import SessionStore
from llm import ChatError


def make_data(case_dir: str) -> dict:
    return {
        "case_id": case_dir, "changes": [], "children": [], "parents": {},
        "pairs": [], "scenario": {},
    }


class FakeService:
    """Mimics a ChatService for a single case, sharing the flat session store."""

    def __init__(self, data, directory):
        self.data = data
        self.case_id = data["case_id"]
        self.store = SessionStore(directory, data["case_id"])
        self.calls = []

    def ask(self, session_id, question, mode="auto", document_id=""):
        self.calls.append((session_id, question, mode, document_id))
        return {
            "case_id": self.case_id,
            "summary": f"answered from {self.case_id}",
        }


class RouterTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.default = FakeService(make_data("st1126-2"), self.root)
        self.registry = Mock()
        self.registry.resolve_case.return_value = None
        self.factories: dict[str, FakeService] = {"st1126-2": self.default}
        self.factory_args: list[tuple[str, dict]] = []

        def factory(case_dir, data):
            self.factory_args.append((case_dir, data))
            service = FakeService(data, self.root)
            self.factories[case_dir] = service
            return service

        self.router = CaseRouter(
            self.root, self.default, "st1126-2",
            registry=self.registry, service_factory=factory,
        )

    def tearDown(self):
        self.tmp.cleanup()

    def test_create_binds_default_case(self):
        session = self.router.create()
        self.assertEqual(session["current_case"], "st1126-2")
        self.assertEqual(session["case_id"], "st1126-2")

    def test_same_case_no_reroute(self):
        self.registry.resolve_case.return_value = "st1126-2"
        session = self.router.create()
        answer = self.router.ask(session["id"], "summarize the change")
        self.assertEqual(answer["current_case"], "st1126-2")
        self.assertEqual(len(self.default.calls), 1)
        self.assertEqual(self.default.calls[0][1], "summarize the change")

    def test_cross_case_reroute_uses_target_service(self):
        self.registry.resolve_case.return_value = "81440885"
        self.registry.has.return_value = True
        self.registry.ensure_loaded.return_value = make_data("81440885")
        session = self.router.create()
        answer = self.router.ask(session["id"], "analyze 81440885 J vs H impact")
        self.assertEqual(answer["current_case"], "81440885")
        self.assertEqual(self.factories["81440885"].calls[0][1], "analyze 81440885 J vs H impact")
        self.assertEqual(self.factory_args[0][0], "81440885")

    def test_turn_and_session_record_target_case(self):
        self.registry.resolve_case.return_value = "81440885"
        self.registry.ensure_loaded.return_value = make_data("81440885")
        session = self.router.create()
        self.router.ask(session["id"], "analyze 81440885")
        persisted = self.router.store.load(session["id"], require_current=False)
        self.assertEqual(persisted["current_case"], "81440885")
        self.assertEqual(persisted["case_id"], "81440885")

    def test_ambiguous_no_reroute_stays_current(self):
        self.registry.resolve_case.return_value = None
        session = self.router.create()
        answer = self.router.ask(session["id"], "both numbers mentioned")
        self.assertEqual(answer["current_case"], "st1126-2")
        self.assertEqual(len(self.factories), 1)  # no extra service built

    def test_reroute_to_unknown_case_stays_current(self):
        self.registry.resolve_case.return_value = "ghost"
        self.registry.has.return_value = False
        session = self.router.create()
        answer = self.router.ask(session["id"], "ghost question")
        self.assertEqual(answer["current_case"], "st1126-2")

    def test_missing_load_raises(self):
        self.registry.resolve_case.return_value = "81440885"
        self.registry.has.return_value = True
        self.registry.ensure_loaded.return_value = None
        session = self.router.create()
        with self.assertRaises(ChatError):
            self.router.ask(session["id"], "analyze 81440885")

    def test_factory_called_once_per_case(self):
        self.registry.resolve_case.return_value = None
        self.router._service_for("b", make_data("b"))
        self.router._service_for("b", make_data("b"))
        self.assertEqual(sum(1 for c in self.factory_args if c[0] == "b"), 1)

    def test_delete_session(self):
        session = self.router.create()
        self.router.delete_session(session["id"])
        with self.assertRaises(ChatError):
            self.router.store.load(session["id"], require_current=False)

    def test_list_returns_conversations(self):
        session = self.router.create()
        rows = self.router.list()
        self.assertTrue(any(r["id"] == session["id"] for r in rows))


if __name__ == "__main__":
    unittest.main()