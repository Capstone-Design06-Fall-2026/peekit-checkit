"""가짜 주인 스크립트: 바탕화면 피킷의 수명(강제 종료, 박동 만료, 끝 표시, 경합, 멈춤, 늦게 뜨기)을 반복 시험한다.

사용 예:
  uv run python tests/fake_owner.py --rounds 20 --kill
  uv run python tests/fake_owner.py --rounds 20 --kill --no-watch
  uv run python tests/fake_owner.py --rounds 20 --end
  uv run python tests/fake_owner.py --rounds 20 --end-race
  uv run python tests/fake_owner.py --rounds 1 --stall
  uv run python tests/fake_owner.py --rounds 20 --kill-before-start
"""

import argparse
import json
import os
import secrets
import string
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PET_SCRIPT = ROOT / "desktop" / "peekit_pet.pyw"
ALPHABET = string.ascii_lowercase + string.digits


def new_owner_id() -> str:
    return "".join(secrets.choice(ALPHABET) for _ in range(8))


def atomic_write(path: Path, data: dict) -> bool:
    tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    text = json.dumps(data)
    tmp.write_text(text, encoding="utf-8")
    for _ in range(10):
        try:
            os.replace(tmp, path)
            return True
        except OSError:
            time.sleep(0.03)
    tmp.unlink(missing_ok=True)
    return False


def run_worker(bridge: Path, owner: str, mode: str, control: Path) -> None:
    """자식 프로세스로 돌며 0.5초마다 lease.<owner>.json을 쓴다."""
    bridge.mkdir(parents=True, exist_ok=True)
    lease = bridge / f"lease.{owner}.json"
    win = bridge / f"win.{owner}.json"
    seq = 1
    atomic_write(lease, {"seq": seq})
    atomic_write(win, {
        "desk": owner,
        "name": "fake-owner",
        "folder": str(ROOT),
        "link": "on",
        "mode": "watching",
        "mood": "idle",
        "verdict": None,
        "line": "시험 중",
        "savings": None,
        "handled": "",
        "plugin": {"version": "0.6.0", "script": str(PET_SCRIPT)},
        "at": time.time() * 1000,
    })
    if mode == "kill-before-start":
        # 첫 박동만 쓰고 부모가 죽일 때까지 아무것도 더 쓰지 않는다
        time.sleep(60)
        return

    ended = False
    paused = False
    while True:
        time.sleep(0.5)
        cmd = ""
        if control.exists():
            try:
                cmd = control.read_text(encoding="utf-8").strip()
            except OSError:
                pass
        if cmd == "pause":
            paused = True
        elif cmd == "resume":
            paused = False
        elif cmd == "end":
            ended = True
            seq += 1
            atomic_write(lease, {"seq": seq, "end": True})
            time.sleep(60)
            return
        elif cmd == "end-race":
            # 박동 쓰기와 끝 표시가 겹치는 상황을 흉내 낸다:
            # 늦게 끝난 박동 쓰기 직후 ENDED를 보고 끝 표시를 다시 쓴다(state-machine 6.1절).
            ended = True
            t_end = threading.Thread(target=lambda: atomic_write(lease, {"seq": seq + 1, "end": True}))
            t_beat = threading.Thread(target=lambda: (time.sleep(0.02), atomic_write(lease, {"seq": seq + 2})))
            t_end.start()
            t_beat.start()
            t_end.join()
            t_beat.join()
            if ended:
                seq += 3
                atomic_write(lease, {"seq": seq, "end": True})
            time.sleep(60)
            return
        if not paused and not ended:
            seq += 1
            atomic_write(lease, {"seq": seq})


def wait_pet_ready(bridge: Path, owner: str, pet_proc: subprocess.Popen, timeout: float = 15.0) -> bool:
    pet_file = bridge / f"pet.{owner}.json"
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if pet_proc.poll() is not None:
            return False
        if pet_file.exists():
            try:
                data = json.loads(pet_file.read_text(encoding="utf-8"))
                if isinstance(data, dict) and isinstance(data.get("seq"), int):
                    return True
            except (OSError, ValueError):
                pass
        time.sleep(0.05)
    return False


def count_remaining_pets(spawned: list[subprocess.Popen]) -> int:
    return sum(1 for p in spawned if p.poll() is None)


