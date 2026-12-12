"""Tool contracts (equals / unchanged / absent) checked against registered sources and runtime PreToolUse hooks."""

import json
import subprocess
import tempfile
import unittest
from pathlib import Path

from fake_llm import FakeLLM
from peekit_checkit import LocalFileSource, SourceRegistry, ToolContract, Workspace
from peekit_checkit.core import contracts
from peekit_checkit.core.llm import LLMError
from peekit_checkit.runtime import host
from peekit_checkit.runtime.source_config import configured_registry
from peekit_checkit.runtime.workspace import match_targets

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

    def test_absent_with_a_key_no_record_has_blocks_instead_of_passing(self):
        # 빈 목록이면 확인할 기록이 없어 지켜짐. 기록이 생겼는데 match 키가 어느 기록에도 없으면 중복인지 볼 수 없으므로 BLOCK.
        rules = [ToolContract("absent", "apps.json", "/items", match={"posting": "p1"}, message="중복 지원")]
        base = contracts.capture(self.registry, rules)
        self.assertEqual([b["held"] for b in base], [True])
        self.write({"status": "모집 중", "q2_max_len": 1000}, [{"posting_id": "p1"}])
        result = contracts.check(self.registry, rules, base)
        self.assertEqual(result["verdict"], "BLOCK")
        self.assertIn("'posting' 키가 없어", result["changes"][0]["reason"])
        self.assertFalse(contracts.capture(self.registry, rules)[0]["held"])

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

    def test_unchanged_without_pointer_compares_the_whole_body_of_a_non_json_source(self):
        notice = self.root / "notice.html"
        notice.write_text("<h1>과제 공지</h1><p>파일명: 학번_이름.pdf</p>", encoding="utf-8")
        rules = [ToolContract("unchanged", "notice.html")]
        base = contracts.capture(self.registry, rules)
        self.assertTrue(base[0]["held"])
        self.assertEqual(contracts.check(self.registry, rules, base), {"verdict": "KEEP", "changes": []})

        notice.write_text("<h1>과제 공지</h1><p>파일명: 과제1_학번_이름.pdf</p>", encoding="utf-8")
        result = contracts.check(self.registry, rules, base)
        self.assertEqual(result["verdict"], "BLOCK")
        self.assertEqual(result["changes"][0]["contract"], "unchanged")

    def test_a_contract_that_needs_json_explains_a_non_json_source(self):
        (self.root / "notice.html").write_text("<h1>과제 공지</h1>", encoding="utf-8")
        for rule in (ToolContract("equals", "notice.html", "/status", "모집 중"),
                     ToolContract("unchanged", "notice.html", "/status"),
                     ToolContract("absent", "notice.html", "", match={"a": 1})):
            with self.assertRaises(contracts.NonJSONSource) as caught:
                contracts.capture(self.registry, [rule])
            self.assertIn("JSON이 아닙니다", str(caught.exception))
            self.assertIn("pointer 없는 unchanged", str(caught.exception))

    def test_a_source_that_stops_being_json_blocks_with_the_reason(self):
        rules = [ToolContract("equals", "posting.json", "/status", "모집 중")]
        base = contracts.capture(self.registry, rules)
        (self.root / "posting.json").write_text("<h1>점검 중</h1>", encoding="utf-8")
        result = contracts.check(self.registry, rules, base)
        self.assertEqual(result["verdict"], "BLOCK")
        self.assertIn("JSON이 아닙니다", result["changes"][0]["reason"])
        self.assertNotIn("Expecting value", result["changes"][0]["reason"])

    def test_any_exception_while_checking_blocks(self):
        rule = ToolContract("equals", "posting.json", "/status", "모집 중")
        baseline = contracts.capture(self.registry, [rule])

        def timeout(uri):
            raise subprocess.TimeoutExpired(["gh"], 30)

        self.registry.peek = timeout
        result = contracts.check(self.registry, [rule], baseline)
        self.assertEqual(result["verdict"], "BLOCK")


