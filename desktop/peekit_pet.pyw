"""바탕화면 피킷: 윈도우 바탕화면에 둥둥 떠다니는 피킷.

- 마우스를 올리면 웃고, 누르면 말풍선이 뜬다: "피킷을 사용하실건가요?" [예] [아니요]
- 예를 누르면 Claude Code 확장(peekit)이 연결하고 사용하기를 켠다. 입력창 위 띠에 피킷이 뜬다.
- 확장에서 판정이 나오면 표정이 바뀌고 말풍선으로 알려 준다.
- 끌어서 옮기고, 오른쪽 클릭으로 이번만 닫거나 자동으로 띄우지 않게 한다.

확장과는 Windows 사용자 상태 폴더의 peekit\\desktop 폴더(브리지)의 파일로 이야기한다.
플러그인 버전마다 설치 폴더가 달라도 브리지는 하나다.
  win.<창 ID>.json 화면이 붙은 확장 창마다 쓰는 지금 상태. 이 프로그램이 그 가운데 짝 하나를 고른다
  sprites.json 짝인 확장이 쓰는 피킷 그림
  request.json 이 프로그램이 쓰는 부탁 (use, stop)과 처리할 창(owner)
  pet.json     이 프로그램이 2초마다 쓰는 떠 있다는 표시 (시각, 프로세스 번호, 버전, 고른 짝). 이번만 닫으면 closed가 붙는다
  replacing.json 새 버전 피킷이 옛 피킷에게 보내는 답 (나 떴으니 끝나도 된다)
확장이 저절로 띄우면 --auto가 붙는다. 그때 자동으로 띄우지 않기가 켜져 있으면 바로 끝난다.
윈도우 파이썬(tkinter)으로 돈다. 확장의 /peekit 바탕화면 명령이 이 파일을 켠다.

버전이 바뀔 때:
- 이 기능 전 버전은 설치 폴더 안 .peekit-desktop을 썼다. 처음 뜰 때 그 폴더의 위치와 꺼짐 설정을 한 번 옮겨 오고,
  그 폴더로 떠 있는 옛 피킷을 끝낸다.
- 짝 창 파일의 plugin.version이 이 피킷보다 높으면 그 버전의 스크립트(plugin.script)를 --replace로 띄운다.
  새 피킷이 replacing.json으로 답하면 끝나고, 10초 안에 답이 없으면 그대로 남는다(그 버전은 다시 시도하지 않음).
상태와 전이는 specs/009-plugin-lifecycle/state-machine.md의 7절을 따른다.
"""

import ctypes
import json
import logging
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import uuid
from pathlib import Path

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
LEGACY = '.peekit-desktop'  # 이 기능 전 버전의 브리지 폴더 이름 (설치 폴더 안)
FONT_FILE = HERE / 'fonts' / 'Jua-Regular.ttf'

