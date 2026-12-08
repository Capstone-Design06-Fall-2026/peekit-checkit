"""바탕화면 피킷의 브리지 위치, 옛 폴더에서 옮겨 오기, 버전 교체 판단, 판정 알림 판단, 닫기 메뉴, 짝 고르기, 부탁, 시작 순서."""

import importlib.machinery
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

SCRIPT = Path(__file__).resolve().parent.parent / "desktop" / "peekit_pet.pyw"


def load():
    loader = importlib.machinery.SourceFileLoader("peekit_pet", str(SCRIPT))
    spec = importlib.util.spec_from_loader("peekit_pet", loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


pet = load()


class BridgeTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.tmp = Path(temp.name)

    def test_bridge_is_in_the_windows_user_state_folder_whatever_the_version(self):
        with patch.dict(os.environ, {"LOCALAPPDATA": str(self.tmp)}):
            self.assertEqual(load().BRIDGE, self.tmp / "peekit" / "desktop")
        with patch.dict(os.environ, {"LOCALAPPDATA": "relative"}):
            self.assertEqual(load().windows_state_home(), Path.home() / "AppData" / "Local")

    def install(self, version, files=None, age=0.0):
        """A plugin version's install folder, with its legacy bridge if files are given."""
        root = self.tmp / "cache" / "peekit" / version
        (root / "desktop").mkdir(parents=True)
        (root / ".claude-plugin").mkdir()
        (root / ".claude-plugin" / "plugin.json").write_text(json.dumps({"version": version}), encoding="utf-8")
        if files is not None:
            legacy = root / ".peekit-desktop"
            legacy.mkdir()
            for name, data in files.items():
                (legacy / name).write_text(json.dumps(data), encoding="utf-8")
                stamp = time.time() - age
                os.utime(legacy / name, (stamp, stamp))
        return root

    def test_migrates_newest_position_and_off_once_and_never_over_new_values(self):
        self.install("0.3.1", {"pet_pos.json": {"x": 1, "y": 1}, "pet_off.json": {"off": True}}, age=100)
        self.install("0.4.0", {"pet_pos.json": {"x": 2, "y": 2}})
        new = self.install("0.5.0")
        legacy = pet.legacy_bridges(new / "desktop")
        self.assertEqual(len(legacy), 2)
        bridge = self.tmp / "state" / "peekit" / "desktop"
        pet.migrate(bridge, legacy)
        self.assertEqual(json.loads((bridge / "pet_pos.json").read_text(encoding="utf-8")), {"x": 2, "y": 2})
        self.assertEqual(json.loads((bridge / "pet_off.json").read_text(encoding="utf-8")), {"off": True})
        self.assertTrue((bridge / "migrated.json").exists())
        # Once migrated, later changes in the new folder are never replaced.
        (bridge / "pet_pos.json").write_text(json.dumps({"x": 9, "y": 9}), encoding="utf-8")
        (bridge / "pet_off.json").unlink()
        pet.migrate(bridge, legacy)
        self.assertEqual(json.loads((bridge / "pet_pos.json").read_text(encoding="utf-8")), {"x": 9, "y": 9})
        self.assertFalse((bridge / "pet_off.json").exists())

    def test_existing_values_in_the_new_folder_are_kept(self):
        self.install("0.4.0", {"pet_pos.json": {"x": 2, "y": 2}})
        new = self.install("0.5.0")
        bridge = self.tmp / "bridge"
        bridge.mkdir()
        (bridge / "pet_pos.json").write_text(json.dumps({"x": 5, "y": 5}), encoding="utf-8")
        pet.migrate(bridge, pet.legacy_bridges(new / "desktop"))
        self.assertEqual(json.loads((bridge / "pet_pos.json").read_text(encoding="utf-8")), {"x": 5, "y": 5})

    def test_only_fresh_legacy_pets_are_ended(self):
        now = pet.now_ms()
        self.install("0.3.1", {"pet.json": {"at": now - 60000, "pid": 11}})
        self.install("0.4.0", {"pet.json": {"at": now - 1000, "pid": 22}})
        new = self.install("0.5.0")
        self.assertEqual(pet.legacy_pids(pet.legacy_bridges(new / "desktop"), now), [(22, now - 1000)])

    @unittest.skipUnless(sys.platform == "win32", "Windows process times")
    def test_a_legacy_pid_reused_by_a_later_process_is_not_ended(self):
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
        self.addCleanup(child.kill)
        time.sleep(0.5)
        # The heartbeat was written before this process started: the number now belongs to someone else.
        self.assertFalse(pet.end_pet(child.pid, pet.now_ms() - 60000))
        self.assertIsNone(child.poll())
        self.assertTrue(pet.end_pet(child.pid, pet.now_ms()))
        child.wait(10)

    def test_no_lock_handle_means_no_second_pet(self):
        class Kernel:
            def __init__(self):
                self.CreateMutexW = lambda *a: 0
                self.CloseHandle = lambda *a: 1

        with patch.object(pet.sys, "platform", "win32"), \
                patch.object(pet.ctypes, "WinDLL", lambda *a, **k: Kernel(), create=True), \
                patch.object(pet.ctypes, "get_last_error", lambda: 0, create=True):
            self.assertFalse(pet.single_instance())

    def test_version_of_this_script_and_replacement_only_for_a_higher_version(self):
        new = self.install("0.5.0")
        self.assertEqual(pet.pet_version(new), "0.5.0")
        self.assertTrue(pet.is_newer("0.6.0", "0.5.0"))
        self.assertTrue(pet.is_newer("0.5.10", "0.5.9"))
        self.assertFalse(pet.is_newer("0.5.0", "0.5.0"))
        self.assertFalse(pet.is_newer("0.4.0", "0.5.0"))
        self.assertFalse(pet.is_newer("", "0.5.0"))

    def test_atomic_write_leaves_no_temporary_file(self):
        target = self.tmp / "pet.json"
        self.assertTrue(pet.write_file(target, '{"a": 1}'))
        self.assertTrue(pet.write_file(target, '{"a": 2}'))
        self.assertEqual(json.loads(target.read_text(encoding="utf-8")), {"a": 2})
        self.assertEqual([p.name for p in self.tmp.iterdir()], ["pet.json"])

    def test_a_refused_rename_is_tried_again_and_then_reported(self):
        target = self.tmp / "pet.json"
        real = os.replace
        refusals = [PermissionError("in use")] * 2

        def replace(a, b):
            if refusals:
                raise refusals.pop()
            real(a, b)

        with patch.object(pet.os, "replace", replace), patch.object(pet.time, "sleep", lambda s: None):
            self.assertTrue(pet.write_file(target, '{"a": 1}'))
            refusals[:] = [PermissionError("in use")] * 10
            self.assertFalse(pet.write_file(target, '{"a": 2}'))
        self.assertEqual(json.loads(target.read_text(encoding="utf-8")), {"a": 1})
        self.assertEqual([p.name for p in self.tmp.iterdir()], ["pet.json"])


class AnnounceTest(unittest.TestCase):
    def test_same_verdict_after_a_gap_or_a_new_pair_is_not_announced_again(self):
        by_desk = {}
        said, last = pet.verdict_news("", by_desk, "a", "BLOCK:멈춤:x", True, False)
        self.assertTrue(said)
        # The plugin went quiet for a while: nothing read then is a verdict.
        said, last = pet.verdict_news(last, by_desk, "", "", False, False)
        self.assertEqual((said, last), (False, "BLOCK:멈춤:x"))
        # Back, or another window took over showing the same verdict.
        said, last = pet.verdict_news(last, by_desk, "b", "BLOCK:멈춤:x", True, False)
        self.assertFalse(said)
        said, last = pet.verdict_news(last, by_desk, "b", "REFRESH:바뀜:y", True, False)
        self.assertTrue(said)

    def test_switching_between_two_windows_does_not_repeat_their_verdicts(self):
        by_desk = {}
        said, last = pet.verdict_news("", by_desk, "a", "BLOCK:멈춤:x", True, False)
        self.assertTrue(said)
        said, last = pet.verdict_news(last, by_desk, "b", "KEEP:그대로:y", True, False)
        self.assertTrue(said)
        for desk, key in (("a", "BLOCK:멈춤:x"), ("b", "KEEP:그대로:y"), ("a", "BLOCK:멈춤:x")):
            said, last = pet.verdict_news(last, by_desk, desk, key, True, False)
            self.assertFalse(said)

    def test_the_target_line_is_part_of_a_verdict(self):
        v = {"code": "BLOCK", "title": "멈춤"}
        self.assertNotEqual(pet.verdict_key(v, "README.md · 고침"), pet.verdict_key(v, "app.py · 고침"))
        self.assertEqual(pet.verdict_key(None, "x"), "")

    def test_a_cleared_verdict_that_comes_back_is_new(self):
        by_desk = {"a": "BLOCK:멈춤:x"}
        _, last = pet.verdict_news("BLOCK:멈춤:x", by_desk, "a", "", True, False)
        said, _ = pet.verdict_news(last, by_desk, "a", "BLOCK:멈춤:x", True, False)
        self.assertTrue(said)

    def test_quiet_remembers_without_announcing(self):
        said, last = pet.verdict_news("", {}, "a", "BLOCK:멈춤:x", True, True)
        self.assertEqual((said, last), (False, "BLOCK:멈춤:x"))


class PairTest(unittest.TestCase):
    """The pet picks one window among the plugin windows; requests go to that window only."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.bridge = Path(temp.name)

    def window(self, desk, at, active, **extra):
        (self.bridge / f"win.{desk}.json").write_text(json.dumps({"desk": desk, "at": at, "active": active, **extra}),
                                                      encoding="utf-8")

    def test_only_fresh_windows_count_and_old_files_are_swept(self):
        now = pet.now_ms()
        self.window("a", now - 1000, 5)
        self.window("b", now - 7000, 9)  # quiet for more than 6 seconds
        self.window("c", 0, 9)  # let go
        self.window("d", now - 1000, 1)
        old = self.bridge / "win.d.json"
        stamp = time.time() - 6 * 60
        os.utime(old, (stamp, stamp))
        self.assertEqual(sorted(pet.live_windows(self.bridge, now)), ["a", "d"])
        self.assertEqual(sorted(pet.live_windows(self.bridge, now, sweep=True)), ["a"])
        self.assertFalse(old.exists())

    def test_owner_changes_only_for_a_more_recently_used_window(self):
        a, b = {"active": 10}, {"active": 10}
        self.assertEqual(pet.pick_owner({}, "a"), None)
        self.assertEqual(pet.pick_owner({"a": a, "b": b}, None), "b")  # tie: by window id
        self.assertEqual(pet.pick_owner({"a": a, "b": b}, "a"), "a")  # a reloaded window does not steal it
        self.assertEqual(pet.pick_owner({"a": a, "b": {"active": 11}}, "a"), "b")
        self.assertEqual(pet.pick_owner({"b": b}, "a"), "b")  # the owner went away

    def test_request_goes_to_the_first_owner_once_and_is_dropped_when_handled_or_old(self):
        now = pet.now_ms()
        req = {"id": "r1", "action": "use", "owner": None, "at": now}
        self.assertEqual(pet.request_next(req, None, {}, now), ("keep", req))
        step, req = pet.request_next(req, "a", {"a": {}}, now)
        self.assertEqual((step, req["owner"]), ("write", "a"))
        # Filled in once: a later owner does not take it over.
        self.assertEqual(pet.request_next(req, "b", {"a": {}, "b": {}}, now), ("keep", req))
        self.assertEqual(pet.request_next(req, "a", {"a": {"handled": "r1"}}, now), ("drop", None))
        self.assertEqual(pet.request_next(req, "a", {"a": {}}, now + 120000), ("drop", None))
        self.assertEqual(pet.request_next(None, "a", {}, now), ("keep", None))


class CloseTest(unittest.TestCase):
    """The right-click menu: closing once leaves the off setting alone; turning auto-launch off writes it."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.bridge = Path(temp.name)
        patcher = patch.object(pet, "BRIDGE", self.bridge)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.closed = []
        self.fake = type("FakePet", (), {})()
        self.fake.root = type("Root", (), {"destroy": lambda _: self.closed.append(True)})()
        self.fake.write = lambda name, data: pet.Pet.write(self.fake, name, data)
        self.fake.pet_info = lambda: pet.Pet.pet_info(self.fake)
        self.fake.end_candidate = lambda: pet.Pet.end_candidate(self.fake)
        self.fake.version = "0.5.0"
        self.fake.owner = "a"
        self.fake.candidate = None

    def test_close_once_keeps_auto_launch(self):
        pet.Pet.close_once(self.fake)
        self.assertEqual(self.closed, [True])
        self.assertFalse((self.bridge / "pet_off.json").exists())
        # The closed mark tells sessions already open not to launch it again.
        self.assertTrue(json.loads((self.bridge / "pet.json").read_text(encoding="utf-8"))["closed"])

    def test_do_not_launch_automatically_writes_the_off_setting(self):
        pet.Pet.quit(self.fake)
        self.assertEqual(self.closed, [True])
        self.assertTrue(json.loads((self.bridge / "pet_off.json").read_text(encoding="utf-8"))["off"])

    def test_a_close_that_cannot_be_written_does_not_close(self):
        with patch.object(pet, "write_file", lambda *a, **k: False):
            pet.Pet.close_once(self.fake)
            pet.Pet.quit(self.fake)
        self.assertEqual(self.closed, [])

    def test_closing_during_a_replacement_ends_the_new_pet(self):
        ended = []
        self.fake.candidate = type("Proc", (), {"poll": lambda _: None, "terminate": lambda _: ended.append(True)})()
        pet.Pet.close_once(self.fake)
        self.assertEqual((ended, self.closed), ([True], [True]))


class ReplaceTest(unittest.TestCase):
    """A newer plugin's pet takes over only after it answers; without an answer the old pet stays."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.bridge = Path(temp.name)
        patcher = patch.object(pet, "BRIDGE", self.bridge)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.script = self.bridge / "new_pet.pyw"
        self.script.write_text("", encoding="utf-8")
        self.closed = []
        self.spawned = []
        self.terminated = []

        def fake_spawn(args):
            self.spawned.append(args)
            return type("Proc", (), {"poll": lambda _: None, "terminate": lambda _: self.terminated.append(True)})()

        spawn = patch.object(pet, "spawn_detached", fake_spawn)
        spawn.start()
        self.addCleanup(spawn.stop)
        self.fake = type("FakePet", (), {})()
        self.fake.root = type("Root", (), {"destroy": lambda _: self.closed.append(True)})()
        self.fake.version = "0.5.0"
        self.fake.tried_versions = set()
        self.fake.replacing = ""
        self.fake.replace_until = 0.0
        self.fake.candidate = None
        self.fake.end_candidate = lambda: pet.Pet.end_candidate(self.fake)
        self.fake.online = lambda: True
        self.fake.state = {"plugin": {"version": "0.6.0", "script": str(self.script)}}

    def test_replace_waits_for_the_new_pets_answer(self):
        pet.Pet.maybe_replace(self.fake)
        self.assertEqual(self.spawned[0][-2:], ["--replace", str(os.getpid())])
        self.assertEqual(self.closed, [])
        pet.Pet.check_replace(self.fake)
        self.assertEqual(self.closed, [])
        pet.write_file(self.bridge / "replacing.json",
                       json.dumps({"pid": 99, "for": os.getpid(), "at": pet.now_ms()}))
        pet.Pet.check_replace(self.fake)
        self.assertEqual(self.closed, [True])

    def test_no_answer_leaves_the_old_pet_and_that_version_is_not_tried_again(self):
        pet.Pet.maybe_replace(self.fake)
        pet.write_file(self.bridge / "replacing.json", json.dumps({"pid": 99, "for": 1, "at": pet.now_ms()}))
        self.fake.replace_until = time.time() - 1
        pet.Pet.check_replace(self.fake)
        self.assertEqual((self.closed, self.fake.replace_until), ([], 0.0))
        self.assertEqual(self.terminated, [True])
        pet.Pet.maybe_replace(self.fake)
        self.assertEqual(len(self.spawned), 1)
        self.assertIsNone(self.fake.candidate)

    def test_follow_request_retries_after_write_failure(self):
        writes = []
        fake = type("FakePet", (), {})()
        fake.request = {"id": "r1", "action": "use", "owner": None, "at": 1000}
        fake.owner = "a"
        fake.windows = {"a": {"desk": "a", "at": 1000, "active": 10}}
        fake.write = lambda name, data: writes.append(data) or (len(writes) >= 2)
        pet.Pet.follow_request(fake, 1500)
        self.assertIsNone(fake.request["owner"])  # write failed, so memory stays unchanged for retry
        pet.Pet.follow_request(fake, 2000)
        self.assertEqual(fake.request["owner"], "a")
        self.assertEqual(len(writes), 2)

    def test_answer_helpers(self):
        self.assertEqual(pet.replace_arg(["--replace", "42"]), 42)
        self.assertEqual(pet.replace_arg(["--replace"]), 0)
        self.assertEqual(pet.replace_arg([]), 0)
        now = pet.now_ms()
        self.assertTrue(pet.replace_acked({"for": 7, "at": now}, 7, now))
        self.assertFalse(pet.replace_acked({"for": 7, "at": now - 11000}, 7, now))
        self.assertFalse(pet.replace_acked({"for": 8, "at": now}, 7, now))
        self.assertFalse(pet.replace_acked(None, 7, now))


class StartTest(unittest.TestCase):
    """main(): the order of ending legacy pets, the replacement answer, the single-instance lock, migration and --auto."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.bridge = Path(temp.name)
        self.steps = []
        steps = self.steps
        bridge = self.bridge

        class FakePet:
            def __init__(self):
                steps.append("window")
                self.root = type("Root", (), {"destroy": lambda _: steps.append("destroy")})()

            def start(self):
                steps.append("show")

            def run(self):
                steps.append("run")

        real_write = pet.write_file

        def write_file(path, text, tries=10):
            if path.name == "replacing.json":
                steps.append("answer")
            return real_write(path, text, tries)

        def migrate(*_):
            steps.append("migrate")
            if getattr(self, "migrated_off", False):
                real_write(bridge / "pet_off.json", json.dumps({"off": True}))

        for name, value in (("BRIDGE", bridge), ("Pet", FakePet), ("write_file", write_file), ("migrate", migrate),
                            ("setup_log", lambda: None), ("dpi_aware", lambda: None), ("load_font", lambda: None),
                            ("legacy_bridges", lambda: []),
                            ("single_instance", lambda wait=0: steps.append(f"lock{wait}") or True)):
            patcher = patch.object(pet, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def run_main(self, *argv):
        with patch.object(pet.sys, "argv", ["peekit_pet.pyw", *argv]):
            pet.main()

    def test_plain_start_takes_the_lock_before_migrating(self):
        self.run_main()
        self.assertEqual(self.steps, ["lock0", "migrate", "window", "show", "run"])

    def test_automatic_launch_ends_after_migrating_a_turned_off_setting(self):
        self.migrated_off = True
        self.run_main("--auto")
        self.assertEqual(self.steps, ["lock0", "migrate"])
        self.steps.clear()
        self.run_main()  # A person launching it is not stopped by the setting.
        self.assertEqual(self.steps, ["lock0", "migrate", "window", "show", "run"])

    def test_replacement_answers_only_after_its_hidden_window_exists_and_shows_after_the_lock(self):
        self.run_main("--replace", "42")
        self.assertEqual(self.steps, ["window", "answer", f"lock{pet.REPLACE_WAIT_S}", "migrate", "show", "run"])
        answer = json.loads((self.bridge / "replacing.json").read_text(encoding="utf-8"))
        self.assertEqual((answer["for"], answer["pid"]), (42, os.getpid()))

    def test_replacement_without_a_window_does_not_answer(self):
        def broken():
            raise RuntimeError("no display")

        with patch.object(pet, "Pet", broken):
            self.run_main("--replace", "42")
        self.assertEqual(self.steps, [])
        self.assertFalse((self.bridge / "replacing.json").exists())

    def test_replacement_that_never_gets_the_lock_closes_its_hidden_window(self):
        with patch.object(pet, "single_instance", lambda wait=0: False):
            self.run_main("--replace", "42")
        self.assertEqual(self.steps, ["window", "answer", "destroy"])


if __name__ == "__main__":
    unittest.main()