class RuntimeContractTests(unittest.TestCase):
    """The PreToolUse hook on Bash and external MCP calls: the saved targets a call performs are found by name and
    command words, the internal model settles the unsure rest, and their contracts are checked."""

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

    def done(self, event="PostToolUse", tool="Bash", response=None):
        data = dict(hook_event_name=event, cwd=str(self.root), session_id="s", tool_use_id="call",
                    tool_name=tool, tool_input={"command": "git -C repo push origin main"},
                    tool_response=response or {"stdout": "", "stderr": "", "interrupted": False})
        self.assertEqual(host.handle(self.work, data, None), {})

    def pending(self):
        return [(p["target"], p["revision"]) for p in self.work.resume()]

    def test_a_checked_call_that_succeeds_releases_its_contract(self):
        llm = FakeLLM({"targets": ["git push"]})
        for failed in ({"event": "PostToolUseFailure"}, {"response": {"interrupted": True}}):
            self.assertEqual(self.hook(llm), {})
            self.done(**failed)
            self.assertEqual(self.pending(), [("git push", 1)])
        self.assertEqual(self.hook(llm), {})
        self.done()
        self.assertEqual(self.pending(), [])
        # The push happened; its contract no longer guards later calls.
        self.status("마감")
        self.assertEqual(self.hook(llm), {})
        self.assertEqual(len(llm.prompts), 1)  # The same call is asked about once.

    def test_an_unpicked_call_or_a_contract_saved_again_stays_pending(self):
        self.assertEqual(self.hook(FakeLLM(LLMError("API 오류"))), {})
        self.done()
        self.assertEqual(self.hook(FakeLLM({"targets": []}), args={"command": "git status"}), {})
        self.done()
        self.assertEqual(self.pending(), [("git push", 1)])
        self.assertEqual(self.hook(FakeLLM({"targets": ["git push"]})), {})
        self.work.save_contracts("git push", [OPEN], action="다시 저장한 조건", revision=1)
        self.done()
        self.assertEqual(self.pending(), [("git push", 2)])

    def test_powershell_and_external_mcp_calls_are_checked_and_released(self):
        llm = FakeLLM({"targets": ["git push"]})
        self.status("마감")
        out = self.hook(llm, "PowerShell", {"command": "git push origin main"})
        self.assertEqual(out["permissionDecision"], "deny")
        # An external MCP tool saved under its name is picked by that name, without asking the model.
        self.status("모집 중")
        tool = "mcp__github__create_pull_request"
        self.work.save_contracts(tool, [OPEN], action="지원서 PR 열기")
        self.assertEqual(self.hook(llm, tool, {"title": "지원서"}), {})
        self.done(tool=tool, response={"content": []})
        self.assertEqual(self.pending(), [("git push", 1)])
        self.assertEqual(len(llm.prompts), 1)

    def test_a_call_the_model_picks_is_blocked_when_its_contract_breaks(self):
        llm = FakeLLM({"targets": ["git push"]})
        self.assertEqual(self.hook(llm), {})
        self.status("마감")
        out = self.hook(llm)
        self.assertEqual(out["permissionDecision"], "deny")
        self.assertIn("BLOCK", out["permissionDecisionReason"])
        self.assertIn("git -C repo push origin main", llm.prompts[-1])
        self.assertIn('"git push"', llm.prompts[-1])

    def test_a_call_that_does_not_perform_a_target_passes(self):
        self.status("마감")
        llm = FakeLLM({"targets": []})
        # Without the target's command words the call cannot perform it: the model is not asked.
        self.assertEqual(self.hook(llm, args={"command": "git status"}), {})
        self.assertEqual(self.hook(llm, args={"command": "ls -al"}), {})
        self.assertEqual(self.hook(llm, "mcp__calendar__create_event", {"title": "면접"}), {})
        self.assertEqual(llm.prompts, [])
        # With them, the model tells, once per call.
        for _ in range(2):
            self.assertEqual(self.hook(llm, args={"command": "echo 'git push는 내일'"}), {})
        self.assertEqual(len(llm.prompts), 1)

    def test_a_target_without_command_words_is_left_to_the_model(self):
        self.work.save_contracts("지원서 제출", [OPEN], action="제출")
        llm = FakeLLM({"targets": []})
        self.assertEqual(self.hook(llm, args={"command": "ls"}), {})
        self.assertIn('"지원서 제출"', llm.prompts[-1])
        self.assertNotIn('"git push"', llm.prompts[-1])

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

    def test_without_an_answer_every_contract_the_call_may_perform_is_checked(self):
        llm = FakeLLM(LLMError("API 오류"))
        self.assertEqual(self.hook(llm, args={"command": "git push --force"}), {})
        self.status("마감")
        self.assertEqual(self.hook(llm, args={"command": "git push --force"})["permissionDecision"], "deny")
        self.assertEqual(self.hook(None, args={"command": "bash -c 'git  push'"})["permissionDecision"], "deny")
        self.assertEqual(self.hook(llm, args={"command": "ls"}), {})

    def test_targets_are_settled_by_name_and_command_words(self):
        targets = ["git push", "gh pr create --base main", "./deploy.sh", "mcp__github__merge_pull_request",
                   "send_invite", "지원서 제출"]
        cases = [("Bash", {"command": "ls -al && git status"}, set(), ["지원서 제출"]),
                 ("Bash", {"command": "cd repo && GIT -C x push -f"}, set(), ["git push", "지원서 제출"]),
                 ("Bash", {"command": "gh pr create -B main"}, set(), ["gh pr create --base main", "지원서 제출"]),
                 ("Bash", {"command": "bash deploy.sh --prod"}, set(), ["./deploy.sh", "지원서 제출"]),
                 ("mcp__github__merge_pull_request", {"pull_number": 3}, {"mcp__github__merge_pull_request"},
                  ["지원서 제출"]),
                 ("mcp__calendar__send_invite", {"to": "a"}, {"send_invite"}, ["지원서 제출"]),
                 ("mcp__shell__run", {"command": "git push origin"}, set(), ["git push", "지원서 제출"])]
        for tool, args, picked, unsure in cases:
            self.assertEqual(match_targets({"tool": tool, "input": args}, targets), (picked, unsure), args)

    def test_save_hook_fills_the_session(self):
        tool = "mcp__plugin_peekit_peekit__peekit_save_contract"
        out = self.hook(None, tool, {"target": "gh pr create", "contracts": [OPEN]})
        self.assertEqual(out["updatedInput"]["session"], "s")


if __name__ == "__main__":
    unittest.main()
