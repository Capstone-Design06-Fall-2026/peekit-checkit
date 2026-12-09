"""바탕화면 피킷 단위 시험: 인자 해석, 감시 객체(시계 주입), Windows·WSL 감시, 이름표, 위치, 닫기, 교체, 이전 피킷 정리, 남은 파일 정리, 시작 순서."""

import hashlib
import importlib.machinery
import importlib.util
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

SCRIPT =Path(__file__).resolve().parent.parent / "desktop" / "peekit_pet.pyw"


def load():
    loader = importlib.machinery.SourceFileLoader("peekit_pet", str(SCRIPT))
    spec = importlib.util.spec_from_loader("peekit_pet", loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


pet = load()


class FakeClock:
    def __init__(self, start: float = 100.0):
        self.t = start

    def __call__(self) -> float:
        return self.t

    def advance(self, seconds: float) -> None:
        self.t += seconds


class ArgsTest(unittest.TestCase):
    """T005: CLI 인자 해석과 --owner 검증."""

    def test_parses_all_supported_flags(self):
        a = pet.parse_args([
            "--owner", "ab12cd34",
            "--owner-pid", "4242",
            "--owner-wsl", "Ubuntu-22.04:900:123456",
            "--auto",
            "--pos", "120,340",
            "--replace", "777",
        ])
        self.assertEqual(a.owner, "ab12cd34")
        self.assertEqual(a.owner_pid, 4242)
        self.assertEqual(a.owner_wsl, ("Ubuntu-22.04", 900, "123456"))
        self.assertTrue(a.auto)
        self.assertEqual(a.pos, (120, 340))
        self.assertEqual(a.replace, 777)
        self.assertFalse(a.cleanup)

    def test_parses_cleanup_and_handles_invalid_values(self):
        a = pet.parse_args(["--cleanup", "--owner-pid", "nope", "--pos", "bad", "--replace", "-1", "--owner-wsl", "bad"])
        self.assertTrue(a.cleanup)
        self.assertEqual(a.owner_pid, 0)
        self.assertIsNone(a.pos)
        self.assertEqual(a.replace, 0)
        self.assertIsNone(a.owner_wsl)

    def test_valid_owner_requires_8_lowercase_alphanumeric(self):
        self.assertTrue(pet.valid_owner("a1b2c3d4"))
        for bad in ("", "short", "toolong12", "Ab12cd34", "ab12_d34", "../12345"):
            self.assertFalse(pet.valid_owner(bad), bad)


class LeaseMonitorTest(unittest.TestCase):
    """T011, T024: 감시 객체(시계 주입)와 절전 유예, 만료 한도."""

    def test_end_true_is_confirmed_exit(self):
        clock = FakeClock()
        state = {"v": {"seq": 1}}
        m = pet.LeaseMonitor(lambda: state["v"], clock)
        self.assertEqual(m.step("NONE"), "ok")  # baseline seq=1
        state["v"] = {"seq": 2, "end": True}
        self.assertEqual(m.step("NONE"), "confirmed")

    def test_missing_twice_in_a_row_is_confirmed_once_is_ignored(self):
        clock = FakeClock()
        seq = iter([{"seq": 1}, "missing", {"seq": 2}, "missing", "missing"])
        m = pet.LeaseMonitor(lambda: next(seq), clock)
        self.assertEqual(m.step("NONE"), "ok")
        self.assertEqual(m.step("NONE"), "ok")  # missing once -> ignore
        self.assertEqual(m.step("NONE"), "new_beat")  # resets missing
        self.assertEqual(m.step("NONE"), "ok")  # missing=1
        self.assertEqual(m.step("NONE"), "confirmed")  # missing=2

    def test_four_sharing_violations_do_not_exit(self):
        clock = FakeClock()
        responses = [{"seq": 1}, {"seq": 2}, "error", "error", "error", "error", {"seq": 3}]
        idx = {"i": 0}

        def reader():
            v = responses[idx["i"]]
            idx["i"] += 1
            return v

        m = pet.LeaseMonitor(reader, clock)
        self.assertEqual(m.step("NONE"), "ok")
        clock.advance(0.5)
        self.assertEqual(m.step("NONE"), "new_beat")
        for _ in range(4):
            clock.advance(0.5)
            self.assertEqual(m.step("NONE"), "ok")
        clock.advance(0.5)
        self.assertEqual(m.step("NONE"), "ok")  # seq=3 seen at 2.5s < 3.0s

    def test_initial_seq_is_baseline_dead_owner_never_shows_and_expires_in_3s(self):
        clock = FakeClock()
        m = pet.LeaseMonitor(lambda: {"seq": 42}, clock)
        for _ in range(11):
            self.assertEqual(m.step("NONE"), "ok")
            self.assertFalse(m.started_seen)
            clock.advance(0.25)
        clock.advance(0.25)  # total 3.0s
        self.assertEqual(m.step("NONE"), "expired")
        self.assertFalse(m.started_seen)

    def test_no_watch_expires_after_3s_without_seq_change(self):
        clock = FakeClock()
        cur = {"v": {"seq": 1}}
        m = pet.LeaseMonitor(lambda: cur["v"], clock)
        self.assertEqual(m.step("NONE"), "ok")
        clock.advance(0.5)
        cur["v"] = {"seq": 2}
        self.assertEqual(m.step("NONE"), "new_beat")
        for _ in range(11):
            clock.advance(0.25)
            self.assertEqual(m.step("NONE"), "ok")
        clock.advance(0.25)  # 3.0s since seq=2
        self.assertEqual(m.step("NONE"), "expired")

    def test_sleep_forgiveness_happens_once_per_seq(self):
        clock = FakeClock()
        cur = {"v": {"seq": 1}}
        m = pet.LeaseMonitor(lambda: cur["v"], clock)
        m.step("NONE")
        cur["v"] = {"seq": 2}
        clock.advance(0.5)
        self.assertEqual(m.step("NONE"), "new_beat")
        # First stall (>1.5s, e.g. system sleep 10s): forgiven once for seq=2
        clock.advance(10.0)
        self.assertEqual(m.step("NONE"), "ok")
        # Second stall (>1.5s, e.g. 3.1s) on the SAME seq=2: NOT forgiven again -> expired
        clock.advance(3.1)
        self.assertEqual(m.step("NONE"), "expired")

    def test_watching_survives_10s_stall_and_expires_at_60s(self):
        clock = FakeClock()
        cur = {"v": {"seq": 1}}
        m = pet.LeaseMonitor(lambda: cur["v"], clock)
        m.step("NONE")
        cur["v"] = {"seq": 2}
        clock.advance(0.5)
        self.assertEqual(m.step("NONE"), "new_beat")
        for _ in range(40):  # 10 seconds
            clock.advance(0.25)
            self.assertEqual(m.step("WATCHING"), "ok")
        for _ in range(199):  # up to 59.75s
            clock.advance(0.25)
            self.assertEqual(m.step("WATCHING"), "ok")
        clock.advance(0.25)  # 60.0s
        self.assertEqual(m.step("WATCHING"), "expired")


class WatcherTest(unittest.TestCase):
    """T012, T024: /proc/stat 파싱, WSL 감시 셸과 RECHECK, Windows 프로세스 감시."""

    def test_parse_proc_stat_start_with_spaces_and_parens_in_comm(self):
        # fields 3..22: 19 placeholders then starttime=987654
        rest = " ".join(["S"] + [str(i) for i in range(4, 22)] + ["987654", "0", "0"])
        self.assertEqual(pet.parse_proc_stat_start(f"4321 (my (weird) proc) {rest}"), "987654")
        self.assertEqual(pet.parse_proc_stat_start("bad"), "")

    def test_parse_wsl_running_list_utf16_and_utf8(self):
        utf16 = "\ufeffUbuntu\r\nDebian\r\n".encode("utf-16-le")
        self.assertEqual(pet.parse_wsl_running_list(utf16), ["Ubuntu", "Debian"])
        self.assertEqual(pet.parse_wsl_running_list(b"Ubuntu\n"), ["Ubuntu"])

    @unittest.skipUnless(shutil.which("sh") and Path("/proc/self/stat").exists(), "requires POSIX sh and /proc")
    def test_wsl_watch_script_prints_alive_then_gone(self):
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
        self.addCleanup(child.kill)
        start_val = pet.parse_proc_stat_start(Path(f"/proc/{child.pid}/stat").read_text(encoding="utf-8"))
        self.assertTrue(start_val.isdigit())
        watcher = subprocess.Popen(
            ["sh", "-c", pet.wsl_watch_script(child.pid, start_val)],
            stdout=subprocess.PIPE,
            text=True,
        )
        self.addCleanup(watcher.kill)
        first = watcher.stdout.readline().strip()
        self.assertEqual(first, "alive")
        child.kill()
        child.wait(5)
        second = watcher.stdout.readline().strip()
        self.assertEqual(second, "gone")

    @unittest.skipUnless(sys.platform == "win32", "Windows process handle watch")
    def test_windows_watcher_detects_exit_and_already_exited_and_reuse(self):
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
        self.addCleanup(child.kill)
        # Started right now -> pet_start_ms too close (<=1s) -> possible reuse -> NONE
        w_recent = pet.WindowsWatcher(child.pid, pet_start_ms=pet.now_ms())
        w_recent.start()
        self.assertEqual(w_recent.state, "NONE")
        w_recent.close()

        # Pretend pet started 2s after child -> WATCHING -> kill -> GONE
        w = pet.WindowsWatcher(child.pid, pet_start_ms=pet.now_ms() + 2000)
        w.start()
        self.assertEqual(w.state, "WATCHING")
        self.assertEqual(w.poll()[0], "WATCHING")
        child.kill()
        child.wait(5)
        self.assertEqual(w.poll()[0], "GONE")
        w.close()

        # Already exited process (OpenProcess fails or already signaled)
        w_dead = pet.WindowsWatcher(child.pid, pet_start_ms=pet.now_ms() + 2000)
        w_dead.start()
        self.assertIn(w_dead.state, ("GONE", "NONE"))
        w_dead.close()

    def test_wsl_watcher_recheck_distro_stopped_becomes_gone(self):
        clock = FakeClock()
        fake_proc = type("P", (), {"stdout": io.StringIO("alive\n"), "poll": lambda _: 0, "terminate": lambda _: None})()
        w = pet.WslWatcher("Ubuntu", 10, "99", clock=clock, spawn_fn=lambda: fake_proc, running_fn=lambda d: False)
        w.state = "WATCHING"
        w._proc = fake_proc
        w.handle_eof(fake_proc)
        self.assertEqual(w.state, "GONE")

    def test_wsl_watcher_recheck_restarts_up_to_3_times_then_none(self):
        clock = FakeClock()
        spawns = []

        def make_proc():
            p = type("P", (), {"stdout": io.StringIO(""), "poll": lambda _: None, "terminate": lambda _: None})()
            spawns.append(p)
            return p

        w = pet.WslWatcher("Ubuntu", 10, "99", clock=clock, spawn_fn=make_proc, running_fn=lambda d: True)
        # Prevent background reader from racing with deterministic handle_eof calls
        with patch.object(pet.threading, "Thread", lambda *a, **k: type("T", (), {"start": lambda _: None})()):
            for expected in (1, 2, 3):
                w.state = "WATCHING"
                cur = make_proc()
                w._proc = cur
                w.handle_eof(cur)
                self.assertEqual(w.restarts, expected)
                self.assertEqual(w.state, "STARTING_W")
                _, rechecked = w.poll()
                self.assertTrue(rechecked)
            # 4th EOF -> exceeds max 3 -> NONE
            w.state = "WATCHING"
            cur = make_proc()
            w._proc = cur
            w.handle_eof(cur)
            self.assertEqual(w.state, "NONE")

    def test_wsl_watcher_recheck_unknown_list_becomes_none(self):
        clock = FakeClock()
        fake_proc = type("P", (), {"stdout": io.StringIO(""), "poll": lambda _: 0, "terminate": lambda _: None})()
        w = pet.WslWatcher("Ubuntu", 10, "99", clock=clock, spawn_fn=lambda: fake_proc, running_fn=lambda d: None)
        w.state = "WATCHING"
        w._proc = fake_proc
        w.handle_eof(fake_proc)
        self.assertEqual(w.state, "NONE")


class BridgeAndLegacyTest(unittest.TestCase):
    """브리지 위치, 마이그레이션, 이전 피킷 판별(T044), 원자적 쓰기, 남은 파일 정리(T048)."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.tmp = Path(temp.name)

    def test_bridge_is_in_windows_user_state_folder(self):
        with patch.dict(os.environ, {"LOCALAPPDATA": str(self.tmp)}):
            self.assertEqual(load().BRIDGE, self.tmp / "peekit" / "desktop")
        with patch.dict(os.environ, {"LOCALAPPDATA": "relative"}):
            self.assertEqual(load().windows_state_home(), Path.home() / "AppData" / "Local")

    def install(self, version, files=None, age=0.0):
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

    def test_migrates_newest_position_and_off_once(self):
        self.install("0.3.1", {"pet_pos.json": {"x": 1, "y": 1}, "pet_off.json": {"off": True}}, age=100)
        self.install("0.4.0", {"pet_pos.json": {"x": 2, "y": 2}})
        new = self.install("0.6.0")
        legacy = pet.legacy_bridges(new / "desktop")
        bridge = self.tmp / "state" / "peekit" / "desktop"
        pet.migrate(bridge, legacy)
        self.assertEqual(json.loads((bridge / "pet_pos.json").read_text(encoding="utf-8")), {"x": 2, "y": 2})
        self.assertEqual(json.loads((bridge / "pet_off.json").read_text(encoding="utf-8")), {"off": True})
        self.assertTrue((bridge / "migrated.json").exists())

    def test_legacy_pids_only_picks_fresh_non_closed_non_legacy(self):
        now = pet.now_ms()
        bridge = self.tmp / "bridge"
        bridge.mkdir()
        (bridge / "pet.json").write_text(json.dumps({"at": now - 1000, "pid": 33}), encoding="utf-8")
        closed_dir = self.tmp / "closed"
        closed_dir.mkdir()
        (closed_dir / "pet.json").write_text(json.dumps({"at": now - 1000, "pid": 44, "closed": True}), encoding="utf-8")
        mark_dir = self.tmp / "mark"
        mark_dir.mkdir()
        (mark_dir / "pet.json").write_text(json.dumps({"at": now - 1000, "pid": 55, "legacy": True}), encoding="utf-8")
        stale_dir = self.tmp / "stale"
        stale_dir.mkdir()
        (stale_dir / "pet.json").write_text(json.dumps({"at": now - 20000, "pid": 66}), encoding="utf-8")
        self.assertEqual(pet.legacy_pids([bridge, closed_dir, mark_dir, stale_dir], now), [(33, now - 1000)])

    @unittest.skipUnless(sys.platform == "win32", "Windows process times")
    def test_a_legacy_pid_reused_by_a_later_process_is_not_ended(self):
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
        self.addCleanup(child.kill)
        time.sleep(0.5)
        self.assertFalse(pet.end_pet(child.pid, pet.now_ms() - 60000))
        self.assertIsNone(child.poll())
        self.assertTrue(pet.end_pet(child.pid, pet.now_ms()))
        child.wait(10)

    def test_owner_lock_failure_returns_false(self):
        class Kernel:
            def __init__(self):
                self.CreateMutexW = lambda *a: 0
                self.CloseHandle = lambda *a: 1

        with patch.object(pet.sys, "platform", "win32"), \
                patch.object(pet.ctypes, "WinDLL", lambda *a, **k: Kernel(), create=True), \
                patch.object(pet.ctypes, "get_last_error", lambda: 0, create=True):
            self.assertFalse(pet.acquire_owner_lock("abcd1234"))

    def test_atomic_write_and_retry(self):
        target = self.tmp / "pet.abcd1234.json"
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
        self.assertEqual([p.name for p in self.tmp.iterdir()], ["pet.abcd1234.json"])

    def test_cleanup_stale_files_preserves_own_and_locked_and_shared_and_fresh(self):
        now_s = 10_000.0
        old_s = now_s - 4000.0
        fresh_s = now_s - 100.0

        def touch(name, mtime):
            p = self.tmp / name
            p.write_text("{}", encoding="utf-8")
            os.utime(p, (mtime, mtime))

        touch("lease.dead1111.json", old_s)
        touch("win.dead1111.json", old_s)
        touch("sprites.dead1111.json", old_s)
        touch("pet.dead1111.json", old_s)
        touch("request.dead1111.json", old_s)
        touch("replacing.dead1111.json", old_s)
        touch("win.dead1111.json.dead1111.tmp", old_s)
        # Protected: own owner, live locked owner, fresh dead owner, shared files
        touch("lease.mine0000.json", old_s)
        touch("lease.live2222.json", old_s)
        touch("win.live2222.json.live2222.tmp", old_s)
        touch("lease.fresh333.json", fresh_s)
        touch("pet.json", old_s)
        touch("pet_off.json", old_s)
        touch("pet_pos.json", old_s)
        touch("pet.log", old_s)

        removed = pet.cleanup_stale_files(
            self.tmp,
            my_owner="mine0000",
            now_s=now_s,
            has_lock_fn=lambda d: d == "live2222",
        )
        self.assertEqual(sorted(removed), sorted([
            "lease.dead1111.json",
            "win.dead1111.json",
            "sprites.dead1111.json",
            "pet.dead1111.json",
            "request.dead1111.json",
            "replacing.dead1111.json",
            "win.dead1111.json.dead1111.tmp",
        ]))
        remaining = {p.name for p in self.tmp.iterdir()}
        self.assertIn("lease.mine0000.json", remaining)
        self.assertIn("lease.live2222.json", remaining)
        self.assertIn("win.live2222.json.live2222.tmp", remaining)
        self.assertIn("lease.fresh333.json", remaining)
        self.assertIn("pet.json", remaining)
        self.assertIn("pet_off.json", remaining)
        self.assertIn("pet_pos.json", remaining)
        self.assertIn("pet.log", remaining)


class LabelAndPositionTest(unittest.TestCase):
    """T029, T034: 이름표 말줄임, 작업 폴더 위치 열쇠와 처음 자리 고르기."""

    def test_truncate_label_fits_width_with_ellipsis(self):
        measure = lambda s: len(s) * 10  # noqa: E731
        self.assertEqual(pet.truncate_label("peekit", 100, measure), "peekit")
        self.assertEqual(pet.truncate_label("very-long-project-name", 80, measure), "very-lo…")
        self.assertEqual(pet.truncate_label("abc", 5, measure), "…")

    def test_pos_key_normalizes_case_and_slashes(self):
        k1 = pet.pos_key("C:\\Repos\\PeekIt")
        k2 = pet.pos_key("c:/repos/peekit")
        self.assertEqual(k1, k2)
        self.assertEqual(k1, hashlib.sha1(b"c:/repos/peekit").hexdigest()[:16])
        self.assertEqual(len(k1), 16)

    def test_choose_initial_pos_precedence_and_offscreen_fallback(self):
        w, h, sw, sh, k = 470, 420, 1920, 1080, 1.0
        default = (sw - w - 30, sh - h - 70)
        folder_pos = {"x": 200, "y": 300, "h": 420}
        legacy_pos = {"x": 400, "y": 500, "h": 390}
        # --pos wins over folder_pos and legacy_pos
        self.assertEqual(pet.choose_initial_pos((100, 150), folder_pos, legacy_pos, w, h, sw, sh, k), (100, 150))
        # folder_pos wins over legacy_pos
        self.assertEqual(pet.choose_initial_pos(None, folder_pos, legacy_pos, w, h, sw, sh, k), (200, 300))
        # legacy_pos adjusted for height difference (500 + 390 - 420 = 470)
        self.assertEqual(pet.choose_initial_pos(None, None, legacy_pos, w, h, sw, sh, k), (400, 470))
        # no saved pos -> default bottom-right
        self.assertEqual(pet.choose_initial_pos(None, None, None, w, h, sw, sh, k), default)
        # off-screen falls back to default
        self.assertEqual(pet.choose_initial_pos((5000, 5000), folder_pos, legacy_pos, w, h, sw, sh, k), default)
        self.assertEqual(pet.choose_initial_pos(None, {"x": 5000, "y": 100, "h": 420}, None, w, h, sw, sh, k), default)


class AnnounceAndRequestTest(unittest.TestCase):
    """T029: 판정 알림과 주인별 부탁 처리."""

    def test_verdict_news_ignores_offline_and_dedups(self):
        said, last = pet.verdict_news("", "BLOCK:멈춤:x", True, False)
        self.assertEqual((said, last), (True, "BLOCK:멈춤:x"))
        said, last = pet.verdict_news(last, "", False, False)
        self.assertEqual((said, last), (False, "BLOCK:멈춤:x"))
        said, last = pet.verdict_news(last, "BLOCK:멈춤:x", True, False)
        self.assertFalse(said)
        said, last = pet.verdict_news(last, "REFRESH:바뀜:y", True, False)
        self.assertTrue(said)

    def test_request_next_drops_on_handled_or_two_minutes(self):
        now = 50000.0
        req = {"id": "r1", "action": "use", "at": now}
        self.assertEqual(pet.request_next(req, {"handled": ""}, now + 1000), "keep")
        self.assertEqual(pet.request_next(req, {"handled": "r1"}, now + 1000), "drop")
        self.assertEqual(pet.request_next(req, {}, now + pet.REQUEST_MS), "drop")
        self.assertEqual(pet.request_next(None, {}, now), "keep")

    def test_practice_savings_are_marked(self):
        """미리 보기나 가짜 서버의 숫자(창 상태 practice 참)에만 (연습)을 붙인다(004 FR-012)."""
        said = "5,391 토큰을 절약했어요!"
        self.assertEqual(pet.savings_said(said, {"practice": True}), f"{said} (연습)")
        for state in ({"practice": False}, {}, None, {"practice": "true"}):
            self.assertEqual(pet.savings_said(said, state), said)

        def view(state, bubble=None):
            """창 없이 Pet의 말풍선 메서드만 쓰는 대역."""
            v = SimpleNamespace(bubble=bubble, state=state, last_verdict="", last_tokens=0, last_usd=0.0,
                                first_poll=False, said="", coin_text="", bubble_until=0)
            for name in ("online", "watching", "saved_tokens", "saved_usd", "show"):
                setattr(v, name, getattr(pet.Pet, name).__get__(v))
            return v

        # 판정 알림: 새 판정이 오면 아낀 토큰을 말한다
        for practice, tail in ((True, " (연습)"), (False, "")):
            v = view({"mode": "watching", "line": "그 부분만 다시 짤게요", "practice": practice,
                      "verdict": {"code": "REPLAN", "title": "일부만 다시 짤게요"}, "savings": {"tokens": 5391, "usd": 0.021564}})
            pet.Pet.after_poll(v)
            self.assertEqual(v.said, f"REPLAN  일부만 다시 짤게요\n5,391 토큰을 절약했어요!{tail}")
            self.assertEqual(v.coin_text, "+$0.022")
        # 사용 중 말풍선(피킷을 누름): 대상 줄 아래의 절약 문장에 붙는다
        v = view({"line": "사용 중이에요", "savings": {"tokens": 5391}, "practice": True}, bubble="on")
        self.assertEqual(pet.Pet.text(v), "사용 중이에요\n지금까지 5,391 토큰을 절약했어요 (연습)")
        v.state = {**v.state, "practice": False}
        self.assertEqual(pet.Pet.text(v), "사용 중이에요\n지금까지 5,391 토큰을 절약했어요")
        v.state = {"line": "사용 중이에요", "savings": {"tokens": 0}, "practice": True}
        self.assertEqual(pet.Pet.text(v), "사용 중이에요")


class CloseTest(unittest.TestCase):
    """T034, T036: 오른쪽 클릭 닫기 메뉴."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.bridge = Path(temp.name)
        patcher = patch.object(pet, "BRIDGE", self.bridge)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.closed = []
        self.fake = type("FakePet", (), {})()
        self.fake.owner = "abcd1234"
        self.fake.has_lock = True
        self.fake.closing = False
        self.fake.exit_reason = ""
        self.fake.exit_written = False
        self.fake.last_x = 111
        self.fake.last_y = 222
        self.fake.root = type("Root", (), {"destroy": lambda _: self.closed.append(True), "winfo_x": lambda _: 111, "winfo_y": lambda _: 222})()
        self.fake.current_pos = lambda: pet.Pet.current_pos(self.fake)
        self.fake.write_path = lambda p, d: pet.Pet.write_path(self.fake, p, d)
        self.fake.write_owner = lambda k, d: pet.Pet.write_owner(self.fake, k, d)
        self.fake.end_candidate = lambda: pet.Pet.end_candidate(self.fake)
        self.fake.finish = lambda r: pet.Pet.finish(self.fake, r)
        self.fake.candidate = None

    def test_close_once_writes_exit_closed_and_keeps_auto_launch(self):
        pet.Pet.close_once(self.fake)
        self.assertEqual(self.closed, [True])
        self.assertFalse((self.bridge / "pet_off.json").exists())
        data = json.loads((self.bridge / "pet.abcd1234.json").read_text(encoding="utf-8"))
        self.assertEqual(data, {"exit": "closed", "x": 111, "y": 222})

    def test_quit_writes_off_and_exit_off(self):
        pet.Pet.quit(self.fake)
        self.assertEqual(self.closed, [True])
        self.assertTrue(json.loads((self.bridge / "pet_off.json").read_text(encoding="utf-8"))["off"])
        data = json.loads((self.bridge / "pet.abcd1234.json").read_text(encoding="utf-8"))
        self.assertEqual(data["exit"], "off")

    def test_write_failure_does_not_close(self):
        with patch.object(pet, "write_file", lambda *a, **k: False):
            pet.Pet.close_once(self.fake)
            pet.Pet.quit(self.fake)
        self.assertEqual(self.closed, [])

    def test_closing_during_replacement_ends_candidate(self):
        ended = []
        self.fake.candidate = type("Proc", (), {"poll": lambda _: None, "terminate": lambda _: ended.append(True)})()
        pet.Pet.close_once(self.fake)
        self.assertEqual((ended, self.closed), ([True], [True]))


class ReplaceTest(unittest.TestCase):
    """T041: 같은 주인 안의 버전 교체(높든 낮든), 인자, 답 확인, D6 정리."""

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
        self.fake.owner = "abcd1234"
        self.fake.args = pet.PetArgs(owner="abcd1234", owner_pid=5555)
        self.fake.has_lock = True
        self.fake.closing = False
        self.fake.exit_reason = ""
        self.fake.exit_written = False
        self.fake.last_x = 123
        self.fake.last_y = 456
        self.fake.root = type("Root", (), {"destroy": lambda _: self.closed.append(True), "winfo_x": lambda _: 123, "winfo_y": lambda _: 456})()
        self.fake.current_pos = lambda: pet.Pet.current_pos(self.fake)
        self.fake.write_path = lambda p, d: pet.Pet.write_path(self.fake, p, d)
        self.fake.write_owner = lambda k, d: pet.Pet.write_owner(self.fake, k, d)
        self.fake.finish = lambda r: pet.Pet.finish(self.fake, r)
        self.fake.version = "0.6.0"
        self.fake.tried_versions = set()
        self.fake.replacing = ""
        self.fake.replace_until = 0.0
        self.fake.candidate = None
        self.fake.end_candidate = lambda: pet.Pet.end_candidate(self.fake)
        self.fake.online = lambda: True
        self.fake.state = {"plugin": {"version": "0.6.1", "script": str(self.script)}}

    def test_should_replace_for_any_different_version_higher_or_lower(self):
        self.assertEqual(pet.should_replace({"version": "0.6.1", "script": "s"}, "0.6.0", set()), ("0.6.1", "s"))
        self.assertEqual(pet.should_replace({"version": "0.5.9", "script": "s"}, "0.6.0", set()), ("0.5.9", "s"))
        self.assertIsNone(pet.should_replace({"version": "0.6.0", "script": "s"}, "0.6.0", set()))
        self.assertIsNone(pet.should_replace({"version": "0.6.1", "script": "s"}, "0.6.0", {"0.6.1"}))
        self.assertIsNone(pet.should_replace({"version": "0.6.1", "script": ""}, "0.6.0", set()))

    def test_replace_spawn_args_and_ack_and_d6_cleanup(self):
        args_win = pet.replace_spawn_args("py", "s.pyw", "abcd1234", 5555, None, 99, 10, 20)
        self.assertEqual(args_win, ["py", "s.pyw", "--owner", "abcd1234", "--owner-pid", "5555", "--replace", "99", "--pos", "10,20"])
        args_wsl = pet.replace_spawn_args("py", "s.pyw", "abcd1234", 0, ("Ubuntu", 88, "123"), 99, 10, 20)
        self.assertEqual(args_wsl, ["py", "s.pyw", "--owner", "abcd1234", "--owner-wsl", "Ubuntu:88:123", "--replace", "99", "--pos", "10,20"])
        self.assertTrue(pet.replace_acked({"pid": 1, "for": 99}, 99))
        self.assertFalse(pet.replace_acked({"pid": 1, "for": 88}, 99))
        # D6: remove_own_replacing deletes only when pid matches
        rpath = self.bridge / "replacing.abcd1234.json"
        pet.write_file(rpath, json.dumps({"pid": 777, "for": 99}))
        pet.remove_own_replacing(self.bridge, "abcd1234", 888)
        self.assertTrue(rpath.exists())
        pet.remove_own_replacing(self.bridge, "abcd1234", 777)
        self.assertFalse(rpath.exists())

    def test_replace_waits_for_owner_scoped_ack(self):
        pet.Pet.maybe_replace(self.fake)
        self.assertEqual(
            self.spawned[0][2:],
            ["--owner", "abcd1234", "--owner-pid", "5555", "--replace", str(os.getpid()), "--pos", "123,456"],
        )
        pet.Pet.check_replace(self.fake)
        self.assertEqual(self.closed, [])
        pet.write_file(self.bridge / "replacing.abcd1234.json", json.dumps({"pid": 99, "for": os.getpid()}))
        pet.Pet.check_replace(self.fake)
        self.assertEqual(self.closed, [True])
        self.assertEqual(json.loads((self.bridge / "pet.abcd1234.json").read_text(encoding="utf-8"))["exit"], "replaced")

    def test_no_answer_leaves_old_pet_and_does_not_retry(self):
        pet.Pet.maybe_replace(self.fake)
        self.fake.replace_until = time.monotonic() - 1
        pet.Pet.check_replace(self.fake)
        self.assertEqual((self.closed, self.fake.replace_until), ([], 0.0))
        self.assertEqual(self.terminated, [True])
        pet.Pet.maybe_replace(self.fake)
        self.assertEqual(len(self.spawned), 1)


class StartTest(unittest.TestCase):
    """T029, T043, T044: main()의 --cleanup, --owner 검증, 시작 관문, --replace, 잠금 실패(D6)."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.bridge = Path(temp.name)
        self.steps = []
        steps = self.steps
        bridge = self.bridge

        class FakePet:
            def __init__(self, args):
                self.args = args
                self.owner = args.owner
                self.has_lock = False
                self.closing = False
                self.exit_reason = ""
                self.exit_written = False
                self.last_x = 10
                self.last_y = 20
                steps.append("window")
                self.root = type("Root", (), {"destroy": lambda _: steps.append("destroy")})()

            def current_pos(self):
                return self.last_x, self.last_y

            def end_candidate(self):
                pass

            def start(self):
                self.has_lock = True
                steps.append("show")

            def run(self):
                steps.append("run")

        real_write = pet.write_file

        def write_file(path, text, tries=10):
            if path.name.startswith("replacing."):
                steps.append("answer")
            return real_write(path, text, tries)

        for name, value in (
            ("BRIDGE", bridge),
            ("Pet", FakePet),
            ("write_file", write_file),
            ("setup_log", lambda owner="": None),
            ("dpi_aware", lambda: None),
            ("load_font", lambda: None),
            ("cleanup_legacy", lambda: steps.append("legacy") or []),
            ("cleanup_stale_files", lambda *a, **k: steps.append("stale") or []),
            ("MONITOR_INTERVAL_S", 0.01),
            ("acquire_owner_lock", lambda owner, wait=0, should_abort=None: steps.append(f"lock:{owner}:{wait}") or True),
        ):
            patcher = patch.object(pet, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def feed_beats(self, owner: str):
        """백그라운드에서 lease.<owner>.json의 seq를 올려 시작 관문을 통과시킨다."""
        lease = self.bridge / f"lease.{owner}.json"
        lease.write_text(json.dumps({"seq": 1}), encoding="utf-8")

        def bump():
            time.sleep(0.03)
            lease.write_text(json.dumps({"seq": 2}), encoding="utf-8")

        pet.threading.Thread(target=bump, daemon=True).start()

    def run_main(self, *argv):
        with patch.object(pet.sys, "argv", ["peekit_pet.pyw", *argv]):
            pet.main()

    def test_cleanup_does_not_create_window_or_touch_owner_files(self):
        (self.bridge / "pet.abcd1234.json").write_text('{"exit":"closed"}', encoding="utf-8")
        self.run_main("--cleanup")
        self.assertEqual(self.steps, ["legacy"])
        self.assertEqual((self.bridge / "pet.abcd1234.json").read_text(encoding="utf-8"), '{"exit":"closed"}')

    def test_missing_or_invalid_owner_exits_without_window(self):
        self.run_main()
        self.run_main("--owner", "bad")
        self.assertEqual(self.steps, [])

    def test_plain_start_waits_for_new_beat_then_locks_and_shows(self):
        self.feed_beats("abcd1234")
        self.run_main("--owner", "abcd1234")
        self.assertEqual(self.steps, ["legacy", "lock:abcd1234:0", "stale", "window", "show", "run", "destroy"])

    def test_duplicate_pet_cannot_lock_and_leaves_owner_files_untouched(self):
        self.feed_beats("abcd1234")
        pet_file = self.bridge / "pet.abcd1234.json"
        req_file = self.bridge / "request.abcd1234.json"
        pet_file.write_text('{"exit":"closed","x":1,"y":2}', encoding="utf-8")
        req_file.write_text('{"id":"r1","action":"use"}', encoding="utf-8")
        with patch.object(pet, "acquire_owner_lock", lambda *a, **k: False):
            self.run_main("--owner", "abcd1234")
        self.assertEqual(pet_file.read_text(encoding="utf-8"), '{"exit":"closed","x":1,"y":2}')
        self.assertEqual(req_file.read_text(encoding="utf-8"), '{"id":"r1","action":"use"}')

    def test_replacement_creates_hidden_window_answers_then_waits_for_lock(self):
        self.feed_beats("abcd1234")
        self.run_main("--owner", "abcd1234", "--replace", "42")
        self.assertEqual(
            self.steps,
            ["legacy", "window", "answer", f"lock:abcd1234:{pet.REPLACE_WAIT_S}", "stale", "show", "run", "destroy"],
        )
        ans = json.loads((self.bridge / "replacing.abcd1234.json").read_text(encoding="utf-8"))
        self.assertEqual(ans, {"pid": os.getpid(), "for": 42})

    def test_failed_replacement_cleans_only_its_own_replacing_file(self):
        self.feed_beats("abcd1234")
        with patch.object(pet, "acquire_owner_lock", lambda *a, **k: False):
            self.run_main("--owner", "abcd1234", "--replace", "42")
        self.assertFalse((self.bridge / "replacing.abcd1234.json").exists())
        self.assertEqual(self.steps, ["legacy", "window", "answer", "destroy"])


if __name__ == "__main__":
    unittest.main()