KEY = '#ff00fe'  # 투명하게 빼는 색. 그림에 쓰지 않는 색
WHITE, BLACK, BURGUNDY, BURGUNDY_HI, GREY = '#ffffff', '#1f1f1f', '#800020', '#a3203d', '#6b6b6b'
BURGUNDY_DARK = '#4d0013'
# T1 코인 팡: 금화와 아낀 달러 배지
COIN, COIN_EDGE, BADGE_BG, BADGE_FG = '#f2c230', '#b8860b', '#3b2a20', '#ffe08a'
# 이번 주 한도 게이지 (확장과 같은 색): 테두리, 사용량, 절약량 줄무늬 두 색, 잔여량, 절약량 글자
BAR_INK, BAR_USED, BAR_SAVED, BAR_SAVED_LIGHT, BAR_LEFT, BAR_SAVED_TEXT = '#3b2a20', '#8f7d6c', '#f2c230', '#ffe08a', '#fffaf3', '#8a6d00'
# 게이지 칸 길이 (확장과 같은 예시: 사용량 40%, 절약량 22%)
BAR_USED_PCT, BAR_SAVED_PCT = 40, 22
# 창 높이. 예전(330)에 옮겨 둔 자리는 바닥이 그대로 오게 맞춘다
OLD_H, PET_H = 330, 390
STALE_MS = 6000  # 확장 소식이 이만큼 없으면 꺼진 것으로 본다
WIN_GONE_MS = 5 * 60 * 1000  # 이만큼 바뀌지 않은 창 파일은 끝난 창이 남긴 것이라 지운다
REQUEST_MS = 120000  # 부탁은 이만큼 기다리고 지운다 (확장도 이보다 오래된 부탁은 받지 않는다)
LEGACY_ALIVE_MS = 10000  # 옛 피킷의 떠 있다는 표시가 이만큼 안이면 아직 떠 있다
REPLACE_WAIT_S = 10  # 새 피킷이 옛 피킷이 끝나기를 기다리는 시간
WAIT_S = 25  # 예를 누른 뒤 이만큼 기다려도 안 켜지면 알려 준다
OPEN_WAIT_S = 100  # Claude Code 창을 새로 열 때는 켜지는 데 20초쯤 걸려서 더 기다린다
AWAKE_S = 40  # 눌러서 깨우면 이만큼 눈을 뜨고 있다
# VS Code의 Claude Code 확장이 받는 링크: 대화창을 연다
VSCODE_OPEN = 'vscode://anthropic.claude-code/open'

LINES = {
    'ask': '피킷을 사용하실건가요?',
    'offline': 'Claude Code에서 피킷 확장을 켜면 연결할 수 있어요',
    'wait': '연결하는 중이에요…',
    'opening': 'VS Code에서 Claude Code 창을 여는 중이에요. 켜지면 바로 연결할게요',
    'timeout': 'Claude Code 창을 한 번 확인해 주세요',
    'done': '연결됐어요! 입력창 위를 봐 주세요',
    'stopped': '그만 쓸게요. 다시 부르면 올게요',
}

log = logging.getLogger('peekit-pet')


def setup_log() -> None:
    try:
        BRIDGE.mkdir(parents=True, exist_ok=True)
        logging.basicConfig(filename=str(BRIDGE / 'pet.log'), level=logging.INFO,
                            format='%(asctime)s %(levelname)s %(message)s')
    except OSError:
        pass


_mutex = None


def single_instance(wait: float = 0) -> bool:
    """이미 떠 있으면 하나만 남긴다. wait초 동안은 먼저 뜬 피킷이 끝나기를 기다린다."""
    global _mutex
    if sys.platform != 'win32':
        return True
    k32 = ctypes.WinDLL('kernel32', use_last_error=True)
    k32.CreateMutexW.restype = ctypes.c_void_p
    deadline = time.monotonic() + wait
    while True:
        handle = k32.CreateMutexW(None, False, 'PeekItDesktopPet')
        if not handle:
            return False  # 잠금을 만들지 못했다. 둘이 뜰 수 있으므로 뜨지 않는다
        if ctypes.get_last_error() != 183:  # ERROR_ALREADY_EXISTS
            _mutex = handle  # 프로세스가 끝날 때까지 쥐고 있는다
            return True
        k32.CloseHandle(ctypes.c_void_p(handle))
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.2)


def pet_version(root: Path = HERE.parent) -> str:
    """이 피킷 스크립트가 들어 있는 플러그인의 버전."""
    data = read_json(root / '.claude-plugin' / 'plugin.json')
    return str(data.get('version') or '') if isinstance(data, dict) else ''


def version_key(version: str) -> tuple[int, ...]:
    return tuple(int(n) for n in re.findall(r'\d+', version or ''))


def is_newer(theirs: str, mine: str) -> bool:
    """플러그인 버전이 이 피킷보다 높을 때만 바꾼다. 모르는 버전으로는 바꾸지 않는다."""
    return bool(version_key(theirs)) and version_key(theirs) > version_key(mine)


def legacy_bridges(here: Path = HERE) -> list[Path]:
    """이 기능 전 버전의 브리지 폴더들: 자기 설치 폴더 안과, 버전별 설치 폴더의 형제들 안."""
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


