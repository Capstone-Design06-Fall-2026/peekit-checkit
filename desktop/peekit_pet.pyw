"""바탕화면 피킷: Claude Code 세션 프로세스 하나와 함께 사는 윈도우 바탕화면 피킷.

- 화면이 붙은 세션마다 피킷이 하나씩 뜬다. 피킷 아래에 작업 폴더 이름표가 붙는다.
- 주인 세션이 끝나면(정상 종료, 창 X, 강제 종료, WSL 정지, 플러그인 끄기, 화면 떨어짐) 피킷도 끝난다.
- 주인 프로세스를 직접 감시(Windows 프로세스 핸들, WSL 감시 셸)하고, 끝 표시와 박동(lease.<d>.json)으로 보완한다.
- 마우스를 올리면 웃고, 누르면 말풍선이 뜬다: "피킷을 사용하실건가요?" [예] [아니요]
- 끌어서 옮기면 작업 폴더별 위치(pos/<열쇠>.json)에 기억한다.
- 오른쪽 클릭: "이번만 닫기"(이 세션만), "자동으로 띄우지 않기"(모든 세션).

브리지 폴더: Windows 사용자 상태 폴더의 peekit\\desktop (브리지 2판, specs/012-session-bound-pet/contracts/bridge.md).
상태와 전이는 specs/012-session-bound-pet/state-machine.md의 3, 4절을 따른다.
"""

import ctypes
import hashlib
import json
import logging
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

try:
    import tkinter as tk
    import tkinter.font as tkfont
except ImportError:  # 시험은 tkinter 없이 이 파일의 함수만 쓴다
    tk = tkfont = None


def windows_state_home() -> Path:
    """Windows 사용자 상태 폴더. 피킷 서버(runtime/state.py)와 같은 곳이다."""
    base = os.environ.get('LOCALAPPDATA')
    return Path(base) if base and Path(base).is_absolute() else Path.home() / 'AppData' / 'Local'


HERE = Path(__file__).resolve().parent
BRIDGE = windows_state_home() / 'peekit' / 'desktop'
LEGACY = '.peekit-desktop'  # 0.5 전 버전의 브리지 폴더 이름 (설치 폴더 안)
FONT_FILE = HERE / 'fonts' / 'Jua-Regular.ttf'

KEY = '#ff00fe'  # 투명하게 빼는 색. 그림에 쓰지 않는 색
WHITE, BLACK, BURGUNDY, BURGUNDY_HI, GREY = '#ffffff', '#1f1f1f', '#800020', '#a3203d', '#6b6b6b'
BURGUNDY_DARK = '#4d0013'
# T1 코인 팡: 금화와 아낀 달러 배지
COIN, COIN_EDGE, BADGE_BG, BADGE_FG = '#f2c230', '#b8860b', '#3b2a20', '#ffe08a'
# 이번 주 한도 게이지와 이름표 (확장과 같은 색)
BAR_INK, BAR_USED, BAR_SAVED, BAR_SAVED_LIGHT, BAR_LEFT, BAR_SAVED_TEXT = '#3b2a20', '#8f7d6c', '#f2c230', '#ffe08a', '#fffaf3', '#8a6d00'
BAR_USED_PCT, BAR_SAVED_PCT = 40, 22
# 창 높이: 이름표(아래 30px)를 위해 420. 예전(330, 390)에 옮겨 둔 자리는 바닥이 그대로 오게 맞춘다
OLD_H, PET_H = 330, 420
TAG_H = 30
REQUEST_MS = 120000  # 부탁은 피킷 시계로 2분이 지나면 지운다
LEGACY_ALIVE_MS = 10000  # 옛 피킷의 떠 있다는 표시가 이만큼 안이면 아직 떠 있다
REPLACE_WAIT_S = 10  # 새 피킷이 옛 피킷이 끝나기를 기다리는 시간
WAIT_S = 25  # 예를 누른 뒤 이만큼 기다려도 안 켜지면 알려 준다
AWAKE_S = 40  # 눌러서 깨우면 이만큼 눈을 뜨고 있다
MONITOR_INTERVAL_S = 0.25  # 감시 스레드 주기
LEASE_TIMEOUT_NO_WATCH_S = 3.0  # W가 없을 때 박동 만료
LEASE_TIMEOUT_WATCHING_S = 60.0  # W가 있을 때 박동 만료(끝 표시 누락 대비)
SLEEP_GAP_S = 1.5  # 감시 루프 사이가 이보다 벌어지면 절전 유예(같은 seq에 한 번)
WATCH_START_TIMEOUT_S = 3.0  # WSL 감시기 첫 응답 기다림
WSL_MAX_RESTARTS = 3  # WSL 감시기 재시도 상한
STALE_FILE_AGE_S = 3600.0  # 강제 종료로 남은 주인별 파일 정리 기준(1시간)
CLEANUP_INTERVAL_MS = 10 * 60 * 1000  # 10분마다 남은 파일 정리
FORCE_EXIT_WAIT_S = 1.0  # 메인 루프 닫기 대기 뒤 os._exit

OWNER_RE = re.compile(r'^[a-z0-9]{8}$')
OWNER_FILE_RE = re.compile(r'^(lease|win|sprites|pet|request|replacing)\.([a-z0-9]{8})\.json$')
TMP_OWNER_RE = re.compile(r'\.([a-z0-9]{8})\.(?:json\.[^.]+\.)?tmp$')

LINES = {
    'ask': '피킷을 사용하실건가요?',
    'offline': 'Claude Code에서 피킷 확장을 켜면 연결할 수 있어요',
    'wait': '연결하는 중이에요…',
    'timeout': 'Claude Code 창을 한 번 확인해 주세요',
    'done': '연결됐어요! 입력창 위를 봐 주세요',
    'stopped': '그만 쓸게요. 다시 부르면 올게요',
}

log = logging.getLogger('peekit-pet')
_owner_mutex = None
_legacy_mutex = None


@dataclass(frozen=True)
class PetArgs:
    owner: str = ''
    owner_pid: int = 0
    owner_wsl: tuple[str, int, str] | None = None
    auto: bool = False
    pos: tuple[int, int] | None = None
    replace: int = 0
    cleanup: bool = False


def valid_owner(owner: str) -> bool:
    """창 ID는 영문 소문자와 숫자 8자다."""
    return isinstance(owner, str) and bool(OWNER_RE.match(owner))


def parse_args(argv: list[str]) -> PetArgs:
    """피킷 실행 인자를 해석한다(contracts/bridge.md '피킷을 띄우는 인자')."""
    owner = ''
    owner_pid = 0
    owner_wsl: tuple[str, int, str] | None = None
    auto = False
    pos: tuple[int, int] | None = None
    replace = 0
    cleanup = False
    i = 0
    while i < len(argv):
        arg = argv[i]
        if arg == '--owner' and i + 1 < len(argv):
            owner = argv[i + 1]
            i += 2
        elif arg == '--owner-pid' and i + 1 < len(argv):
            try:
                val = int(argv[i + 1])
                if val > 0:
                    owner_pid = val
            except ValueError:
                pass
            i += 2
        elif arg == '--owner-wsl' and i + 1 < len(argv):
            raw = argv[i + 1]
            parts = raw.rsplit(':', 2)
            if len(parts) == 3 and parts[0] and parts[1].isdigit() and int(parts[1]) > 0 and parts[2].isdigit():
                owner_wsl = (parts[0], int(parts[1]), parts[2])
            i += 2
        elif arg == '--auto':
            auto = True
            i += 1
        elif arg == '--pos' and i + 1 < len(argv):
            parts = argv[i + 1].split(',')
            if len(parts) == 2:
                try:
                    pos = (int(parts[0]), int(parts[1]))
                except ValueError:
                    pass
            i += 2
        elif arg == '--replace' and i + 1 < len(argv):
            try:
                val = int(argv[i + 1])
                if val > 0:
                    replace = val
            except ValueError:
                pass
            i += 2
        elif arg == '--cleanup':
            cleanup = True
            i += 1
        else:
            i += 1
    return PetArgs(owner=owner, owner_pid=owner_pid, owner_wsl=owner_wsl, auto=auto, pos=pos, replace=replace, cleanup=cleanup)


def owner_file(bridge: Path, kind: str, owner: str) -> Path:
    """주인별 파일 경로: lease, win, sprites, pet, request, replacing에 .<d>.json을 붙인다."""
    return bridge / f'{kind}.{owner}.json'


def setup_log(owner: str = '') -> None:
    try:
        BRIDGE.mkdir(parents=True, exist_ok=True)
        tag = owner if owner else '-'
        logging.basicConfig(
            filename=str(BRIDGE / 'pet.log'),
            level=logging.INFO,
            format=f'%(asctime)s %(levelname)s [{tag}] %(message)s',
            force=True,
        )
    except OSError:
        pass