def run_round(bridge_root: Path, mode: str, no_watch: bool, idx: int, spawned: list[subprocess.Popen]) -> tuple[bool, float, str]:
    owner = new_owner_id()
    bridge = bridge_root / "peekit" / "desktop"
    bridge.mkdir(parents=True, exist_ok=True)
    control = bridge / f"_ctrl.{owner}.txt"
    env = {**os.environ, "LOCALAPPDATA": str(bridge_root)}

    worker = subprocess.Popen(
        [sys.executable, str(Path(__file__).resolve()), "--worker", str(bridge), owner, mode, str(control)],
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    pet_proc: subprocess.Popen | None = None
    try:
        # 워커가 첫 lease를 쓸 때까지 기다린다
        lease = bridge / f"lease.{owner}.json"
        t_wait = time.monotonic() + 5.0
        while not lease.exists() and time.monotonic() < t_wait:
            time.sleep(0.02)
        if not lease.exists():
            return False, 0.0, f"round {idx}: worker did not write initial lease"

        if not no_watch and mode != "kill-before-start":
            # Windows 시작 시각 검사(>1초 앞섬)를 만족시키기 위해 주인이 피킷보다 1.2초 먼저 살아 있게 둔다
            time.sleep(1.2)

        pet_args = [sys.executable, str(PET_SCRIPT), "--owner", owner]
        if not no_watch:
            pet_args += ["--owner-pid", str(worker.pid)]
        pet_proc = subprocess.Popen(
            pet_args,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        spawned.append(pet_proc)

        if mode == "kill-before-start":
            # 피킷이 박동을 읽기 전에 주인을 죽인다
            worker.kill()
            worker.wait(timeout=5)
            t0 = time.monotonic()
            try:
                pet_proc.wait(timeout=10.0)
            except subprocess.TimeoutExpired:
                pet_proc.kill()
                return False, time.monotonic() - t0, f"round {idx}: pet did not exit"
            elapsed = time.monotonic() - t0
            log_file = bridge / "pet.log"
            shown = False
            if log_file.exists():
                for line in log_file.read_text(encoding="utf-8", errors="replace").splitlines():
                    if f"[{owner}]" in line and " show" in line:
                        shown = True
                        break
            ok = (not shown) and elapsed <= 5.0
            detail = "shown!" if shown else f"{elapsed:.3f}s (no show)"
            return ok, elapsed, detail

        if not wait_pet_ready(bridge, owner, pet_proc):
            if pet_proc.poll() is None:
                pet_proc.kill()
            return False, 0.0, f"round {idx}: pet never became ready"

        if mode == "stall":
            control.write_text("pause", encoding="utf-8")
            t0 = time.monotonic()
            stayed = True
            while time.monotonic() - t0 < 10.0:
                if pet_proc.poll() is not None:
                    stayed = False
                    break
                time.sleep(0.2)
            elapsed = time.monotonic() - t0
            control.write_text("end", encoding="utf-8")
            try:
                pet_proc.wait(timeout=5.0)
            except subprocess.TimeoutExpired:
                pet_proc.kill()
            return stayed, elapsed, f"stayed={stayed} ({elapsed:.2f}s)"

        if mode == "kill":
            t0 = time.monotonic()
            worker.kill()
            worker.wait(timeout=5)
            limit = 5.0 if no_watch else 2.0
        elif mode == "end":
            t0 = time.monotonic()
            control.write_text("end", encoding="utf-8")
            limit = 2.0
        elif mode == "end-race":
            t0 = time.monotonic()
            control.write_text("end-race", encoding="utf-8")
            limit = 2.0
        else:
            return False, 0.0, f"unknown mode: {mode}"

        try:
            pet_proc.wait(timeout=max(limit + 5.0, 10.0))
        except subprocess.TimeoutExpired:
            pet_proc.kill()
            return False, time.monotonic() - t0, f"round {idx}: timeout"
        elapsed = time.monotonic() - t0
        return elapsed <= limit, elapsed, f"{elapsed:.3f}s (limit {limit:.1f}s)"
    finally:
        if worker.poll() is None:
            worker.kill()
            try:
                worker.wait(timeout=3)
            except subprocess.TimeoutExpired:
                pass
        if pet_proc and pet_proc.poll() is None:
            pet_proc.kill()
        control.unlink(missing_ok=True)


def main() -> int:
    if len(sys.argv) >= 6 and sys.argv[1] == "--worker":
        run_worker(Path(sys.argv[2]), sys.argv[3], sys.argv[4], Path(sys.argv[5]))
        return 0

    parser = argparse.ArgumentParser(description="가짜 주인으로 바탕화면 피킷 수명 시험")
    parser.add_argument("--rounds", type=int, default=20, help="반복 횟수 (기본 20)")
    parser.add_argument("--bridge", type=Path, default=None, help="LOCALAPPDATA 기준 폴더 (기본 임시 폴더)")
    parser.add_argument("--no-watch", action="store_true", help="--owner-pid 없이 박동 만료 경로 시험")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--kill", action="store_true", help="가짜 주인을 강제 종료")
    group.add_argument("--end", action="store_true", help="박동 파일에 끝 표시(end: true)")
    group.add_argument("--end-race", action="store_true", help="박동 쓰기와 끝 표시를 겹치게 함")
    group.add_argument("--stall", action="store_true", help="박동을 10초 멈추고 프로세스는 유지")
    group.add_argument("--kill-before-start", action="store_true", help="피킷이 읽기 전에 주인을 죽임")
    args = parser.parse_args()

    mode = (
        "kill" if args.kill else
        "end" if args.end else
        "end-race" if args.end_race else
        "stall" if args.stall else
        "kill-before-start" if args.kill_before_start else
        "kill"
    )

    tmp_ctx = tempfile.TemporaryDirectory() if args.bridge is None else None
    bridge_root = Path(tmp_ctx.name) if tmp_ctx else args.bridge
    spawned: list[subprocess.Popen] = []
    times: list[float] = []
    all_ok = True
    try:
        for i in range(1, args.rounds + 1):
            ok, elapsed, detail = run_round(bridge_root, mode, args.no_watch, i, spawned)
            times.append(elapsed)
            status = "PASS" if ok else "FAIL"
            print(f"[{status}] round {i:02d}/{args.rounds}: {detail}", flush=True)
            if not ok:
                all_ok = False
        remaining = count_remaining_pets(spawned)
        max_t = max(times) if times else 0.0
        print(f"summary: mode={mode} no_watch={args.no_watch} rounds={args.rounds} max={max_t:.3f}s remaining_pets={remaining}")
        return 0 if (all_ok and remaining == 0) else 1
    finally:
        for p in spawned:
            if p.poll() is None:
                p.kill()
        if tmp_ctx:
            tmp_ctx.cleanup()


if __name__ == "__main__":
    raise SystemExit(main())