def legacy_pids(legacy: list[Path], now: float) -> list[tuple[int, float]]:
    """옛 폴더로 아직 떠 있는 옛 피킷의 (프로세스 번호, 떠 있다는 표시를 쓴 시각)."""
    pids: list[tuple[int, float]] = []
    for folder in legacy:
        pet = read_json(folder / 'pet.json')
        if (isinstance(pet, dict) and isinstance(pet.get('at'), (int, float)) and now - pet['at'] < LEGACY_ALIVE_MS
                and isinstance(pet.get('pid'), int) and pet['pid'] != os.getpid()
                and pet['pid'] not in [p for p, _ in pids]):
            pids.append((pet['pid'], float(pet['at'])))
    return pids


def end_pet(pid: int, at: float) -> bool:
    """그 표시(at)를 쓴 피킷일 때만 끝낸다: 피킷을 돌리는 Python이고, 그 표시보다 먼저 시작한 프로세스다.
    번호가 다른 프로그램이나 그 뒤에 뜬 프로세스에 다시 쓰였으면 그냥 둔다. 확인과 끝내기는 같은 핸들로 한다."""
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


def replace_arg(argv: list[str]) -> int:
    """--replace <옛 피킷 pid>의 pid. 없거나 숫자가 아니면 0"""
    try:
        i = argv.index('--replace')
        return int(argv[i + 1])
    except (ValueError, IndexError):
        return 0


def replace_acked(data, pid: int, now: float) -> bool:
    """replacing.json이 이 피킷(pid)에게 보낸 10초 안의 답인지"""
    return (isinstance(data, dict) and data.get('for') == pid and isinstance(data.get('at'), (int, float))
            and now - data['at'] < REPLACE_WAIT_S * 1000)


def verdict_key(verdict, line) -> str:
    """판정을 가리는 열쇠: 코드, 제목, 대상 줄. 판정이 없으면 빈 값"""
    if not isinstance(verdict, dict):
        return ''
    return f"{verdict.get('code')}:{verdict.get('title')}:{line or ''}"


def verdict_news(last: str, by_desk: dict[str, str], desk: str, key: str, online: bool,
                 quiet: bool) -> tuple[bool, str]:
    """판정을 알릴지와 새로 기억할 판정(by_desk는 그 자리에서 고친다).
    마지막 판정이나 그 창의 마지막 판정과 같으면 알리지 않는다. 그래서 짝이 바뀌어도, A와 B 사이를 오가도 다시 알리지 않는다.
    연결이 끊긴 동안 읽은 것은 판정이 아니므로 기억을 바꾸지 않는다. quiet는 켜자마자이거나 다른 말풍선을 보이는 중일 때다."""
    if not online:
        return False, last
    known = key == last or (bool(desk) and key == by_desk.get(desk))
    if desk:
        by_desk[desk] = key
    return bool(key) and not known and not quiet, key


def live_windows(bridge: Path, now: float, sweep: bool = False) -> dict[str, dict]:
    """확장 창들이 쓴 창 파일 가운데 살아 있는 것(at이 0이 아니고 6초 안). sweep이면 5분 넘게 바뀌지 않은 파일을 지운다."""
    out: dict[str, dict] = {}
    try:
        files = list(bridge.glob('win.*.json'))
    except OSError:
        return out
    for path in files:
        if sweep:
            try:
                if now - path.stat().st_mtime * 1000 > WIN_GONE_MS:
                    path.unlink(missing_ok=True)
                    continue
            except OSError:
                pass
        data = read_json(path)
        if (isinstance(data, dict) and isinstance(data.get('desk'), str) and data['desk']
                and isinstance(data.get('at'), (int, float)) and data['at'] > 0 and now - data['at'] <= STALE_MS):
            out[data['desk']] = data
    return out


