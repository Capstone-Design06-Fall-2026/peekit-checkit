"""벤치마크 자체 점검과 작업 데이터 검사를 pytest로 돌린다. Claude는 부르지 않는다."""
import subprocess
import sys
from pathlib import Path

BENCH = Path(__file__).resolve().parents[1] / "bench" / "everyday"


def run(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, *args], cwd=BENCH, capture_output=True, text=True)


def test_selftest():
    r = run("selftest.py")
    assert r.returncode == 0, r.stdout + r.stderr


def test_tasks_are_valid():
    r = run("validate.py", "--peekit")
    assert r.returncode == 0, r.stdout + r.stderr


def test_volume_variants_keep_the_plan():
    r = run("make_volume.py", "--dry-run")
    assert r.returncode == 0, r.stdout + r.stderr
