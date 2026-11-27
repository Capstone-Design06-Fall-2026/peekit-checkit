"""Tool contracts (equals / unchanged / absent) checked against registered sources."""

import json
import tempfile
import unittest
from pathlib import Path

from peekit_checkit import LocalFileSource, SourceRegistry, ToolContract
from peekit_checkit.core import contracts


class ContractTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.registry = SourceRegistry(default=LocalFileSource(self.root))
        self.write({"status": "모집 중", "q2_max_len": 1000}, [])

    def write(self, posting, applications):
        (self.root / "posting.json").write_text(json.dumps(posting, ensure_ascii=False), encoding="utf-8")
        (self.root / "apps.json").write_text(json.dumps({"items": applications}), encoding="utf-8")

    def test_validation(self):
        with self.assertRaises(ValueError):
            ToolContract("exists", "posting.json")
        with self.assertRaises(ValueError):
            ToolContract("equals", "")
        with self.assertRaises(ValueError):
            ToolContract("equals", "posting.json", "status")
        with self.assertRaises(ValueError):
            ToolContract("absent", "apps.json", "/items")
        c = ToolContract.from_dict({"type": "absent", "uri": "apps.json", "pointer": "/items",
                                    "match": {"posting_id": "p1"}, "message": "중복 지원"})
        self.assertEqual(c.match, {"posting_id": "p1"})

    def test_equals_unchanged_absent(self):
        rules = [
            ToolContract("equals", "posting.json", "/status", "모집 중"),
            ToolContract("unchanged", "posting.json", "/q2_max_len"),
            ToolContract("absent", "apps.json", "/items", match={"posting_id": "p1"}, message="중복 지원"),
        ]
        base = contracts.capture(self.registry, rules)
        self.assertEqual([b["held"] for b in base], [True, True, True])
        self.assertIsNone(base[0]["value"])
        self.assertIsInstance(base[1]["value"], str)
        self.assertEqual(contracts.check(self.registry, rules, base), {"verdict": "KEEP", "changes": []})

        self.write({"status": "마감", "q2_max_len": 700}, [{"posting_id": "p2"}, {"posting_id": "p1"}])
        result = contracts.check(self.registry, rules, base)
        self.assertEqual(result["verdict"], "BLOCK")
        self.assertEqual([c["contract"] for c in result["changes"]], ["equals", "unchanged", "absent"])
        self.assertEqual(result["changes"][2]["message"], "중복 지원")
        self.assertIn("/items/1", result["changes"][2]["reason"])

    def test_same_version_skips_read_but_a_violation_at_plan_time_is_rechecked(self):
        rules = [ToolContract("equals", "posting.json", "/status", "모집 중")]
        base = contracts.capture(self.registry, rules)
        reads = []
        original = self.registry.read
        self.registry.read = lambda uri: reads.append(uri) or original(uri)
        self.assertEqual(contracts.check(self.registry, rules, base)["verdict"], "KEEP")
        self.assertEqual(reads, [])

        self.write({"status": "마감", "q2_max_len": 1000}, [])
        self.registry.read = original
        closed = contracts.capture(self.registry, rules)
        self.assertFalse(closed[0]["held"])
        self.registry.read = lambda uri: reads.append(uri) or original(uri)
        self.assertEqual(contracts.check(self.registry, rules, closed)["verdict"], "BLOCK")
        self.assertEqual(reads, ["posting.json"])

    def test_unreadable_source_or_missing_baseline_blocks(self):
        rules = [ToolContract("equals", "gone.json", "/status", "모집 중"),
                 ToolContract("unchanged", "posting.json", "/status"),
                 ToolContract("absent", "posting.json", "/status", match={"a": 1})]
        result = contracts.check(self.registry, rules)
        self.assertEqual(result["verdict"], "BLOCK")
        self.assertEqual(len(result["changes"]), 3)
        with self.assertRaises(ValueError):
            contracts.check(self.registry, rules, [None])


if __name__ == "__main__":
    unittest.main()
