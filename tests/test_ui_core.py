"""UI가 붙는 가짜 검증 서버(ui/core/fake_core.py)가 약속(contract)대로 답하는지 확인한다."""
import subprocess
import sys
from pathlib import Path

CORE = Path(__file__).resolve().parents[1] / "ui" / "core"


def test_fake_core_keeps_the_contract():
    r = subprocess.run([sys.executable, "test_fake_core.py"], cwd=CORE, capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "fake core ok" in r.stdout