def acquire_owner_lock(owner: str, wait: float = 0, should_abort: Callable[[], bool] | None = None) -> bool:
    """주인별 잠금 PeekItPet.<d>를 얻는다. 얻은 뒤에는 0.5.x 피킷을 막기 위해 PeekItDesktopPet 핸들도 쥔다."""
    global _owner_mutex, _legacy_mutex
    if sys.platform != 'win32':
        return True
    k32 = ctypes.WinDLL('kernel32', use_last_error=True)
    k32.CreateMutexW.restype = ctypes.c_void_p
    deadline = time.monotonic() + wait
    while True:
        if should_abort and should_abort():
            return False
        handle = k32.CreateMutexW(None, False, f'PeekItPet.{owner}')
        if not handle:
            return False
        if ctypes.get_last_error() != 183:  # ERROR_ALREADY_EXISTS
            _owner_mutex = handle
            # 0.5.x 피킷이 다시 뜨지 못하게 옛 단일 잠금 핸들도 끝날 때까지 쥔다(실행 판단에는 쓰지 않음)
            legacy_handle = k32.CreateMutexW(None, False, 'PeekItDesktopPet')
            if legacy_handle:
                _legacy_mutex = legacy_handle
            return True
        k32.CloseHandle(ctypes.c_void_p(handle))
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.2)


def owner_lock_exists(owner: str) -> bool:
    """다른 살아 있는 피킷이 PeekItPet.<d> 잠금을 쥐고 있는지 확인한다(새로 만들지 않는다)."""
    if sys.platform != 'win32':
        return False
    try:
        k32 = ctypes.WinDLL('kernel32', use_last_error=True)
        k32.OpenMutexW.restype = ctypes.c_void_p
        handle = k32.OpenMutexW(0x00100000, False, f'PeekItPet.{owner}')  # SYNCHRONIZE
        if handle:
            k32.CloseHandle(ctypes.c_void_p(handle))
            return True
    except OSError:
        pass
    return False


def pet_version(root: Path = HERE.parent) -> str:
    """이 피킷 스크립트가 들어 있는 플러그인의 버전."""
    data = read_json(root / '.claude-plugin' / 'plugin.json')
    return str(data.get('version') or '') if isinstance(data, dict) else ''


def should_replace(plugin, my_version: str, tried: set[str]) -> tuple[str, str] | None:
    """주인 창 파일의 plugin.version이 자기 버전과 다르면(높든 낮든) (version, script)를 돌려준다."""
    if not isinstance(plugin, dict):
        return None
    version = str(plugin.get('version') or '')
    script = str(plugin.get('script') or '')
    if not version or not script or version == my_version or version in tried:
        return None
    return version, script


def replace_spawn_args(
    exe: str,
    script: str,
    owner: str,
    owner_pid: int,
    owner_wsl: tuple[str, int, str] | None,
    my_pid: int,
    x: int,
    y: int,
) -> list[str]:
    """교체로 새 버전 피킷을 띄울 때 넘기는 인자 목록."""
    args = [exe, script, '--owner', owner]
    if owner_wsl:
        distro, pid, start = owner_wsl
        args += ['--owner-wsl', f'{distro}:{pid}:{start}']
    elif owner_pid:
        args += ['--owner-pid', str(owner_pid)]
    args += ['--replace', str(my_pid), '--pos', f'{x},{y}']
    return args


def replace_acked(data, pid: int) -> bool:
    """replacing.<d>.json이 이 피킷(pid)에게 보낸 답인지."""
    return isinstance(data, dict) and data.get('for') == pid


def remove_own_replacing(bridge: Path, owner: str, my_pid: int) -> None:
    """자기가 쓴 replacing.<d>.json만(pid가 자기일 때) 지운다(D6)."""
    path = owner_file(bridge, 'replacing', owner)
    data = read_json(path)
    if isinstance(data, dict) and data.get('pid') == my_pid:
        try:
            path.unlink(missing_ok=True)
        except OSError:
            pass


def legacy_bridges(here: Path = HERE) -> list[Path]:
    """0.5 전 버전의 브리지 폴더들: 자기 설치 폴더 안과, 버전별 설치 폴더의 형제들 안."""
    found = [here.parent / LEGACY]
    try:
        found += sorted(here.parent.parent.glob(f'*/{LEGACY}'))
    except OSError:
        pass
    out = []
    for folder in found:
        if folder.is_dir() and folder not in out:
            out.append(folder)
    return out


def migrate(bridge: Path, legacy: list[Path]) -> None:
    """옛 폴더의 위치와 꺼짐 설정을 한 번 옮겨 온다. 새 폴더에 이미 있으면 옮기지 않는다."""
    mark = bridge / 'migrated.json'
    if mark.exists():
        return
    bridge.mkdir(parents=True, exist_ok=True)
    moved = []
    for name in ('pet_pos.json', 'pet_off.json'):
        if (bridge / name).exists():
            continue
        candidates = [folder / name for folder in legacy if (folder / name).is_file()]
        if not candidates:
            continue
        newest = max(candidates, key=lambda f: f.stat().st_mtime)
        if read_json(newest) is not None:
            write_file(bridge / name, newest.read_text(encoding='utf-8'))
            moved.append(str(newest))
    write_file(mark, json.dumps({'at': now_ms(), 'from': moved}))


def legacy_pids(folders: list[Path], now: float) -> list[tuple[int, float]]:
    """이전 설계(0.5.x 브리지와 옛 .peekit-desktop)로 아직 떠 있는 옛 피킷의 (pid, at).
    at이 10초 안이고 closed도 legacy도 아닌 기록만 고른다."""
    pids: list[tuple[int, float]] = []
    seen: set[int] = set()
    for folder in folders:
        pet = read_json(folder / 'pet.json')
        if not isinstance(pet, dict):
            continue
        if pet.get('closed') is True or pet.get('legacy') is True:
            continue
        at = pet.get('at')
        pid = pet.get('pid')
        if (isinstance(at, (int, float)) and now - at < LEGACY_ALIVE_MS
                and isinstance(pid, int) and pid != os.getpid() and pid not in seen):
            seen.add(pid)
            pids.append((pid, float(at)))
    return pids


def end_pet(pid: int, at: float) -> bool:
    """그 표시(at)를 쓴 피킷일 때만 끝낸다: Python 프로세스이고 그 표시보다 먼저 시작한 프로세스."""
    if sys.platform != 'win32':
        return False
    k32 = ctypes.WinDLL('kernel32', use_last_error=True)
    k32.OpenProcess.restype = ctypes.c_void_p
    handle = k32.OpenProcess(0x1000 | 0x0001, False, pid)  # QUERY_LIMITED_INFORMATION | TERMINATE
    if not handle:
        return False
    try:
        buf = ctypes.create_unicode_buffer(1024)
        size = ctypes.c_ulong(len(buf))
        if not k32.QueryFullProcessImageNameW(ctypes.c_void_p(handle), 0, buf, ctypes.byref(size)):
            return False
        if Path(buf.value).name.lower() not in ('python.exe', 'pythonw.exe'):
            return False
        created, exited, kernel, user = (ctypes.c_ulonglong() for _ in range(4))  # FILETIME
        if not k32.GetProcessTimes(ctypes.c_void_p(handle), ctypes.byref(created), ctypes.byref(exited),
                                   ctypes.byref(kernel), ctypes.byref(user)):
            return False
        if filetime_ms(created.value) > at:
            return False
        return bool(k32.TerminateProcess(ctypes.c_void_p(handle), 0))
    finally:
        k32.CloseHandle(ctypes.c_void_p(handle))


def filetime_ms(value: int) -> float:
    """Windows FILETIME (100ns since 1601) as milliseconds since 1970."""
    return (value - 116444736000000000) / 10000


def parse_proc_stat_start(text: str) -> str:
    """/proc/<pid>/stat에서 시작 값(22번째, 이름 괄호 뒤 20번째)을 꺼낸다."""
    idx = text.rfind(')')
    if idx < 0:
        return ''
    fields = text[idx + 1:].split()
    return fields[19] if len(fields) > 19 and fields[19].isdigit() else ''


def wsl_watch_script(pid: int, start: str) -> str:
    """WSL 안에서 주인 프로세스를 0.5초마다 확인하는 POSIX sh 감시 스크립트."""
    return (
        f'p=/proc/{pid}/stat; s={start}; '
        'chk(){ [ -r "$p" ] || return 1; IFS= read -r l < "$p" || return 1; '
        'r=${l##*) }; [ "$r" != "$l" ] || return 1; set -- $r; [ "${20}" = "$s" ]; }; '
        'if chk; then printf "alive\\n"; else printf "gone\\n"; exit 0; fi; '
        'while sleep 0.5; do if ! chk; then printf "gone\\n"; exit 0; fi; done'
    )


