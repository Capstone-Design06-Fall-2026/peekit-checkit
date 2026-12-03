"""Check the local application draft adapter and its packaged stdio server."""

import asyncio
import json
import os
import shutil
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from datetime import date, timedelta
from pathlib import Path
from unittest.mock import patch

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from fake_llm import FakeLLM, condition, planned_args, spec, text, watch
from peekit_checkit import Workspace, plugin_dir
from peekit_checkit.core import engine
from peekit_checkit.runtime.drafts import DraftWorkspace
from peekit_checkit.runtime.host import handle


ROOT = Path(__file__).resolve().parents[1]
POSTING = "공고.json"
MATERIALS = ["이력서.md", "경험.md"]
REQUEST = "공고.json 인턴 공고의 자기소개서 문항에 답을 써 줘. 이력서와 경험 정리를 근거로 하고, 마감 전에 모집 중일 때만."


def draft_rules(prompt):
    """What the internal model writes for a draft: the posting stays open, each answer keeps its question's
    limit, and the answers follow the question texts, the posting body and the applicant's materials."""
    answers = planned_args(prompt)
    return spec(conditions=[condition(POSTING, "/fields/status", "==", "모집 중", "모집 중이어야 함"),
                            condition(POSTING, "/fields/deadline", ">=", "$today", "마감 전이어야 함")],
                bindings=[text(q, POSTING, f"/fields/{q}_max_len") for q in answers],
                watches=[watch(POSTING, f"/fields/{q}", "문항") for q in answers]
                + [watch(POSTING, "/detail", "공고 본문")] + [watch(m) for m in MATERIALS])


class DraftTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / "project"
        self.root.mkdir()
        state_home = str(Path(temp.name) / "user-state")
        self.state_env = {"XDG_STATE_HOME": state_home, "LOCALAPPDATA": state_home}
        sandbox = patch.dict(os.environ, self.state_env)
        sandbox.start()
        self.addCleanup(sandbox.stop)
        source = json.loads((ROOT / "bench/everyday/tasks/intern_apply.json").read_text())
        self.job = next(item for item in source["collections"]["postings"]["items"] if item["id"] == "JP-047")
        self.job["fields"]["deadline"] = (date.today() + timedelta(days=8)).isoformat()
        self.write_job()
        self.materials = MATERIALS
        for name, item in zip(self.materials, source["collections"]["my_docs"]["items"]):
            (self.root / name).write_text(item["detail"], encoding="utf-8")
        self.llm = FakeLLM(draft_rules)
        self.workspace = DraftWorkspace(self.root, llm=self.llm)

    def write_job(self):
        (self.root / "공고.json").write_text(json.dumps(self.job, ensure_ascii=False), encoding="utf-8")

    def save(self, view, answers):
        return self.workspace.save("공고.json", self.materials, view["evidence"], view["revision"], answers, REQUEST)

    def test_save_preprocesses_what_the_draft_relies_on(self):
        saved = self.save(self.workspace.review("공고.json", self.materials), {"q1": "프로젝트 설명"})
        self.assertEqual((saved["revision"], saved["registered"]), (1, True))
        prompt = self.llm.prompts[-1]
        for item in (REQUEST, '"q1": "프로젝트 설명"', 'uri="공고.json"', 'uri="경험.md"'):
            self.assertIn(item, prompt)
        view = self.workspace.review("공고.json")
        with self.assertRaisesRegex(ValueError, "요청"):
            self.workspace.save("공고.json", self.materials, view["evidence"], 1, {"q2": "답"}, "")
        failing = DraftWorkspace(self.root, llm=FakeLLM(spec(watches=[watch("없는 파일.md")])))
        saved = failing.save("공고.json", self.materials, view["evidence"], 1, {"q2": "답"}, REQUEST)
        self.assertEqual((saved["revision"], saved["registered"]), (2, False))
        blocked = self.workspace.review("공고.json")
        self.assertEqual(blocked["verdict"], "BLOCK")
        self.assertTrue(blocked["reasons"][0].startswith("전처리 실패"))
        # A draft whose rules could not be written can be saved again.
        self.assertTrue(self.save(blocked, {"q2": "다시 쓴 답"})["registered"])
        self.assertEqual(self.workspace.review("공고.json")["verdict"], "KEEP")

    def test_hook_omits_posting_and_task_text(self):
        self.save(self.workspace.review("공고.json", self.materials), {"q1": "프로젝트 설명"})
        work = Workspace(self.root)
        work.set_enabled(True)
        status = "다음 달에 모집 일정을 안내할 예정"
        self.job["fields"]["status"] = status
        self.write_job()
        target, title, reason = "프로젝트 메모.md", "지원 경험 정리", "담당자 확인을 기다리는 항목"
        work.checkpoint(None, target, title, engine.invalid({}, [reason]))
        event = {"session_id": "two", "cwd": str(self.root)}
        prompt = handle(work, {**event, "hook_event_name": "UserPromptSubmit"})["hookSpecificOutput"]
        edit = handle(work, {**event, "hook_event_name": "PreToolUse", "tool_name": "Write",
                             "tool_input": {"file_path": target}, "tool_use_id": "edit"})["hookSpecificOutput"]
        self.assertIn("BLOCK 2", prompt["additionalContext"])
        self.assertEqual(edit["permissionDecision"], "deny")
        for message in (prompt["additionalContext"], edit["permissionDecisionReason"]):
            for item in (status, target, title, reason, "공고.json"):
                self.assertNotIn(item, message)

    def test_source_versions_and_question_limits(self):
        view = self.workspace.review("공고.json", self.materials, full=True)
        self.assertIsNone(view["verdict"])
        self.save(view, {"q2": "글" * 800})
        (self.root / "다른회사.md").write_text("unrelated")
        check = self.workspace.review("공고.json")
        self.assertEqual(check["verdict"], "KEEP")
        self.assertNotIn("source_text", check)
        self.assertNotIn("answers", check)
        self.job["fields"]["deadline"] = (date.today() + timedelta(days=10)).isoformat()
        self.write_job()
        check = self.workspace.review("공고.json")
        self.assertEqual(check["verdict"], "KEEP")  # A later deadline still meets the condition.
        self.assertEqual(set(check["changed_fields"]), {"deadline"})
        self.job["fields"]["q2_max_len"] = 700
        self.write_job()
        check = self.workspace.review("공고.json")
        self.assertEqual(check["verdict"], "REPLAN")
        self.assertIn("800", " ".join(check["reasons"]))
        with self.assertRaises(ValueError):
            self.save(check, {"q2": "글" * 701})
        self.save(check, {"q2": "글" * 700})
        self.assertEqual(self.workspace.review("공고.json")["verdict"], "KEEP")

    def test_stale_evidence_and_edited_experience(self):
        view = self.workspace.review("공고.json", self.materials, full=True)
        self.save(view, {"q1": "프로젝트 설명"})
        read = self.workspace.review("공고.json")
        (self.root / "경험.md").write_text("수정한 프로젝트 기록")
        with self.assertRaises(ValueError):
            self.save(read, {"q2": "이전 기록에 근거한 답변"})
        changed = self.workspace.review("공고.json")
        self.assertEqual(changed["changed_sources"], ["경험.md"])
        with self.assertRaises(ValueError):
            self.save(changed, {"q2": "새 답변"})
        self.save(changed, {"q1": "수정한 프로젝트 설명", "q2": "새 답변"})
        self.job["fields"]["q1"] = "다른 문항"
        self.write_job()
        check = self.workspace.review("공고.json")
        self.assertEqual(check["verdict"], "REPLAN")
        with self.assertRaises(ValueError):
            self.save(check, {})

    def test_partial_read_and_removed_question(self):
        first = self.workspace.review("공고.json", self.materials, full=True)
        self.save(first, {"q1": "팀 프로젝트", "q2": "어제 쓴 답변"})
        picked = self.workspace.review("공고.json", question_ids=["q2"], read_materials=["경험.md"])
        self.assertEqual(set(picked["questions"]), {"q2"})
        self.assertEqual(picked["questions"]["q2"]["answer"], "어제 쓴 답변")
        self.assertEqual(set(picked["source_text"]), {"경험.md"})
        self.assertNotIn("form", picked)
        with self.assertRaises(ValueError):
            self.workspace.review("공고.json", read_materials=["다른회사.md"])
        original = self.job["fields"].pop("q2")
        self.write_job()
        self.save(self.workspace.review("공고.json"), {"q1": "팀 프로젝트에서 맡은 일"})
        reopened = self.workspace.review("공고.json", full=True)
        self.assertEqual(reopened["removed_answers"], {"q2": "어제 쓴 답변"})
        self.assertNotIn("q2", reopened["answers"])
        self.job["fields"]["q2"] = original
        self.write_job()
        with self.assertRaises(ValueError):
            self.save(self.workspace.review("공고.json"), {})

    def test_missing_invalid_and_closed_sources(self):
        view = self.workspace.review("공고.json", self.materials, full=True)
        self.save(view, {"q1": "답"})
        registration = self.workspace.saved("공고.json")["registration"]
        late = date.fromisoformat(self.job["fields"]["deadline"]) + timedelta(days=1)
        self.assertEqual(engine.check(registration, self.workspace.registry, today=late.isoformat())["verdict"], "BLOCK")
        self.job["fields"]["status"] = "모집 마감"
        self.write_job()
        check = self.workspace.review("공고.json")
        self.assertEqual(check["verdict"], "BLOCK")
        with self.assertRaises(ValueError):
            self.save(check, {"q1": "closed"})
        (self.root / "공고.json").write_text("{")
        self.assertEqual(self.workspace.review("공고.json")["verdict"], "BLOCK")
        self.write_job()
        (self.root / "경험.md").unlink()
        self.assertEqual(self.workspace.review("공고.json")["verdict"], "BLOCK")
        with self.assertRaises(ValueError):
            self.workspace.review("../공고.json")

    def test_independent_companies_retries_and_concurrent_edit(self):
        view = self.workspace.review("공고.json", self.materials, full=True)
        first = self.save(view, {"q1": "초안"})
        self.assertEqual(self.save(view, {"q1": "초안"}), {"posting": first["posting"], "revision": first["revision"]})
        self.job["id"] = "JP-002"
        (self.root / "다른공고.json").write_text(json.dumps(self.job))
        second = self.workspace.review("다른공고.json", self.materials, full=True)
        rules = lambda prompt: json.loads(json.dumps(draft_rules(prompt)).replace(POSTING, "다른공고.json"))
        other = DraftWorkspace(self.root, llm=FakeLLM(rules))
        other.save("다른공고.json", self.materials, second["evidence"], 0, {"q1": "다른 회사 답변"}, REQUEST)
        view = self.workspace.review("공고.json")
        with ThreadPoolExecutor(2) as pool:
            futures = [pool.submit(self.save, view, {"q2": x}) for x in ["첫 수정", "다른 수정"]]
        self.assertEqual(sum(f.exception() is None for f in futures), 1)
        self.assertEqual(sum(isinstance(f.exception(), ValueError) for f in futures), 1)
        restored = DraftWorkspace(self.root)
        self.assertEqual(len(restored.list()), 2)
        self.assertEqual(restored.saved("공고.json")["revision"], 2)
        self.assertEqual(restored.saved("다른공고.json")["answers"], {"q1": "다른 회사 답변"})

    def test_draft_and_ordinary_edit_share_the_resume_list(self):
        self.save(self.workspace.review("공고.json", self.materials), {"q2": "글" * 800})
        work = Workspace(self.root)
        name = self.materials[0]
        work.observe("s", name, (self.root / name).read_text(encoding="utf-8"))
        work.save_plan(FakeLLM(spec(watches=[watch(name)])), session="s", target="README.md", action="소개 문장 수정",
                       sources=[name], request="이력서를 보고 README 소개 문장을 고쳐 줘.")
        self.job["fields"]["q2_max_len"] = 700
        self.write_job()
        results = {r["target"]: r for r in work.resume(adapters=(self.workspace,))}
        self.assertEqual(results["README.md"]["verdict"], "KEEP")
        self.assertEqual(results["공고.json"]["verdict"], "REPLAN")
        self.assertEqual(results["공고.json"]["over_limit"], {"q2": {"chars": 800, "limit": 700}})
        self.assertNotIn("글" * 800, json.dumps(results, ensure_ascii=False))

    def test_plugin_stdio_and_restart(self):
        plugin = plugin_dir()
        manifest = json.loads((plugin / ".claude-plugin/plugin.json").read_text())["mcpServers"]["peekit"]
        command = manifest["command"]
        if command == "python3" and shutil.which("python3") is None:
            command = sys.executable
        # No credentials reach the server (its home is the temporary folder): every save's preprocessing fails,
        # and a draft without rules must block rather than pass.
        home = str(self.root.parent)
        env = {"PEEKIT_PYTHON": sys.executable, "PATH": os.environ.get("PATH", ""), "HOME": home,
               "USERPROFILE": home, **self.state_env,
               **{k: os.environ[k] for k in ("SYSTEMROOT",) if k in os.environ}}
        params = StdioServerParameters(command=command,
                                       args=[x.replace("${CLAUDE_PLUGIN_ROOT}", str(plugin)) for x in manifest["args"]],
                                       cwd=self.root, env=env)

        @asynccontextmanager
        async def session():
            async with stdio_client(params) as (reader, writer), ClientSession(reader, writer) as client:
                await client.initialize()
                yield client

        async def call(client, name, args):
            result = await client.call_tool(name, args)
            self.assertFalse(result.is_error, result.content)
            return json.loads(result.content[0].text)

        async def exercise():
            async with session() as client:
                status = await call(client, "peekit_status", {})
                self.assertEqual((status["contract"], status["mode"], status["practice"]), (1, "off", False))
                off = await client.call_tool("peekit_list_drafts", {})
                self.assertTrue(off.is_error)
                self.assertIn("사용하기", off.content[0].text)
                await call(client, "peekit_set_mode", {"on": True})
                view = await call(client, "peekit_open_draft", {"posting": "공고.json", "materials": self.materials})
                self.assertEqual(set(view["source_text"]), set(self.materials))
                saved = await call(client, "peekit_save_draft", {"posting": view["posting"], "materials": self.materials,
                                   "evidence": view["evidence"], "revision": 0, "answers": {"q2": "글" * 800},
                                   "request": REQUEST})
                self.assertEqual((saved["revision"], saved["registered"]), (1, False))
                self.assertIn("내부 LLM 호출 실패", saved["errors"][0])
            self.job["fields"]["q2_max_len"] = 700
            self.write_job()
            async with session() as client:
                await call(client, "peekit_set_mode", {"on": True})
                status = await call(client, "peekit_action", {"id": "check"})
                self.assertEqual(status["verdict"]["code"], "BLOCK")
                details = await call(client, "peekit_status", {"include_pending": True})
                self.assertEqual((details["total"], details["pending"][0]["target"]), (1, "공고.json"))
                self.assertNotIn("글" * 800, json.dumps(details, ensure_ascii=False))
                self.assertIsNone(status["savings"]["tokens"])
                self.assertEqual(status, await call(client, "peekit_status", {}))
                checked = await call(client, "peekit_check", {"posting": "공고.json"})
                self.assertEqual(checked["changed_fields"], {"q2_max_len": 700})
                self.assertEqual(checked["over_limit"], {"q2": {"chars": 800, "limit": 700}})
                self.assertNotIn("answers", checked)
                self.assertNotIn("source_text", checked)
                picked = await call(client, "peekit_open_draft", {"posting": "공고.json", "question_ids": ["q2"]})
                self.assertEqual(picked["questions"], {"q2": {"prompt": self.job["fields"]["q2"],
                                 "answer": "글" * 800, "max_len": 700}})
                self.assertEqual(picked["source_text"], {})
                self.assertNotIn("form", picked)
                saved = await call(client, "peekit_save_draft", {"posting": "공고.json", "materials": self.materials,
                                   "evidence": picked["evidence"], "revision": picked["revision"],
                                   "answers": {"q2": "글" * 700}, "request": REQUEST})
                self.assertEqual((saved["revision"], saved["registered"]), (2, False))
                self.assertEqual((await call(client, "peekit_check", {"posting": "공고.json"}))["verdict"], "BLOCK")
        asyncio.run(exercise())
