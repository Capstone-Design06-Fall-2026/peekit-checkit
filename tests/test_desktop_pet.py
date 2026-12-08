"""바탕화면 피킷의 브리지 위치, 옛 폴더에서 옮겨 오기, 버전 교체 판단, 판정 알림 판단, 닫기 메뉴."""

import importlib.machinery
import importlib.util
import json
import os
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
        self.assertEqual(pet.legacy_pids(pet.legacy_bridges(new / "desktop"), now), [22])

    def test_version_of_this_script_and_replacement_only_for_a_higher_version(self):
        new = self.install("0.5.0")
        self.assertEqual(pet.pet_version(new), "0.5.0")
        self.assertTrue(pet.is_newer("0.6.0", "0.5.0"))
        self.assertTrue(pet.is_newer("0.5.10", "0.5.9"))
        self.assertFalse(pet.is_newer("0.5.0", "0.5.0"))
        self.assertFalse(pet.is_newer("0.4.0", "0.5.0"))
        self.assertFalse(pet.is_newer("", "0.5.0"))

    def test_atomic_write_leaves_no_temporary_file(self):
        target = self.tmp / "state.json"
        pet.write_file(target, '{"a": 1}')
        pet.write_file(target, '{"a": 2}')
        self.assertEqual(json.loads(target.read_text(encoding="utf-8")), {"a": 2})
        self.assertEqual([p.name for p in self.tmp.iterdir()], ["state.json"])


class AnnounceTest(unittest.TestCase):
    def test_same_verdict_after_a_gap_or_a_new_pair_is_not_announced_again(self):
        said, last = pet.next_announce("", "BLOCK:멈춤", True, False)
        self.assertTrue(said)
        # The plugin went quiet for a while: nothing read then is a verdict.
        said, last = pet.next_announce(last, "", False, False)
        self.assertEqual((said, last), (False, "BLOCK:멈춤"))
        # Back, or another window took over showing the same verdict.
        said, last = pet.next_announce(last, "BLOCK:멈춤", True, False)
        self.assertFalse(said)
        said, last = pet.next_announce(last, "REFRESH:바뀜", True, False)
        self.assertTrue(said)

    def test_a_cleared_verdict_that_comes_back_is_new(self):
        _, last = pet.next_announce("BLOCK:멈춤", "", True, False)
        said, _ = pet.next_announce(last, "BLOCK:멈춤", True, False)
        self.assertTrue(said)

    def test_quiet_remembers_without_announcing(self):
        said, last = pet.next_announce("", "BLOCK:멈춤", True, True)
        self.assertEqual((said, last), (False, "BLOCK:멈춤"))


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

    def test_close_once_keeps_auto_launch(self):
        self.fake.version = "0.5.0"
        pet.Pet.close_once(self.fake)
        self.assertEqual(self.closed, [True])
        self.assertFalse((self.bridge / "pet_off.json").exists())
        # The closed mark tells sessions already open not to launch it again.
        self.assertTrue(json.loads((self.bridge / "pet.json").read_text(encoding="utf-8"))["closed"])

    def test_do_not_launch_automatically_writes_the_off_setting(self):
        pet.Pet.quit(self.fake)
        self.assertEqual(self.closed, [True])
        self.assertTrue(json.loads((self.bridge / "pet_off.json").read_text(encoding="utf-8"))["off"])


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
        spawn = patch.object(pet, "spawn_detached", lambda args: self.spawned.append(args))
        spawn.start()
        self.addCleanup(spawn.stop)
        self.fake = type("FakePet", (), {})()
        self.fake.root = type("Root", (), {"destroy": lambda _: self.closed.append(True)})()
        self.fake.version = "0.5.0"
        self.fake.replacing = ""
        self.fake.replace_until = 0.0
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
        pet.Pet.maybe_replace(self.fake)
        self.assertEqual(len(self.spawned), 1)

    def test_answer_helpers(self):
        self.assertEqual(pet.replace_arg(["--replace", "42"]), 42)
        self.assertEqual(pet.replace_arg(["--replace"]), 0)
        self.assertEqual(pet.replace_arg([]), 0)
        now = pet.now_ms()
        self.assertTrue(pet.replace_acked({"for": 7, "at": now}, 7, now))
        self.assertFalse(pet.replace_acked({"for": 7, "at": now - 11000}, 7, now))
        self.assertFalse(pet.replace_acked({"for": 8, "at": now}, 7, now))
        self.assertFalse(pet.replace_acked(None, 7, now))


if __name__ == "__main__":
    unittest.main()
