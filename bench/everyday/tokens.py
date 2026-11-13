"""도구 결과의 토큰 수 (cl100k_base). Claude의 토크나이저는 공개되어 있지 않아 연구의 다른 측정과 같은 인코딩을 쓴다.

인터넷 없이도 되도록 인코딩 파일을 tokenizer/에 함께 둔다. tiktoken이 없으면 UTF-8 바이트 수 / 3으로 어림하고
APPROX = True가 된다(기록에 tokenizer 이름으로 남긴다).
"""
from __future__ import annotations

import os

_HERE = os.path.dirname(os.path.abspath(__file__))
os.environ.setdefault("TIKTOKEN_CACHE_DIR", os.path.join(_HERE, "tokenizer"))

try:
    import tiktoken

    _ENC = tiktoken.get_encoding("cl100k_base")
except Exception:  # 설치가 안 되었거나 인코딩 파일을 못 읽으면 어림값
    _ENC = None

APPROX = _ENC is None
NAME = "approx_bytes_div3" if APPROX else "cl100k_base"


def count(text: str) -> int:
    if not text:
        return 0
    if _ENC is not None:
        return len(_ENC.encode(text, disallowed_special=()))
    return max(1, round(len(text.encode("utf-8")) / 3))
