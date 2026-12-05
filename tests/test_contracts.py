"""Tool contracts (equals / unchanged / absent) checked against registered sources and runtime PreToolUse hooks."""

import json
import tempfile
import unittest
from pathlib import Path

from fake_llm import FakeLLM
from peekit_checkit import LocalFileSource, SourceRegistry, ToolContract, Workspace
from peekit_checkit.core import contracts
from peekit_checkit.core.llm import LLMError
from peekit_checkit.runtime import host
from peekit_checkit.runtime.source_config import configured_registry

OPEN = {"type": "equals", "uri": "posting.json", "pointer": "/status", "value": "모집 중"}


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


class RuntimeContractTests(unittest.TestCase):
    """The PreToolUse hook on Bash and external MCP calls: the internal model picks the saved targets a call
    performs, and their contracts are checked."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.status("모집 중")
        self.work = Workspace(self.root, registry=configured_registry(self.root))
        self.work.set_enabled(True)
        self.work.save_contracts("git push", [OPEN], action="지원서 브랜치 올리기")

    def status(self, value):
        (self.root / "posting.json").write_text(json.dumps({"status": value}, ensure_ascii=False), encoding="utf-8")

    def hook(self, llm, tool="Bash", args=None):
        data = dict(hook_event_name="PreToolUse", cwd=str(self.root), session_id="s", tool_use_id="call",
                    tool_name=tool, tool_input=args or {"command": "git -C repo push origin main"})
        return host.handle(self.work, data, llm).get("hookSpecificOutput", {})

    def test_a_call_the_model_picks_is_blocked_when_its_contract_breaks(self):
        llm = FakeLLM({"targets": ["git push"]})
        self.assertEqual(self.hook(llm), {})
        self.status("마감")
        out = self.hook(llm)
        self.assertEqual(out["permissionDecision"], "deny")
        self.assertIn("BLOCK", out["permissionDecisionReason"])
        self.assertIn("git -C repo push origin main", llm.prompts[-1])
        self.assertIn('"git push"', llm.prompts[-1])

    def test_a_call_the_model_does_not_pick_passes(self):
        self.status("마감")
        llm = FakeLLM({"targets": []})
        self.assertEqual(self.hook(llm, args={"command": "git status"}), {})
        self.assertEqual(self.hook(llm, "mcp__calendar__create_event", {"title": "면접"}), {})
        self.assertEqual(len(llm.prompts), 2)

    def test_without_contracts_or_for_peekit_tools_the_model_is_not_asked(self):
        llm = FakeLLM({"targets": ["git push"]})
        self.status("마감")
        self.assertEqual(self.hook(llm, "mcp__plugin_peekit_peekit__peekit_status", {}), {})
        empty = tempfile.TemporaryDirectory()
        self.addCleanup(empty.cleanup)
        self.work = Workspace(Path(empty.name))
        self.work.set_enabled(True)
        self.assertEqual(self.hook(llm), {})
        self.assertEqual(llm.prompts, [])

    def test_without_an_answer_every_contract_is_checked(self):
        llm = FakeLLM(LLMError("API 오류"))
        self.assertEqual(self.hook(llm, args={"command": "ls"}), {})
        self.status("마감")
        self.assertEqual(self.hook(llm, args={"command": "ls"})["permissionDecision"], "deny")

    def test_save_hook_fills_the_session(self):
        tool = "mcp__plugin_peekit_peekit__peekit_save_contract"
        out = self.hook(None, tool, {"target": "gh pr create", "contracts": [OPEN]})
        self.assertEqual(out["updatedInput"]["session"], "s")


if __name__ == "__main__":
    unittest.main()