def pick_owner(windows: dict[str, dict], current: str | None) -> str | None:
    """짝 고르기: 지금 짝이 살아 있으면 다른 창이 더 최근에 쓰였을 때(active가 더 클 때)만 바꾼다.
    짝이 없으면 active가 가장 큰 창(같으면 창 ID 순)."""
    def rank(desk: str) -> tuple[float, str]:
        active = windows[desk].get('active')
        return (active if isinstance(active, (int, float)) else 0, desk)
    if not windows:
        return None
    best = max(windows, key=rank)
    if current in windows and rank(best)[0] <= rank(current)[0]:
        return current
    return best


def request_next(req: dict | None, owner: str | None, windows: dict[str, dict], now: float) -> tuple[str, dict | None]:
    """이 피킷이 쓴 부탁을 어떻게 할지: keep, write(짝이 처음 생겨 owner를 채움), drop(처리됐거나 2분이 지남)."""
    if not req:
        return 'keep', None
    if now - req['at'] >= REQUEST_MS:
        return 'drop', None
    if req.get('owner') is None:
        return ('write', {**req, 'owner': owner}) if owner else ('keep', req)
    window = windows.get(req['owner'])
    if window and window.get('handled') == req['id']:
        return 'drop', None
    return 'keep', req


def write_file(path: Path, text: str, tries: int = 10) -> bool:
    """읽는 쪽이 일부만 쓰인 파일을 보지 않도록 임시 파일에 쓰고 이름을 바꾼다.
    Windows에서 확장이 그 파일을 읽는 중이면 이름 바꾸기가 거절되므로 30ms 간격으로 다시 한다. 끝내 못 바꾸면 False"""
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
    """자동으로 띄우지 않기가 켜져 있는지 (pet_off.json)"""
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