def parse_wsl_running_list(raw: bytes) -> list[str]:
    """wsl.exe --list --running --quiet 출력(UTF-16LE 또는 UTF-8)에서 배포판 이름 목록을 꺼낸다."""
    if not raw:
        return []
    if b'\x00' in raw:
        text = raw.decode('utf-16-le', errors='ignore').lstrip('\ufeff')
    else:
        text = raw.decode('utf-8', errors='ignore').lstrip('\ufeff')
    return [line.strip() for line in text.replace('\r', '').splitlines() if line.strip()]


def wsl_distro_running(distro: str) -> bool | None:
    """wsl.exe --list --running --quiet로 배포판이 도는지 확인한다(VM을 깨우지 않는다).
    확인할 수 없으면 None."""
    try:
        flags = 0x08000000 if sys.platform == 'win32' else 0  # CREATE_NO_WINDOW
        res = subprocess.run(
            ['wsl.exe', '--list', '--running', '--quiet'],
            capture_output=True,
            timeout=5.0,
            creationflags=flags,
        )
        if res.returncode != 0:
            return None
        return distro in parse_wsl_running_list(res.stdout)
    except (OSError, subprocess.SubprocessError):
        return None


class NullWatcher:
    """주인 감시 인자가 없을 때: 바로 NONE."""

    def __init__(self) -> None:
        self.state = 'NONE'

    def start(self) -> None:
        self.state = 'NONE'

    def poll(self) -> tuple[str, bool]:
        return self.state, False

    def close(self) -> None:
        pass


class WindowsWatcher:
    """네이티브 Windows 주인 프로세스 감시(OpenProcess + WaitForSingleObject + GetProcessTimes)."""

    def __init__(self, pid: int, pet_start_ms: float | None = None) -> None:
        self.pid = pid
        self.pet_start_ms = pet_start_ms if pet_start_ms is not None else now_ms()
        self.state = 'NONE'
        self._handle = None
        self._k32 = None

    def start(self) -> None:
        if sys.platform != 'win32' or self.pid <= 0:
            self.state = 'NONE'
            return
        self.state = 'STARTING_W'
        k32 = ctypes.WinDLL('kernel32', use_last_error=True)
        k32.OpenProcess.restype = ctypes.c_void_p
        # SYNCHRONIZE (0x00100000) | PROCESS_QUERY_LIMITED_INFORMATION (0x1000)
        handle = k32.OpenProcess(0x00100000 | 0x1000, False, self.pid)
        if not handle:
            log.warning('watch pid %d: OpenProcess failed (err=%d)', self.pid, ctypes.get_last_error())
            self.state = 'NONE'
            return
        self._k32 = k32
        self._handle = handle
        if k32.WaitForSingleObject(ctypes.c_void_p(handle), 0) == 0:
            log.info('watch pid %d: already exited', self.pid)
            self.close()
            self.state = 'GONE'
            return
        created, exited, kernel, user = (ctypes.c_ulonglong() for _ in range(4))
        if not k32.GetProcessTimes(ctypes.c_void_p(handle), ctypes.byref(created), ctypes.byref(exited),
                                   ctypes.byref(kernel), ctypes.byref(user)):
            log.warning('watch pid %d: GetProcessTimes failed', self.pid)
            self.close()
            self.state = 'NONE'
            return
        created_ms = filetime_ms(created.value)
        if self.pet_start_ms - created_ms <= 1000:
            log.warning('watch pid %d: start time too recent (possible pid reuse)', self.pid)
            self.close()
            self.state = 'NONE'
            return
        self.state = 'WATCHING'
        log.info('watch pid %d: watching', self.pid)

    def poll(self) -> tuple[str, bool]:
        if self.state == 'WATCHING' and self._handle and self._k32:
            if self._k32.WaitForSingleObject(ctypes.c_void_p(self._handle), 0) == 0:
                log.info('watch pid %d: exited', self.pid)
                self.close()
                self.state = 'GONE'
        return self.state, False

    def close(self) -> None:
        if self._handle and self._k32:
            try:
                self._k32.CloseHandle(ctypes.c_void_p(self._handle))
            except OSError:
                pass
        self._handle = None


class WslWatcher:
    """WSL 주인 프로세스 감시: 창 없는 wsl.exe 감시 셸과 끊김 시 RECHECK."""

    def __init__(
        self,
        distro: str,
        pid: int,
        start_val: str,
        clock: Callable[[], float] = time.monotonic,
        spawn_fn=None,
        running_fn: Callable[[str], bool | None] = wsl_distro_running,
    ) -> None:
        self.distro = distro
        self.pid = pid
        self.start_val = start_val
        self.clock = clock
        self._spawn_fn = spawn_fn or self._default_spawn
        self._running_fn = running_fn
        self.state = 'NONE'
        self.restarts = 0
        self._proc: subprocess.Popen | None = None
        self._start_t = 0.0
        self._recheck_flag = False
        self._closed = False
        self._lock = threading.Lock()

    def _default_spawn(self) -> subprocess.Popen:
        flags = 0x08000000 if sys.platform == 'win32' else 0  # CREATE_NO_WINDOW
        return subprocess.Popen(
            ['wsl.exe', '-d', self.distro, '-e', 'sh', '-c', wsl_watch_script(self.pid, self.start_val)],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            bufsize=1,
            creationflags=flags,
        )

    def _spawn(self) -> bool:
        try:
            proc = self._spawn_fn()
        except OSError as err:
            log.warning('wsl watch spawn failed: %s', err)
            with self._lock:
                self.state = 'NONE'
            return False
        with self._lock:
            self._proc = proc
            self._start_t = self.clock()
            self.state = 'STARTING_W'
        t = threading.Thread(target=self._reader, args=(proc,), daemon=True)
        t.start()
        return True

    def start(self) -> None:
        self._spawn()

    def _reader(self, proc: subprocess.Popen) -> None:
        got_gone = False
        try:
            if proc.stdout is not None:
                for raw in proc.stdout:
                    line = raw.strip()
                    if self._closed:
                        return
                    if line == 'alive':
                        with self._lock:
                            if self._proc is proc and self.state == 'STARTING_W':
                                self.state = 'WATCHING'
                                log.info('wsl watch %s:%d: alive', self.distro, self.pid)
                    elif line == 'gone':
                        got_gone = True
                        with self._lock:
                            if self._proc is proc:
                                self.state = 'GONE'
                                log.info('wsl watch %s:%d: gone', self.distro, self.pid)
                        return
        except OSError:
            pass
        if not got_gone and not self._closed:
            self.handle_eof(proc)

    def handle_eof(self, proc: subprocess.Popen | None = None) -> None:
        """감시 셸이 gone 없이 끝났을 때의 RECHECK 전이(state-machine.md 3.2)."""
        with self._lock:
            if self._closed:
                return
            if proc is not None and self._proc is not proc:
                return
            if self.state == 'STARTING_W':
                log.warning('wsl watch %s:%d: ended before alive', self.distro, self.pid)
                self.state = 'NONE'
                return
            if self.state != 'WATCHING':
                return
            self.state = 'RECHECK'
            self._recheck_flag = True
        log.info('recheck: wsl watcher ended without gone, checking distro %s', self.distro)
        running = self._running_fn(self.distro)
        with self._lock:
            if self._closed or self.state != 'RECHECK':
                return
            if running is False:
                log.info('recheck: distro %s not running -> owner gone', self.distro)
                self.state = 'GONE'
                return
            if running is True and self.restarts < WSL_MAX_RESTARTS:
                self.restarts += 1
                log.info('recheck: restarting wsl watcher (%d/%d)', self.restarts, WSL_MAX_RESTARTS)
            else:
                log.warning('recheck: fallback to NONE (running=%s, restarts=%d)', running, self.restarts)
                self.state = 'NONE'
                return
        self._spawn()

    def poll(self) -> tuple[str, bool]:
        with self._lock:
            rechecked = self._recheck_flag
            self._recheck_flag = False
            if self.state == 'STARTING_W' and self.clock() - self._start_t >= WATCH_START_TIMEOUT_S:
                log.warning('wsl watch %s:%d: start timeout', self.distro, self.pid)
                proc = self._proc
                self._proc = None
                self.state = 'NONE'
            else:
                proc = None
            state = self.state
        if proc is not None:
            self._terminate(proc)
        return state, rechecked

    @staticmethod
    def _terminate(proc: subprocess.Popen | None) -> None:
        if proc and proc.poll() is None:
            try:
                proc.terminate()
            except OSError:
                pass

    def close(self) -> None:
        with self._lock:
            self._closed = True
            proc = self._proc
            self._proc = None
        self._terminate(proc)