class Pet:
    """__init__은 숨긴 창만 만든다. 단일 실행 잠금을 얻은 뒤 start()가 창을 보이고 돌기 시작한다"""

    def __init__(self) -> None:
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
        sw, sh = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
        x, y = sw - self.w - round(30 * self.k), sh - self.h - round(70 * self.k)
        # 지난번에 옮겨 둔 자리 (화면 밖이면 버린다)
        pos = read_json(BRIDGE / 'pet_pos.json')
        if isinstance(pos, dict) and isinstance(pos.get('x'), int) and isinstance(pos.get('y'), int):
            # 창 높이가 바뀌어도 피킷(창 바닥)은 옮겨 둔 자리에 남게
            old_h = pos['h'] if isinstance(pos.get('h'), int) else round(OLD_H * self.k)
            py = max(0, pos['y'] + old_h - self.h)
            if -self.w // 2 < pos['x'] < sw - self.w // 2 and py < sh - self.h // 3:
                x, y = pos['x'], py
        self.root.geometry(f'{self.w}x{self.h}+{x}+{y}')
        self.c = tk.Canvas(self.root, width=self.w, height=self.h, bg=KEY, highlightthickness=0, bd=0)
        self.c.pack()

        family = 'Jua' if 'Jua' in tkfont.families(self.root) else 'Malgun Gothic'
        self.f_text = tkfont.Font(root=self.root, family=family, size=14)
        self.f_btn = tkfont.Font(root=self.root, family=family, size=13)
        self.f_small = tkfont.Font(root=self.root, family=family, size=10)
        self.f_small_b = tkfont.Font(root=self.root, family=family, size=10, weight='bold')
        log.info('start, font=%s, scale=%.2f, bridge=%s', family, self.k, BRIDGE)

        self.sprites: dict = {}
        self.sprites_mtime = 0.0
        self.state: dict | None = None
        self.hover = False
        self.bubble: str | None = None  # ask, offline, wait, timeout, done, on, said, stopped
        self.bubble_until = 0.0
        self.said = ''
        self.wait_since = 0.0
        self.wait_for = WAIT_S
        self.awake_until = 0.0
        self.last_verdict = ''
        self.last_by_desk: dict[str, str] = {}  # 창마다 마지막으로 본 판정
        self.first_poll = True
        self.last_tokens = 0
        self.last_usd = 0.0
        self.coin_text = ''
        self.drag: tuple[int, int, int, int] | None = None
        self.moved = False
        self.t0 = time.time()

        # 그림은 50ms마다 새로 그린다. 그래서 칸(그림 조각)에 건 클릭은 누르는 사이에 조각이 바뀌면 사라진다.
        # 누르기, 끌기, 놓기, 마우스 올림을 모두 캔버스에서 받고, 그 자리에 무엇이 있는지 직접 찾는다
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
        self.tried_versions: set[str] = set()  # 바꿔 띄워 본 버전. 실패해도 같은 버전으로 다시 시도하지 않는다
        self.replacing = ''
        self.replace_until = 0.0  # 새 피킷의 답을 기다리는 마감 (0이면 기다리지 않음)
        self.candidate: subprocess.Popen | None = None  # 교체로 띄운 새 피킷
        self.windows: dict[str, dict] = {}  # 살아 있는 확장 창
        self.owner: str | None = None  # 고른 짝 창 ID
        self.request: dict | None = None  # 쓴 부탁 (처리되거나 2분이 지나면 지운다)
        self.polls = 0

    def start(self) -> None:
        self.root.deiconify()
        self.poll()
        self.frame()
        self.beat()

    # ---------- 확장과 주고받기 ----------
    def write(self, name: str, data: dict) -> bool:
        try:
            BRIDGE.mkdir(parents=True, exist_ok=True)
            return write_file(BRIDGE / name, json.dumps(data))
        except OSError as err:
            log.warning('write %s: %s', name, err)
            return False

    def pet_info(self) -> dict:
        return {'at': now_ms(), 'pid': os.getpid(), 'v': self.version, 'owner': self.owner}

    def beat(self) -> None:
        """떠 있다는 표시와 고른 짝. 확장은 이게 6초 안에 있으면 피킷을 또 띄우지 않는다"""
        self.write('pet.json', self.pet_info())
        self.root.after(2000, self.beat)

    def end_candidate(self) -> None:
        """교체로 띄운 새 피킷이 아직 돌면 끝낸다 (사람이 닫았는데 새 피킷이 대신 뜨지 않게)"""
        if self.candidate and self.candidate.poll() is None:
            try:
                self.candidate.terminate()
            except OSError as err:
                log.warning('end candidate: %s', err)
        self.candidate = None

    def close_once(self) -> None:
        """이번만 닫는다. 꺼짐 설정은 그대로다. 닫힌 표시(closed)를 남겨 지금 열린 세션들은 다시 띄우지 않고,
        이 뒤에 시작한 세션이 다시 띄운다. 표시를 쓰지 못하면 닫지 않는다(곧바로 다시 뜨지 않게)"""
        if self.write('pet.json', {**self.pet_info(), 'closed': True}):
            self.end_candidate()
            self.root.destroy()

    def quit(self) -> None:
        """자동으로 띄우지 않는다 (확장 메뉴의 바탕화면 피킷으로 다시 켬). 꺼짐 설정을 쓰지 못하면 닫지 않는다"""
        if self.write('pet_off.json', {'off': True, 'at': now_ms()}):
            self.end_candidate()
            self.root.destroy()

    def maybe_replace(self) -> None:
        """짝인 플러그인이 더 새 버전이면 그 버전의 피킷 스크립트로 바꿔 띄우고 끝난다"""
        plugin = (self.state or {}).get('plugin') if self.online() else None
        if not isinstance(plugin, dict):
            return
        version, script = str(plugin.get('version') or ''), str(plugin.get('script') or '')
        if not script or version in self.tried_versions or not is_newer(version, self.version):
            return
        self.tried_versions.add(version)
        self.replacing = version
        try:
            if not Path(script).is_file():
                raise OSError(f'no script {script}')
            self.candidate = spawn_detached([sys.executable, script, '--replace', str(os.getpid())])
        except OSError as err:
            log.warning('replace %s: %s', version, err)
            return
        log.info('replace %s -> %s: waiting for the new pet', self.version, version)
        self.replace_until = time.time() + REPLACE_WAIT_S

    def check_replace(self) -> None:
        """새 피킷이 떴다고 답하면 끝난다. 마감까지 답이 없으면 이 피킷이 그대로 남는다"""
        if not self.replace_until:
            return
        if replace_acked(read_json(BRIDGE / 'replacing.json'), os.getpid(), now_ms()):
            log.info('replaced by the new pet')
            self.root.destroy()
        elif time.time() > self.replace_until:
            log.warning('replace %s: no answer, staying', self.replacing)
            self.replace_until = 0.0
            self.end_candidate()

    def online(self) -> bool:
        s = self.state
        return bool(s) and isinstance(s.get('at'), (int, float)) and now_ms() - s['at'] < STALE_MS

    def watching(self) -> bool:
        return self.online() and self.state.get('mode') in ('watching', 'checking')

    def poll(self) -> None:
        try:
            now = now_ms()
            self.polls += 1
            self.windows = live_windows(BRIDGE, now, sweep=self.polls % 25 == 1)
            owner = pick_owner(self.windows, self.owner)
            if owner != self.owner:
                log.info('pair %s -> %s', self.owner, owner)
                self.owner = owner
                self.write('pet.json', self.pet_info())
            self.state = self.windows.get(owner) if owner else None
            sp = BRIDGE / 'sprites.json'
            if sp.exists() and sp.stat().st_mtime != self.sprites_mtime:
                data = read_json(sp)
                if data and isinstance(data.get('moods'), dict):
                    self.sprites = data['moods']
                    self.sprites_mtime = sp.stat().st_mtime
            self.after_poll()
            self.follow_request(now)
            self.check_replace()
            if not self.replace_until:
                self.maybe_replace()
        except Exception as err:  # noqa: BLE001
            log.warning('poll: %s', err)
        try:
            self.root.after(400, self.poll)
        except tk.TclError:
            pass  # The window closed during this poll (replaced).

    def after_poll(self) -> None:
        t = time.time()
        if self.bubble in ('wait', 'opening'):
            if self.watching():
                self.show('done', 3.5)
            elif t - self.wait_since > self.wait_for:
                self.show('timeout')
        v = (self.state or {}).get('verdict') if self.online() else None
        key = verdict_key(v, (self.state or {}).get('line'))
        tokens, usd = self.saved_tokens(), self.saved_usd()
        # 켜자마자 지난 판정을 외치지 않는다. 그 뒤로 판정이 새로 나오면 이번에 아낀 만큼만 알린다
        quiet = self.first_poll or self.bubble in ('ask', 'wait', 'opening')
        announce, self.last_verdict = verdict_news(self.last_verdict, self.last_by_desk, self.owner or '', key,
                                                   self.online(), quiet)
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
        """부탁은 지금 짝 창만 처리한다. 짝이 없으면 owner 없이 쓰고, 짝이 처음 생기면 그 창으로 채운다"""
        self.request = {'id': uuid.uuid4().hex, 'action': action, 'owner': self.owner, 'at': now_ms()}
        self.write('request.json', self.request)
        log.info('request %s for %s', action, self.owner)

    def follow_request(self, now: float) -> None:
        step, req = request_next(self.request, self.owner, self.windows, now)
        if step == 'write':
            if self.write('request.json', req):
                self.request = req
        elif step == 'drop':
            try:
                (BRIDGE / 'request.json').unlink(missing_ok=True)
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
        # 누르면 깬다. Claude Code 창이 없어도 먼저 물어보고, 예를 누르면 창을 연다
        self.awake_until = time.time() + AWAKE_S
        if self.bubble:
            self.close_bubble()
        elif self.watching():
            self.show('on')
        else:
            self.show('ask')

    def buttons(self) -> list[tuple[str, str, str]]:
        """(글자, 할 일, 모양) 모양: primary 버건디로 채움, secondary 버건디 테두리"""
        b = self.bubble
        if b == 'ask':
            return [('예', 'use', 'primary'), ('아니요', 'close', 'secondary')]
        if b in ('offline', 'timeout', 'opening'):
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
        """그 자리에 있는 것: ('btn', 할 일) / ('pet', '') / ('', '')"""
        for i in reversed(self.c.find_overlapping(x, y, x, y)):
            tags = self.c.gettags(i)
            act = next((t[4:] for t in tags if t.startswith('act:')), None)
            if act is not None:
                return 'btn', act
            if 'pet' in tags:
                return 'pet', ''
        return '', ''

    def open_claude(self) -> None:
        """Claude Code 창이 없으면 VS Code에 대화창을 연다 (VS Code의 Claude Code 확장이 받는 링크)"""
        try:
            os.startfile(VSCODE_OPEN)  # noqa: S606 (윈도우 전용, 정해 둔 링크만 연다)
            log.info('opened %s', VSCODE_OPEN)
        except (OSError, AttributeError) as err:
            log.warning('open claude: %s', err)

    def act(self, act: str) -> None:
        self.awake_until = time.time() + AWAKE_S
        if act == 'use':
            self.send('use')
            self.wait_since = time.time()
            if self.online():
                self.wait_for = WAIT_S
                self.show('wait')
            else:
                self.wait_for = OPEN_WAIT_S
                self.open_claude()
                self.show('opening')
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
            self.root.geometry(f'+{wx + dx}+{wy + dy}')

    def on_release(self, e) -> None:
        kind, act = self.pressed or ('', '')
        self.pressed = None
        if kind == 'pet':
            if self.drag and not self.moved:
                self.click()
            elif self.drag and self.moved:
                self.write('pet_pos.json', {'x': self.root.winfo_x(), 'y': self.root.winfo_y(), 'h': self.h})
        elif kind == 'btn' and self.hit(e.x, e.y) == ('btn', act):
            # 누른 버튼 위에서 놓았을 때만 (닫기, 예, 아니요, 사용 중지)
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
        """칸 모양(cells: (x, y) 집합)을 u px 칸으로 그린다. 바깥과 닿는 칸은 ink, 안쪽은 fill"""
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
        """계단 모서리 네모. round2면 모서리 두 칸, 아니면 한 칸을 깎는다"""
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
        # 그림 빈칸도 잡히게 투명 사각형 하나를 깐다 (누르기, 끌기, 마우스 올리기)
        x1, y1 = ox + sp['cols'] * p, oy + sp['rows'] * p
        self.c.create_rectangle(ox, oy, x1, y1, outline='', fill='', tags=('pet',))
        return ox, oy, x1, y1

    def gauge_h(self) -> int:
        return round(58 * self.k)

    def draw_gauge(self, x: int, y: int, w: int, u: int) -> None:
        """이번 주 한도 게이지: 위에 이름, 픽셀 테두리 막대(사용량, 절약량 금색 줄무늬, 잔여량), 아래에 칸 이름"""
        k = self.k
        self.c.create_text(x, y, text='이번 주 한도', anchor='nw', font=self.f_small_b, fill=BAR_INK)
        top = y + round(20 * k)
        wu, hu = w // u, 6
        self.pixels(x, top, self.box_cells(wu, hu, round2=False), BAR_LEFT, BAR_INK, u)
        iw = wu - 2
        used = round(iw * BAR_USED_PCT / 100)
        saved = round(iw * BAR_SAVED_PCT / 100)
        self.c.create_rectangle(x + u, top + u, x + (1 + used) * u, top + (hu - 1) * u, fill=BAR_USED, width=0)
        # 금색 줄무늬: 두 칸 폭 사선. 같은 색이 이어지는 칸은 한 번에 그린다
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
        """픽셀 말풍선: 피킷 머리 바로 위 왼쪽. 계단 꼬리가 아래로 피킷을 가리킨다"""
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
        # 판정 소식과 사용 중 말풍선에는 아낀 토큰이 있으면 이번 주 한도 게이지를 붙인다
        gauge = self.bubble in ('said', 'on') and self.saved_tokens() > 0
        body_h = text_h + (gap + self.gauge_h() if gauge else 0)
        btns = self.buttons()
        height = pad + body_h + (gap + bh if btns else 0) + pad
        tail_rows = 4
        by1 = pet_box[1] - round(8 * k) - tail_rows * u
        by0 = max(round(8 * k), by1 - height)
        wu, hu = (bx1 - bx0) // u, max(8, -(-height // u))
        cells = self.box_cells(wu, hu)
        tx = wu - 30  # 꼬리 시작 칸 (오른쪽 끝에서 30칸 안쪽)
        for j in range(tail_rows):
            for x in range(tx + 2 * j, tx + 8):
                cells.add((x, hu + j))
        self.pixels(bx0, by0, cells, WHITE, BLACK, u)
        self.c.coords(tid, bx0 + pad, by0 + pad + coin_h)
        self.c.tag_raise(tid)
        if coins:
            # T1 코인 팡: 픽셀 금화 세 개가 차례로 튀고, 옆에 이번에 아낀 달러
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
            # 아래 한 줄은 그림자 (눌리는 버튼 느낌)
            shade = {(x, bhu - 1) for x in range(1, bwu - 1)}
            body = self.box_cells(bwu, bhu - 1, round2=False)
            self.pixels(x0, y, shade, BURGUNDY_DARK, BURGUNDY_DARK, u, tags)
            self.pixels(x0, y, body, BURGUNDY if primary else WHITE, BURGUNDY_DARK if primary else BURGUNDY, u, tags)
            self.c.create_text(x0 + bwu * u / 2, y + (bhu - 1) * u / 2, text=label, font=self.f_btn,
                               fill=WHITE if primary else BURGUNDY, tags=tags)

    def frame(self) -> None:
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
            oy = self.h - rows * self.px - round(14 * self.k) + bob
            box = self.draw_pet(ox, oy)
            if self.bubble:
                self.draw_bubble(box)
        except Exception as err:  # noqa: BLE001
            log.warning('frame: %s', err)
        self.root.after(50, self.frame)

    def run(self) -> None:
        self.root.mainloop()


def main() -> None:
    """옛 피킷 끝내기 -> (교체면 숨긴 창을 만들고 답하기) -> 단일 실행 잠금 -> 옛 설정 옮기기 -> (--auto이고 꺼져 있으면 끝)
    -> 창 보이기. 옮기기를 잠금 뒤에 해서, 둘이 함께 떠도 옮기는 쪽은 잠금을 얻은 하나뿐이다"""
    setup_log()
    argv = sys.argv[1:]
    replace = replace_arg(argv)
    auto = '--auto' in argv
    legacy = legacy_bridges()
    # 옛 피킷은 새 브리지를 읽지 못하므로 새 피킷이 끝낸다. 옛 피킷이 끝나야 잠금이 풀린다
    ended = [pid for pid, at in legacy_pids(legacy, now_ms()) if end_pet(pid, at)]
    if ended:
        log.info('ended legacy pets %s', ended)
    pet = None
    if replace:
        # 창을 만들 수 있을 때만 옛 피킷에게 떴다고 답한다. 창은 잠금을 얻을 때까지 숨겨 둔다
        dpi_aware()
        load_font()
        try:
            pet = Pet()
        except Exception as err:  # noqa: BLE001 (tkinter를 못 쓰면 옛 피킷이 그대로 남는다)
            log.warning('replace window: %s', err)
            return
        try:
            BRIDGE.mkdir(parents=True, exist_ok=True)
            write_file(BRIDGE / 'replacing.json', json.dumps({'pid': os.getpid(), 'for': replace, 'at': now_ms()}))
        except OSError as err:
            log.warning('replace answer: %s', err)
    if not single_instance(REPLACE_WAIT_S if replace or ended else 0):
        if pet:
            pet.root.destroy()
        return
    try:
        migrate(BRIDGE, legacy)
    except OSError as err:
        log.warning('migrate: %s', err)
    if auto and turned_off():
        log.info('launched automatically while turned off: exit')
        if pet:
            pet.root.destroy()
        return
    if pet is None:
        dpi_aware()
        load_font()
        pet = Pet()
    pet.start()
    pet.run()


if __name__ == '__main__':
    main()