def read_lease_file(path: Path) -> str | dict:
    """박동 파일 읽기: 'missing'(없음), 'error'(공유 위반·깨진 글), dict(내용)."""
    try:
        text = path.read_text(encoding='utf-8')
    except FileNotFoundError:
        return 'missing'
    except OSError:
        return 'error'
    try:
        data = json.loads(text)
    except ValueError:
        return 'error'
    return data if isinstance(data, dict) else 'error'


_UNSET = object()


class LeaseMonitor:
    """주인의 생사를 판단하는 순수 감시 객체(state-machine.md 3.1). tkinter 없이 시계를 주입해 시험한다."""

    def __init__(
        self,
        read_lease: Callable[[], str | dict],
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.read_lease = read_lease
        self.clock = clock
        start = clock()
        self.seen: float = start
        self.last: int | None = None
        self.tick: float = start
        self.missing: int = 0
        self.forgiven: object = _UNSET
        self.started_seen: bool = False
        self.max_gap: float = 0.0

    def step(self, watcher_state: str = 'NONE', rechecked: bool = False, in_recheck_restart: bool = False) -> str:
        """감시 루프 한 번. 돌려주는 값: 'ok', 'new_beat', 'confirmed', 'expired'."""
        now = self.clock()
        # 1. W
        if watcher_state == 'GONE':
            self.tick = now
            return 'confirmed'
        if rechecked:
            self.seen = now

        # 2. 박동 파일 읽기
        got_first_new = False
        res = self.read_lease()
        if res == 'error':
            pass
        elif res == 'missing':
            self.missing += 1
            if self.missing >= 2:
                self.tick = now
                return 'confirmed'
        elif isinstance(res, dict):
            self.missing = 0
            if res.get('end') is True:
                self.tick = now
                return 'confirmed'
            seq = res.get('seq')
            if isinstance(seq, (int, float)) and not isinstance(seq, bool):
                seq_i = int(seq)
                if self.last is None:
                    # 시작할 때 있던 값은 기준값만 적고 seen은 그대로 둔다
                    self.last = seq_i
                elif seq_i != self.last:
                    gap = now - self.seen
                    if self.started_seen and gap > self.max_gap:
                        self.max_gap = gap
                    self.last = seq_i
                    self.seen = now
                    if not self.started_seen:
                        self.started_seen = True
                        got_first_new = True

        # 3. 절전 유예 (같은 seq에는 한 번만)
        if now - self.tick > SLEEP_GAP_S and self.forgiven != self.last:
            self.seen = now
            self.forgiven = self.last
        self.tick = now

        if got_first_new:
            return 'new_beat'

        # 4. 박동 만료
        long_watch = watcher_state in ('WATCHING', 'RECHECK') or (watcher_state == 'STARTING_W' and in_recheck_restart)
        limit = LEASE_TIMEOUT_WATCHING_S if long_watch else LEASE_TIMEOUT_NO_WATCH_S
        if now - self.seen >= limit:
            return 'expired'

        return 'ok'


def pos_key(folder: str) -> str:
    """작업 폴더 위치 열쇠: 경로를 소문자로, \\를 /로 바꾼 것의 SHA-1 앞 16자."""
    normalized = folder.replace('\\', '/').lower()
    return hashlib.sha1(normalized.encode('utf-8')).hexdigest()[:16]


def _on_screen(x: int, y: int, w: int, h: int, sw: int, sh: int) -> bool:
    return -w // 2 < x < sw - w // 2 and 0 <= y < sh - h // 3


def choose_initial_pos(
    pos_arg: tuple[int, int] | None,
    folder_pos: dict | None,
    legacy_pos: dict | None,
    w: int,
    h: int,
    sw: int,
    sh: int,
    k: float,
) -> tuple[int, int]:
    """처음 자리 고르기: --pos > pos/<열쇠>.json > pet_pos.json > 화면 오른쪽 아래. 화면 밖이면 기본 자리."""
    default = (sw - w - round(30 * k), sh - h - round(70 * k))
    if pos_arg is not None:
        px, py = pos_arg
        if -w // 2 < px < sw - w // 2 and -h // 3 < py < sh - h // 3:
            return px, max(0, py)
        return default
    for candidate in (folder_pos, legacy_pos):
        if isinstance(candidate, dict) and isinstance(candidate.get('x'), int) and isinstance(candidate.get('y'), int):
            old_h = candidate['h'] if isinstance(candidate.get('h'), int) else round(OLD_H * k)
            py = max(0, candidate['y'] + old_h - h)
            if _on_screen(candidate['x'], py, w, h, sw, sh):
                return candidate['x'], py
    return default


def truncate_label(text: str, max_px: int, measure: Callable[[str], int]) -> str:
    """이름표 글이 max_px를 넘으면 말줄임(…)으로 줄인다."""
    if not text or measure(text) <= max_px:
        return text
    ellipsis = '…'
    if measure(ellipsis) > max_px:
        return ellipsis
    lo, hi = 0, len(text)
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if measure(text[:mid] + ellipsis) <= max_px:
            lo = mid
        else:
            hi = mid - 1
    return text[:lo] + ellipsis


def cleanup_stale_files(
    bridge: Path,
    my_owner: str,
    now_s: float | None = None,
    has_lock_fn: Callable[[str], bool] = owner_lock_exists,
    max_age_s: float = STALE_FILE_AGE_S,
) -> list[str]:
    """1시간이 넘은 주인별 파일과 임시 파일을 지운다. 자기 <d>와 살아 있는 잠금의 <d>는 지우지 않는다."""
    if now_s is None:
        now_s = time.time()
    removed: list[str] = []
    try:
        entries = list(bridge.iterdir())
    except OSError:
        return removed
    lock_cache: dict[str, bool] = {}
    for path in entries:
        if not path.is_file():
            continue
        name = path.name
        owner = ''
        m = OWNER_FILE_RE.match(name)
        if m:
            owner = m.group(2)
        elif name.endswith('.tmp'):
            tm = TMP_OWNER_RE.search(name)
            if tm:
                owner = tm.group(1)
        else:
            continue
        if owner and owner == my_owner:
            continue
        if owner:
            if owner not in lock_cache:
                lock_cache[owner] = has_lock_fn(owner)
            if lock_cache[owner]:
                continue
        try:
            if now_s - path.stat().st_mtime > max_age_s:
                path.unlink(missing_ok=True)
                removed.append(name)
        except OSError:
            pass
    return removed


def verdict_key(verdict, line) -> str:
    """판정을 가리는 열쇠: 코드, 제목, 대상 줄. 판정이 없으면 빈 값."""
    if not isinstance(verdict, dict):
        return ''
    return f"{verdict.get('code')}:{verdict.get('title')}:{line or ''}"


def verdict_news(last: str, key: str, online: bool, quiet: bool) -> tuple[bool, str]:
    """판정을 알릴지와 새로 기억할 판정. 연결이 끊긴 동안은 기억을 바꾸지 않는다."""
    if not online:
        return False, last
    known = key == last
    return bool(key) and not known and not quiet, key


def request_next(req: dict | None, state: dict | None, now_mono_ms: float) -> str:
    """이 피킷이 쓴 부탁을 어떻게 할지: 'keep' 또는 'drop'(처리됐거나 피킷 시계로 2분이 지남)."""
    if not req:
        return 'keep'
    if now_mono_ms - req['at'] >= REQUEST_MS:
        return 'drop'
    if isinstance(state, dict) and state.get('handled') == req['id']:
        return 'drop'
    return 'keep'


def write_file(path: Path, text: str, tries: int = 10) -> bool:
    """읽는 쪽이 일부만 쓰인 파일을 보지 않도록 임시 파일에 쓰고 이름을 바꾼다.
    Windows에서 확장이 그 파일을 읽는 중이면 이름 바꾸기가 거절되므로 30ms 간격으로 다시 한다. 끝내 못 바꾸면 False."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f'{path.name}.{os.getpid()}.tmp')
    tmp.write_text(text, encoding='utf-8')
    for attempt in range(tries):
        try:
            os.replace(tmp, path)
            return True
        except OSError as err:
            if attempt == tries - 1:
                log.warning('write %s: %s', path.name, err)
            else:
                time.sleep(0.03)
    try:
        tmp.unlink(missing_ok=True)
    except OSError:
        pass
    return False


def turned_off() -> bool:
    """자동으로 띄우지 않기가 켜져 있는지 (pet_off.json)."""
    data = read_json(BRIDGE / 'pet_off.json')
    return isinstance(data, dict) and data.get('off') is True


def spawn_detached(args: list[str]) -> subprocess.Popen:
    flags = 0x00000008 | 0x00000200 if sys.platform == 'win32' else 0  # DETACHED_PROCESS | NEW_PROCESS_GROUP
    return subprocess.Popen(args, creationflags=flags, close_fds=True, stdin=subprocess.DEVNULL,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def dpi_aware() -> None:
    if sys.platform == 'win32':
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(2)
        except Exception:  # noqa: BLE001 (오래된 윈도우)
            pass


def load_font() -> None:
    """주아체를 이 프로그램 안에서만 쓰게 올린다 (윈도우에 설치하지 않음)."""
    if sys.platform != 'win32' or not FONT_FILE.exists():
        return
    try:
        local = Path(tempfile.gettempdir()) / 'peekit' / FONT_FILE.name
        local.parent.mkdir(parents=True, exist_ok=True)
        if not local.exists() or local.stat().st_size != FONT_FILE.stat().st_size:
            shutil.copyfile(FONT_FILE, local)
        ctypes.windll.gdi32.AddFontResourceExW(str(local), 0x10, 0)  # FR_PRIVATE
    except Exception as err:  # noqa: BLE001
        log.warning('font: %s', err)


def read_json(path: Path):
    try:
        return json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return None


def now_ms() -> float:
    return time.time() * 1000


def mono_ms() -> float:
    return time.monotonic() * 1000


class Pet:
    """__init__은 숨긴 창만 만든다. 주인별 잠금을 얻은 뒤 start()가 창을 보이고 돌기 시작한다."""

    def __init__(self, args: PetArgs) -> None:
        self.args = args
        self.owner = args.owner
        self.has_lock = False
        self.exit_reason = ''
        self.exit_written = False
        self.closing = False
        self.last_x = 0
        self.last_y = 0

        self.root = tk.Tk()
        self.root.withdraw()
        self.root.title('피킷')
        self.root.overrideredirect(True)
        self.root.attributes('-topmost', True)
        self.root.configure(bg=KEY)
        try:
            self.root.attributes('-transparentcolor', KEY)
        except tk.TclError:
            pass
        self.k = self.root.winfo_fpixels('1i') / 96.0
        self.px = max(3, round(5 * self.k))
        self.w, self.h = round(470 * self.k), round(PET_H * self.k)
        self.c = tk.Canvas(self.root, width=self.w, height=self.h, bg=KEY, highlightthickness=0, bd=0)
        self.c.pack()

        family = 'Jua' if 'Jua' in tkfont.families(self.root) else 'Malgun Gothic'
        self.f_text = tkfont.Font(root=self.root, family=family, size=14)
        self.f_btn = tkfont.Font(root=self.root, family=family, size=13)
        self.f_small = tkfont.Font(root=self.root, family=family, size=10)
        self.f_small_b = tkfont.Font(root=self.root, family=family, size=10, weight='bold')
        log.info('start font=%s scale=%.2f bridge=%s', family, self.k, BRIDGE)

        self.sprites: dict = {}
        self.sprites_mtime = 0.0
        self.state: dict | None = read_json(owner_file(BRIDGE, 'win', self.owner))
        self.folder: str = str((self.state or {}).get('folder') or '')
        self.place_initial()

        self.hover = False
        self.bubble: str | None = None  # ask, offline, wait, timeout, done, on, said, stopped
        self.bubble_until = 0.0
        self.said = ''
        self.wait_since = 0.0
        self.wait_for = WAIT_S
        self.awake_until = 0.0
        self.last_verdict = ''
        self.first_poll = True
        self.last_tokens = 0
        self.last_usd = 0.0
        self.coin_text = ''
        self.drag: tuple[int, int, int, int] | None = None
        self.moved = False
        self.t0 = time.time()

        self.pressed: tuple[str, str] | None = None
        self.c.bind('<ButtonPress-1>', self.on_press)
        self.c.bind('<B1-Motion>', self.on_drag)
        self.c.bind('<ButtonRelease-1>', self.on_release)
        self.c.bind('<Motion>', self.on_motion)
        self.c.bind('<Leave>', lambda e: self.set_hover(False))
        self.c.bind('<Button-3>', self.on_right)
        self.menu = tk.Menu(self.root, tearoff=0)
        self.menu.add_command(label='말풍선 닫기', command=self.close_bubble)
        self.menu.add_command(label='이번만 닫기', command=self.close_once)
        self.menu.add_command(label='자동으로 띄우지 않기', command=self.quit)
        self.version = pet_version()
        self.tried_versions: set[str] = set()
        self.replacing = ''
        self.replace_until = 0.0
        self.candidate: subprocess.Popen | None = None
        self.request: dict | None = None
        self.pet_seq = 0

    def place_initial(self) -> None:
        sw, sh = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
        folder_pos = read_json(BRIDGE / 'pos' / f'{pos_key(self.folder)}.json') if self.folder else None
        legacy_pos = read_json(BRIDGE / 'pet_pos.json')
        x, y = choose_initial_pos(self.args.pos, folder_pos, legacy_pos, self.w, self.h, sw, sh, self.k)
        self.last_x, self.last_y = x, y
        self.root.geometry(f'{self.w}x{self.h}+{x}+{y}')

    def current_pos(self) -> tuple[int, int]:
        try:
            self.last_x = int(self.root.winfo_x())
            self.last_y = int(self.root.winfo_y())
        except Exception:  # noqa: BLE001
            pass
        return self.last_x, self.last_y

    def start(self) -> None:
        self.has_lock = True
        self.place_initial()
        self.root.deiconify()
        x, y = self.current_pos()
        log.info('show x=%d y=%d', x, y)
        self.poll()
        self.frame()
        self.beat()
        self.root.after(CLEANUP_INTERVAL_MS, self.periodic_cleanup)

    def periodic_cleanup(self) -> None:
        if self.closing:
            return
        try:
            if self.has_lock:
                cleanup_stale_files(BRIDGE, self.owner)
        except Exception as err:  # noqa: BLE001
            log.warning('cleanup: %s', err)
        try:
            self.root.after(CLEANUP_INTERVAL_MS, self.periodic_cleanup)
        except tk.TclError:
            pass

    # ---------- 확장과 주고받기 ----------
    def write_path(self, path: Path, data: dict) -> bool:
        try:
            return write_file(path, json.dumps(data))
        except OSError as err:
            log.warning('write %s: %s', path.name, err)
            return False

    def write_owner(self, kind: str, data: dict) -> bool:
        return self.write_path(owner_file(BRIDGE, kind, self.owner), data)

    def beat(self) -> None:
        """1초마다 pet.<d>.json에 신호를 쓴다(잠금을 쥔 피킷만)."""
        if self.closing or not self.has_lock:
            return
        self.pet_seq += 1
        x, y = self.current_pos()
        self.write_owner('pet', {'seq': self.pet_seq, 'pid': os.getpid(), 'v': self.version, 'x': x, 'y': y})
        try:
            self.root.after(1000, self.beat)
        except tk.TclError:
            pass

    def end_candidate(self) -> None:
        """교체로 띄운 새 피킷이 아직 돌면 끝낸다."""
        if self.candidate and self.candidate.poll() is None:
            try:
                self.candidate.terminate()
            except OSError as err:
                log.warning('end candidate: %s', err)
        self.candidate = None

    def finish(self, reason: str) -> None:
        """주인별 잠금을 쥔 피킷의 정상 종료 경로."""
        if self.closing:
            return
        self.closing = True
        self.exit_reason = reason
        self.end_candidate()
        if self.has_lock and not self.exit_written:
            x, y = self.current_pos()
            self.write_owner('pet', {'exit': reason, 'x': x, 'y': y})
            self.exit_written = True
        if self.has_lock:
            try:
                owner_file(BRIDGE, 'request', self.owner).unlink(missing_ok=True)
            except OSError:
                pass
        remove_own_replacing(BRIDGE, self.owner, os.getpid())
        try:
            self.root.destroy()
        except tk.TclError:
            pass

    def close_once(self) -> None:
        """이번만 닫기: pet.<d>.json에 exit: closed를 쓴 뒤 끝난다. 못 쓰면 닫지 않는다."""
        x, y = self.current_pos()
        if self.write_owner('pet', {'exit': 'closed', 'x': x, 'y': y}):
            self.exit_written = True
            self.finish('closed')

    def quit(self) -> None:
        """자동으로 띄우지 않기: pet_off.json을 쓴 뒤 exit: off로 끝난다. 못 쓰면 닫지 않는다."""
        if self.write_path(BRIDGE / 'pet_off.json', {'off': True, 'at': now_ms()}):
            x, y = self.current_pos()
            self.write_owner('pet', {'exit': 'off', 'x': x, 'y': y})
            self.exit_written = True
            self.finish('off')

    def maybe_replace(self) -> None:
        """주인 창 파일의 plugin.version이 자기 버전과 다르면(높든 낮든) 그 버전 스크립트로 바꿔 띄운다."""
        plugin = (self.state or {}).get('plugin') if self.online() else None
        target = should_replace(plugin, self.version, self.tried_versions)
        if not target:
            return
        version, script = target
        self.tried_versions.add(version)
        self.replacing = version
        try:
            if not Path(script).is_file():
                raise OSError(f'no script {script}')
            x, y = self.current_pos()
            spawn_args = replace_spawn_args(
                sys.executable, script, self.owner,
                self.args.owner_pid, self.args.owner_wsl, os.getpid(), x, y,
            )
            self.candidate = spawn_detached(spawn_args)
        except OSError as err:
            log.warning('replace %s: %s', version, err)
            return
        log.info('replace %s -> %s: waiting for the new pet', self.version, version)
        self.replace_until = time.monotonic() + REPLACE_WAIT_S

    def check_replace(self) -> None:
        """새 피킷이 replacing.<d>.json으로 답하면 끝난다. 마감까지 답이 없으면 이 피킷이 남는다."""
        if not self.replace_until:
            return
        if replace_acked(read_json(owner_file(BRIDGE, 'replacing', self.owner)), os.getpid()):
            log.info('replaced by the new pet')
            self.finish('replaced')
        elif time.monotonic() > self.replace_until:
            log.warning('replace %s: no answer, staying', self.replacing)
            self.replace_until = 0.0
            self.end_candidate()

    def online(self) -> bool:
        return isinstance(self.state, dict) and bool(self.state)

    def watching(self) -> bool:
        return self.online() and self.state.get('mode') in ('watching', 'checking')

    def poll(self) -> None:
        if self.closing:
            return
        try:
            data = read_json(owner_file(BRIDGE, 'win', self.owner))
            if isinstance(data, dict):
                self.state = data
                if isinstance(data.get('folder'), str) and data['folder']:
                    self.folder = data['folder']
            sp = owner_file(BRIDGE, 'sprites', self.owner)
            if sp.exists() and sp.stat().st_mtime != self.sprites_mtime:
                sdata = read_json(sp)
                if isinstance(sdata, dict) and isinstance(sdata.get('moods'), dict):
                    self.sprites = sdata['moods']
                    self.sprites_mtime = sp.stat().st_mtime
            self.after_poll()
            self.follow_request(mono_ms())
            self.check_replace()
            if not self.closing and not self.replace_until:
                self.maybe_replace()
        except Exception as err:  # noqa: BLE001
            log.warning('poll: %s', err)
        if not self.closing:
            try:
                self.root.after(400, self.poll)
            except tk.TclError:
                pass

    def after_poll(self) -> None:
        t = time.time()
        if self.bubble == 'wait':
            if self.watching():
                self.show('done', 3.5)
            elif t - self.wait_since > self.wait_for:
                self.show('timeout')
        v = (self.state or {}).get('verdict') if self.online() else None
        key = verdict_key(v, (self.state or {}).get('line'))
        tokens, usd = self.saved_tokens(), self.saved_usd()
        quiet = self.first_poll or self.bubble in ('ask', 'wait')
        announce, self.last_verdict = verdict_news(self.last_verdict, key, self.online(), quiet)
        if announce:
            line = (self.state or {}).get('line') or ''
            got = max(0, tokens - self.last_tokens)
            self.said = f"{v.get('code')}  {v.get('title')}\n" + (f'{got:,} 토큰을 절약했어요!' if got else line)
            gained = max(0.0, usd - self.last_usd)
            self.coin_text = f'+${gained:.3f}' if 0 < gained < 1 else (f'+${gained:.2f}' if gained else '')
            self.show('said', 6)
        if self.online():
            self.last_tokens, self.last_usd = tokens, usd
            self.first_poll = False

    def send(self, action: str) -> None:
        """주인별 request.<d>.json에 부탁을 쓴다."""
        req_id = uuid.uuid4().hex
        self.request = {'id': req_id, 'action': action, 'at': mono_ms()}
        self.write_owner('request', {'id': req_id, 'action': action})
        log.info('request %s', action)

    def follow_request(self, now_mono_ms: float) -> None:
        step = request_next(self.request, self.state, now_mono_ms)
        if step == 'drop':
            try:
                owner_file(BRIDGE, 'request', self.owner).unlink(missing_ok=True)
                self.request = None
            except OSError as err:
                log.warning('drop request: %s', err)

    # ---------- 말풍선 ----------
    def show(self, kind: str, seconds: float = 0) -> None:
        self.bubble = kind
        self.bubble_until = time.time() + seconds if seconds else 0

    def close_bubble(self) -> None:
        self.bubble = None

    def click(self) -> None:
        self.awake_until = time.time() + AWAKE_S
        if self.bubble:
            self.close_bubble()
        elif self.watching():
            self.show('on')
        else:
            self.show('ask')

    def buttons(self) -> list[tuple[str, str, str]]:
        b = self.bubble
        if b == 'ask':
            return [('예', 'use', 'primary'), ('아니요', 'close', 'secondary')]
        if b in ('offline', 'timeout'):
            return [('알겠어요', 'close', 'secondary')]
        if b == 'on':
            return [('닫기', 'close', 'primary'), ('사용 중지', 'stop', 'secondary')]
        return []

    def saved_usd(self) -> float:
        sv = (self.state or {}).get('savings') or {}
        n = sv.get('usd') if isinstance(sv, dict) else 0
        return float(n) if isinstance(n, (int, float)) and n > 0 else 0.0

    def saved_tokens(self) -> int:
        sv = (self.state or {}).get('savings') or {}
        n = sv.get('tokens') if isinstance(sv, dict) else 0
        return int(n) if isinstance(n, (int, float)) and n > 0 else 0

    def text(self) -> str:
        if self.bubble == 'on':
            line = (self.state or {}).get('line') or '사용 중이에요'
            tokens = self.saved_tokens()
            return f'{line}\n지금까지 {tokens:,} 토큰을 절약했어요' if tokens else line
        if self.bubble == 'said':
            return self.said
        return LINES.get(self.bubble or '', '')

    def hit(self, x: int, y: int) -> tuple[str, str]:
        """그 자리에 있는 것: ('btn', 할 일) / ('pet', '') / ('', ''). 이름표는 클릭을 가로채지 않는다."""
        for i in reversed(self.c.find_overlapping(x, y, x, y)):
            tags = self.c.gettags(i)
            act = next((t[4:] for t in tags if t.startswith('act:')), None)
            if act is not None:
                return 'btn', act
            if 'pet' in tags:
                return 'pet', ''
        return '', ''

    def act(self, act: str) -> None:
        self.awake_until = time.time() + AWAKE_S
        if act == 'use':
            self.send('use')
            self.wait_since = time.time()
            self.wait_for = WAIT_S
            self.show('wait')
        elif act == 'stop':
            self.send('stop')
            self.show('stopped', 3)
        else:
            self.close_bubble()

    # ---------- 마우스 ----------
    def set_hover(self, on: bool) -> None:
        self.hover = on

    def on_press(self, e) -> None:
        self.pressed = self.hit(e.x, e.y)
        if self.pressed[0] == 'pet':
            self.drag = (e.x_root, e.y_root, self.root.winfo_x(), self.root.winfo_y())
            self.moved = False

    def on_drag(self, e) -> None:
        if not self.drag:
            return
        x0, y0, wx, wy = self.drag
        dx, dy = e.x_root - x0, e.y_root - y0
        if abs(dx) + abs(dy) > 4:
            self.moved = True
        if self.moved:
            nx, ny = wx + dx, wy + dy
            self.last_x, self.last_y = nx, ny
            self.root.geometry(f'+{nx}+{ny}')

    def on_release(self, e) -> None:
        kind, act = self.pressed or ('', '')
        self.pressed = None
        if kind == 'pet':
            if self.drag and not self.moved:
                self.click()
            elif self.drag and self.moved:
                x, y = self.current_pos()
                if self.folder:
                    self.write_path(BRIDGE / 'pos' / f'{pos_key(self.folder)}.json', {'x': x, 'y': y, 'h': self.h})
        elif kind == 'btn' and self.hit(e.x, e.y) == ('btn', act):
            self.act(act)
        self.drag = None

    def on_motion(self, e) -> None:
        kind, _ = self.hit(e.x, e.y)
        self.set_hover(kind == 'pet')
        self.c.config(cursor='hand2' if kind == 'btn' else '')

    def on_right(self, e) -> None:
        if self.hit(e.x, e.y)[0] == 'pet':
            self.on_menu(e)

    def on_menu(self, e) -> None:
        self.menu.tk_popup(e.x_root, e.y_root)

    # ---------- 그리기 ----------
    def mood(self) -> str:
        if self.hover:
            return 'smile'
        if not self.online():
            return 'idle' if time.time() < self.awake_until else 'sleep'
        return str((self.state or {}).get('mood') or 'idle')

    def pixels(self, x0: int, y0: int, cells, fill: str, ink: str, u: int, tags=()) -> None:
        rows: dict[int, list[int]] = {}
        for cx, cy in cells:
            rows.setdefault(cy, []).append(cx)
        for cy, xs in rows.items():
            xs.sort()
            i = 0
            while i < len(xs):
                cx = xs[i]
                edge = lambda q: not ((q - 1, cy) in cells and (q + 1, cy) in cells and (q, cy - 1) in cells and (q, cy + 1) in cells)  # noqa: E731
                kind = edge(cx)
                n = 1
                while i + n < len(xs) and xs[i + n] == cx + n and edge(cx + n) == kind:
                    n += 1
                self.c.create_rectangle(x0 + cx * u, y0 + cy * u, x0 + (cx + n) * u, y0 + (cy + 1) * u,
                                        fill=ink if kind else fill, width=0, tags=tags)
                i += n

    @staticmethod
    def box_cells(wu: int, hu: int, round2: bool = True) -> set:
        cut = set()
        for (a, b) in ([(0, 0), (0, 1), (1, 0)] if round2 else [(0, 0)]):
            cut |= {(a, b), (wu - 1 - a, b), (a, hu - 1 - b), (wu - 1 - a, hu - 1 - b)}
        return {(x, y) for x in range(wu) for y in range(hu) if (x, y) not in cut}

    def draw_pet(self, ox: int, oy: int) -> tuple[int, int, int, int]:
        sp = self.sprites.get(self.mood()) or self.sprites.get('idle')
        p = self.px
        if not sp:
            r = round(40 * self.k)
            self.c.create_rectangle(ox, oy, ox + 2 * r, oy + 2 * r, fill='#fff6e6', outline=BLACK, width=3, tags=('pet',))
            self.c.create_text(ox + r, oy + r, text='피킷', font=self.f_btn, fill=BLACK, tags=('pet',))
            return ox, oy, ox + 2 * r, oy + 2 * r
        for x, y, n, col in sp['runs']:
            self.c.create_rectangle(ox + x * p, oy + y * p, ox + (x + n) * p, oy + (y + 1) * p, fill=col, width=0, tags=('pet',))
        x1, y1 = ox + sp['cols'] * p, oy + sp['rows'] * p
        self.c.create_rectangle(ox, oy, x1, y1, outline='', fill='', tags=('pet',))
        return ox, oy, x1, y1

    def draw_name_tag(self, pet_box: tuple[int, int, int, int]) -> None:
        """작업 폴더 이름표: 피킷 그림 바로 아래 가운데, 게이지와 같은 갈색 테두리의 크림색 알약."""
        name = str((self.state or {}).get('name') or '').strip()
        if not name:
            return
        k = self.k
        u = max(2, round(2 * k))
        pad_x = round(10 * k)
        pet_w = pet_box[2] - pet_box[0]
        max_pill_w = min(self.w - round(16 * k), max(pet_w + round(28 * k), round(148 * k)))
        label = truncate_label(name, max(20, max_pill_w - 2 * pad_x), self.f_small.measure)
        tw = self.f_small.measure(label)
        pill_w = min(max_pill_w, tw + 2 * pad_x)
        pill_h = round(22 * k)
        wu = max(6, -(-pill_w // u))
        hu = max(6, -(-pill_h // u))
        actual_w, actual_h = wu * u, hu * u
        cx = (pet_box[0] + pet_box[2]) // 2
        tx0 = max(round(4 * k), min(self.w - actual_w - round(4 * k), cx - actual_w // 2))
        ty0 = min(self.h - actual_h - round(2 * k), pet_box[3] + round(4 * k))
        self.pixels(tx0, ty0, self.box_cells(wu, hu, round2=False), BAR_LEFT, BAR_INK, u, tags=('tag',))
        self.c.create_text(tx0 + actual_w / 2, ty0 + actual_h / 2, text=label, font=self.f_small, fill=BAR_INK, tags=('tag',))

    def gauge_h(self) -> int:
        return round(58 * self.k)

    def draw_gauge(self, x: int, y: int, w: int, u: int) -> None:
        k = self.k
        self.c.create_text(x, y, text='이번 주 한도', anchor='nw', font=self.f_small_b, fill=BAR_INK)
        top = y + round(20 * k)
        wu, hu = w // u, 6
        self.pixels(x, top, self.box_cells(wu, hu, round2=False), BAR_LEFT, BAR_INK, u)
        iw = wu - 2
        used = round(iw * BAR_USED_PCT / 100)
        saved = round(iw * BAR_SAVED_PCT / 100)
        self.c.create_rectangle(x + u, top + u, x + (1 + used) * u, top + (hu - 1) * u, fill=BAR_USED, width=0)
        for r in range(hu - 2):
            c0 = 0
            while c0 < saved:
                light = ((c0 + r) // 2) % 2 == 0
                n = 1
                while c0 + n < saved and (((c0 + n + r) // 2) % 2 == 0) == light:
                    n += 1
                sx = x + (1 + used + c0) * u
                self.c.create_rectangle(sx, top + (1 + r) * u, sx + n * u, top + (2 + r) * u,
                                        fill=BAR_SAVED_LIGHT if light else BAR_SAVED, width=0)
                c0 += n
        ly = top + hu * u + round(4 * k)
        mid = lambda a, n: x + (1 + a) * u + n * u / 2  # noqa: E731
        self.c.create_text(mid(0, used), ly, text='사용량', anchor='n', font=self.f_small, fill=BAR_INK)
        self.c.create_text(mid(used, saved), ly, text='절약량', anchor='n', font=self.f_small_b, fill=BAR_SAVED_TEXT)
        self.c.create_text(mid(used + saved, iw - used - saved), ly, text='잔여량', anchor='n', font=self.f_small, fill=BAR_INK)

    def draw_bubble(self, pet_box: tuple[int, int, int, int]) -> None:
        k = self.k
        u = max(2, round(3 * k))
        pad, gap, bh = round(16 * k), round(12 * k), round(42 * k)
        bx1 = min(self.w - round(8 * k), pet_box[0] + round(120 * k))
        bx0 = max(round(8 * k), bx1 - round(330 * k))
        inner = bx1 - bx0 - 2 * pad
        tid = self.c.create_text(0, 0, text=self.text(), anchor='nw', width=inner, font=self.f_text, fill=BLACK)
        tb = self.c.bbox(tid)
        coins = self.bubble == 'said' and bool(self.coin_text)
        coin_h = round(34 * k) if coins else 0
        text_h = tb[3] - tb[1] + coin_h
        gauge = self.bubble in ('said', 'on') and self.saved_tokens() > 0
        body_h = text_h + (gap + self.gauge_h() if gauge else 0)
        btns = self.buttons()
        height = pad + body_h + (gap + bh if btns else 0) + pad
        tail_rows = 4
        by1 = pet_box[1] - round(8 * k) - tail_rows * u
        by0 = max(round(8 * k), by1 - height)
        wu, hu = (bx1 - bx0) // u, max(8, -(-height // u))
        cells = self.box_cells(wu, hu)
        tx = wu - 30
        for j in range(tail_rows):
            for x in range(tx + 2 * j, tx + 8):
                cells.add((x, hu + j))
        self.pixels(bx0, by0, cells, WHITE, BLACK, u)
        self.c.coords(tid, bx0 + pad, by0 + pad + coin_h)
        self.c.tag_raise(tid)
        if coins:
            coin = {(x, y) for y, row in enumerate(['..XX..', '.XXXX.', 'XXXXXX', 'XXXXXX', '.XXXX.', '..XX..'])
                    for x, ch in enumerate(row) if ch == 'X'}
            t = time.time() - self.t0
            for i in range(3):
                hop = -u if int((t * 3 + i) % 3) == 0 else 0
                self.pixels(bx0 + pad + i * 8 * u, by0 + pad + u + hop, coin, COIN, COIN_EDGE, u)
            badge_x = bx0 + pad + 26 * u
            tw = self.f_btn.measure(self.coin_text)
            self.c.create_rectangle(badge_x, by0 + pad, badge_x + tw + 4 * u, by0 + pad + 9 * u, fill=BADGE_BG, width=0)
            self.c.create_text(badge_x + 2 * u, by0 + pad + 4.5 * u, text=self.coin_text, anchor='w', font=self.f_btn, fill=BADGE_FG)
        if gauge:
            self.draw_gauge(bx0 + pad, by0 + pad + text_h + gap, inner, u)
        if not btns:
            return
        y = by0 + pad + body_h + gap
        bw = (inner - gap * (len(btns) - 1)) // len(btns)
        for i, (label, act, style) in enumerate(btns):
            x0 = bx0 + pad + i * (bw + gap)
            tags = ('btn', f'act:{act}')
            bwu, bhu = bw // u, bh // u
            primary = style == 'primary'
            shade = {(x, bhu - 1) for x in range(1, bwu - 1)}
            body = self.box_cells(bwu, bhu - 1, round2=False)
            self.pixels(x0, y, shade, BURGUNDY_DARK, BURGUNDY_DARK, u, tags)
            self.pixels(x0, y, body, BURGUNDY if primary else WHITE, BURGUNDY_DARK if primary else BURGUNDY, u, tags)
            self.c.create_text(x0 + bwu * u / 2, y + (bhu - 1) * u / 2, text=label, font=self.f_btn,
                               fill=WHITE if primary else BURGUNDY, tags=tags)

    def frame(self) -> None:
        if self.closing:
            return
        try:
            if self.bubble and self.bubble_until and time.time() > self.bubble_until:
                self.close_bubble()
            self.c.delete('all')
            t = time.time() - self.t0
            bob = round(4 * self.k * math.sin(t * 2.4))
            sp = self.sprites.get('idle')
            cols = sp['cols'] if sp else 16
            rows = sp['rows'] if sp else 16
            ox = self.w - cols * self.px - round(14 * self.k)
            oy = self.h - round(TAG_H * self.k) - rows * self.px - round(14 * self.k) + bob
            box = self.draw_pet(ox, oy)
            self.draw_name_tag(box)
            if self.bubble:
                self.draw_bubble(box)
        except Exception as err:  # noqa: BLE001
            log.warning('frame: %s', err)
        if not self.closing:
            try:
                self.root.after(50, self.frame)
            except tk.TclError:
                pass

    def run(self) -> None:
        self.root.mainloop()


def make_watcher(args: PetArgs, pet_start_ms: float):
    if args.owner_wsl:
        distro, pid, start_val = args.owner_wsl
        return WslWatcher(distro, pid, start_val)
    if args.owner_pid:
        return WindowsWatcher(args.owner_pid, pet_start_ms)
    return NullWatcher()


def cleanup_legacy() -> list[int]:
    """이전 설계(0.5.x 브리지 + 옛 .peekit-desktop)의 살아 있는 피킷을 끝내고 설정을 옮긴다."""
    legacy = legacy_bridges()
    folders = [BRIDGE, *legacy]
    ended = [pid for pid, at in legacy_pids(folders, now_ms()) if end_pet(pid, at)]
    if ended:
        log.info('ended legacy pets %s', ended)
    try:
        migrate(BRIDGE, legacy)
    except OSError as err:
        log.warning('migrate: %s', err)
    return ended


def main() -> None:
    """시작 순서(state-machine.md 3, 4절):
    인자 해석 -> (--cleanup이면 이전 피킷 정리만) -> --owner 검증 -> 이전 피킷 정리
    -> 감시 스레드 시작(새 박동 + W 확인 전에는 창을 보이지 않음)
    -> (--replace면 숨긴 창 + replacing.<d>.json) -> 주인별 잠금(PeekItPet.<d>)
    -> 남은 파일 정리 -> (--auto이고 꺼져 있으면 끝) -> 창 보이기 -> 종료 정리.
    """
    args = parse_args(sys.argv[1:])
    setup_log(args.owner)
    if args.cleanup:
        cleanup_legacy()
        return
    if not valid_owner(args.owner):
        log.warning('missing or invalid --owner: %r', args.owner)
        return

    pet_start_ms = now_ms()
    cleanup_legacy()

    lease_path = owner_file(BRIDGE, 'lease', args.owner)
    monitor = LeaseMonitor(lambda: read_lease_file(lease_path))
    watcher = make_watcher(args, pet_start_ms)

    ready_event = threading.Event()
    stop_monitor = threading.Event()
    done_event = threading.Event()
    exit_reason: list[str] = []
    pet_ref: list[Pet | None] = [None]
    watcher_started = False

    def monitor_loop() -> None:
        nonlocal watcher_started
        while not stop_monitor.is_set():
            w_state, rechecked = watcher.poll() if watcher_started else ('NONE', False)
            in_recheck = isinstance(watcher, WslWatcher) and watcher.restarts > 0
            res = monitor.step(w_state, rechecked=rechecked, in_recheck_restart=in_recheck)
            if res == 'new_beat' and not watcher_started:
                watcher_started = True
                watcher.start()
                w_state, _ = watcher.poll()
                if w_state == 'GONE':
                    res = 'confirmed'
            if res in ('confirmed', 'expired'):
                reason = 'owner' if res == 'confirmed' else 'lease'
                exit_reason.append(reason)
                ready_event.set()
                p = pet_ref[0]
                if p is not None and p.has_lock:
                    try:
                        p.root.after(0, lambda r=reason: p.finish(r))
                    except Exception:  # noqa: BLE001
                        pass
                    if not done_event.wait(FORCE_EXIT_WAIT_S):
                        log.warning('main loop stuck, forcing exit reason=%s max_gap=%.2fs', reason, monitor.max_gap)
                        if not p.exit_written:
                            write_file(
                                owner_file(BRIDGE, 'pet', args.owner),
                                json.dumps({'exit': reason, 'x': p.last_x, 'y': p.last_y}),
                            )
                        try:
                            owner_file(BRIDGE, 'request', args.owner).unlink(missing_ok=True)
                        except OSError:
                            pass
                        watcher.close()
                        os._exit(0)
                return
            if monitor.started_seen and watcher_started and w_state in ('WATCHING', 'NONE'):
                ready_event.set()
            stop_monitor.wait(MONITOR_INTERVAL_S)

    thread = threading.Thread(target=monitor_loop, daemon=True)
    thread.start()

    pet: Pet | None = None
    has_lock = False
    try:
        ready_event.wait()
        if exit_reason:
            log.info('startup gate failed: reason=%s', exit_reason[0])
            return

        if args.replace:
            dpi_aware()
            load_font()
            try:
                pet = Pet(args)
                pet_ref[0] = pet
            except Exception as err:  # noqa: BLE001
                log.warning('replace window: %s', err)
                return
            if exit_reason:
                return
            write_file(owner_file(BRIDGE, 'replacing', args.owner), json.dumps({'pid': os.getpid(), 'for': args.replace}))

        wait_s = REPLACE_WAIT_S if args.replace else 0
        if not acquire_owner_lock(args.owner, wait_s, should_abort=lambda: bool(exit_reason)):
            remove_own_replacing(BRIDGE, args.owner, os.getpid())
            return
        has_lock = True

        if exit_reason:
            return

        cleanup_stale_files(BRIDGE, args.owner)

        if args.auto and turned_off():
            log.info('launched automatically while turned off: exit')
            return

        if pet is None:
            dpi_aware()
            load_font()
            pet = Pet(args)
            pet_ref[0] = pet

        if exit_reason:
            return

        pet.start()
        pet.run()
    finally:
        stop_monitor.set()
        if pet is not None and not pet.closing:
            if has_lock and exit_reason and not pet.exit_written:
                x, y = pet.current_pos()
                write_file(owner_file(BRIDGE, 'pet', args.owner), json.dumps({'exit': exit_reason[0], 'x': x, 'y': y}))
                pet.exit_written = True
                try:
                    owner_file(BRIDGE, 'request', args.owner).unlink(missing_ok=True)
                except OSError:
                    pass
            try:
                pet.end_candidate()
                pet.root.destroy()
            except Exception:  # noqa: BLE001
                pass
        if not has_lock:
            remove_own_replacing(BRIDGE, args.owner, os.getpid())
        watcher.close()
        reason = (pet.exit_reason if pet and pet.exit_reason else (exit_reason[0] if exit_reason else 'done'))
        log.info('exit reason=%s max_gap=%.2fs', reason, monitor.max_gap)
        done_event.set()


if __name__ == '__main__':
    main()
