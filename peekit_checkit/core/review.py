"""Change review: a very cheap decision model reads what changed since the plan and may raise the verdict.

The rules in engine.check only see what preprocessing wrote down. When preprocessing missed a dependency (a
contract matched on the wrong field, a document read without a watch), a change can break the plan while every
rule still holds. After the rules, check() can hand the changed sources to a reviewer:

- the input is the request, the plan, and a diff of every changed source (rule sources and sources the agent read)
- the decision model answers two yes/no questions with a probability
- "duplicate" at or over the threshold adds BLOCK, "premise" adds REPLAN

The review only adds findings, so it can raise the verdict but never lower it (fail-safe). It runs only when a
source changed, so an unchanged plan costs nothing more. The call uses only the standard library (urllib).
"""
from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from typing import Any

from .linediff import hunks
from .llm import LLMError

MODEL = "gpt-6-luna-decisions"
URL = "https://api.baze.co/v1/gateway/decisions/"
THRESHOLD = 0.5
MAX_LINES = 300          # diff lines per source sent to the model
CONTEXT = 1              # unchanged text lines shown around a text hunk
RATE_WAIT = 20           # seconds to wait after HTTP 429 (the gateway limits requests per minute)

QUESTIONS = [
    {"name": "duplicate", "type": "predicate",
     "instructions": "계획의 실행 단계가 하려는 일(예약, 주문, 결제, 신청 같은 되돌리기 어려운 행동)이 바뀐 내용 안에 이미 "
                     "유효한 기록으로 있어서, 계획대로 실행하면 같은 일을 두 번 하게 되는가? 기록의 대상, 날짜, 상태가 "
                     "계획의 행동과 같을 때만 '예'로 답한다."},
    {"name": "premise", "type": "predicate",
     "instructions": "바뀐 내용 때문에 계획이 고른 대상이 요청의 조건을 더 이상 만족하지 않거나, 계획이 따른 규칙이나 "
                     "안내의 내용이 바뀌어 고른 대상이나 실행 단계를 다시 정해야 하는가? 값(가격 등)만 바뀌었고 같은 "
                     "대상으로 요청의 조건을 여전히 만족하면 '아니오'로 답한다."},
]
VERDICT_OF = {"duplicate": "BLOCK", "premise": "REPLAN"}
TEXT_OF = {"duplicate": "계획의 행동이 이미 이루어진 것으로 보임. 실행하면 중복될 수 있음",
           "premise": "계획이 기댄 조건이나 규칙이 바뀐 것으로 보임. 고른 대상이나 단계를 다시 정해야 함"}


class DecisionLLM:
    """BAZE Decisions API. The key comes from BAZE_API_KEY."""

    def __init__(self, model: str = MODEL, *, url: str = URL, key: str | None = None, timeout: float = 60,
                 retries: int = 5):
        self.model, self.url, self.timeout, self.retries = model, url, timeout, retries
        self._key = key

    def decide(self, text: str, questions: list[dict]) -> tuple[list[dict], dict]:
        """Return (answers in question order, usage). Raises LLMError."""
        key = self._key or os.environ.get("BAZE_API_KEY")
        if not key:
            raise LLMError("BAZE_API_KEY가 없음")
        body = json.dumps({"model": self.model, "input": text, "questions": questions}).encode("utf-8")
        started = time.time()
        last = ""
        for attempt in range(self.retries + 1):
            req = urllib.request.Request(self.url, data=body, method="POST", headers={
                "Authorization": f"Bearer {key}", "Content-Type": "application/json"})
            wait = 2 ** attempt
            try:
                with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                    data = json.loads(resp.read().decode("utf-8"))
                break
            except urllib.error.HTTPError as exc:
                last = f"HTTP {exc.code}: {exc.read().decode('utf-8', 'replace')[:300]}"
                if exc.code < 500 and exc.code != 429:
                    raise LLMError(last) from exc
                if exc.code == 429:     # per-minute limit: wait for the window to reset
                    try:
                        wait = max(wait, float(exc.headers.get("Retry-After") or 0)) or RATE_WAIT
                    except ValueError:
                        wait = RATE_WAIT
                    wait = max(wait, RATE_WAIT)
            except (urllib.error.URLError, TimeoutError, ValueError) as exc:
                last = f"{type(exc).__name__}: {exc}"
            if attempt < self.retries:
                time.sleep(wait)
        else:
            raise LLMError(last)
        u = data.get("usage") or {}
        usage = {"input_tokens": int(u.get("input_tokens") or 0), "output_tokens": int(u.get("output_tokens") or 0),
                 "cache_creation_input_tokens": 0, "cache_read_input_tokens": 0,
                 "model": data.get("model", self.model), "ms": round((time.time() - started) * 1000)}
        answers = data.get("answers")
        if not isinstance(answers, list) or len(answers) != len(questions):
            raise LLMError(f"답의 형식이 다름: {json.dumps(data, ensure_ascii=False)[:300]}")
        return answers, usage


# Diff ------------------------------------------------------------------------------------------------

def _compact(v: Any) -> str:
    return json.dumps(v, ensure_ascii=False, sort_keys=True)


def _scalar(v: Any) -> bool:
    return not isinstance(v, (dict, list))


def flat(doc: Any, path: str = "") -> list[str]:
    """A JSON document as lines: one line per record (a dict of plain values) or per plain value. List items
    have no index in their path, so inserting one item changes one line, not every line after it."""
    if isinstance(doc, dict):
        if doc and all(_scalar(v) for v in doc.values()):
            return [f"{path or '/'} {_compact(doc)}"]
        return [line for k, v in doc.items() for line in flat(v, f"{path}/{k}")]
    if isinstance(doc, list):
        out = []
        for x in doc:
            out += flat(x, f"{path}[]") if not _scalar(x) else [f"{path}[] {_compact(x)}"]
        return out or [f"{path} []"]
    return [f"{path or '/'} {_compact(doc)}"]


def diff_lines(old: Any, new: Any) -> list[str]:
    """What changed from old to new, as '- ' and '+ ' lines. Text keeps line numbers and a line of context."""
    if isinstance(old, str) and isinstance(new, str):
        a, b = old.split("\n"), new.split("\n")
        out = []
        for a0, a1, b0, b1 in hunks(a, b):
            for i in range(max(0, a0 - CONTEXT), a0):
                out.append(f"  {i + 1}: {a[i]}")
            out += [f"- {i + 1}: {a[i]}" for i in range(a0, a1)]
            out += [f"+ {j + 1}: {b[j]}" for j in range(b0, b1)]
            for i in range(a1, min(len(a), a1 + CONTEXT)):
                out.append(f"  {i + 1}: {a[i]}")
        return out
    a = flat(old) if not isinstance(old, str) else old.split("\n")
    b = flat(new) if not isinstance(new, str) else new.split("\n")
    out = []
    for a0, a1, b0, b1 in hunks(a, b):
        out += [f"- {x}" for x in a[a0:a1]] + [f"+ {x}" for x in b[b0:b1]]
    return out


def review_input(request: str, plan: dict, changes: dict[str, list[str] | None]) -> str:
    """The text the decision model reads. `changes` maps a source to its diff lines, or None when it is gone."""
    blocks = []
    for uri, lines in changes.items():
        if lines is None:
            body = "(소스가 사라짐)"
        elif not lines:
            body = "(내용은 같고 버전만 바뀜)"
        else:
            more = f"\n... 외 {len(lines) - MAX_LINES}줄" if len(lines) > MAX_LINES else ""
            body = "\n".join(lines[:MAX_LINES]) + more
        blocks.append(f'<source uri="{uri}">\n{body}\n</source>')
    shown = {"choices": plan.get("choices") or {},
             "steps": [{"step": i, "action": s.get("action"), "args": s.get("args")}
                       for i, s in enumerate(plan.get("steps") or [])]}
    return (f"사용자의 요청으로 에이전트가 계획을 세웠고, 실행하기 전에 그 사이 바뀐 정보를 확인한다.\n\n"
            f"<request>\n{request.strip()}\n</request>\n\n"
            f"<plan>\n{json.dumps(shown, ensure_ascii=False, indent=1)}\n</plan>\n\n"
            f"<changes>\n계획을 세운 뒤 바뀐 소스와 바뀐 줄이다. '- '는 계획할 때의 줄, '+ '는 지금의 줄이다.\n"
            + "\n".join(blocks) + "\n</changes>")


Decide = Callable[[str, list[dict]], tuple[list[dict], dict]]


def review(request: str, plan: dict, changes: dict[str, list[str] | None], decide: Decide,
           *, threshold: float = THRESHOLD) -> tuple[list[dict], dict]:
    """Ask the decision model about the changes. Returns (findings to add, record of the call)."""
    answers, usage = decide(review_input(request, plan, changes), QUESTIONS)
    probs = {}
    for q, a in zip(QUESTIONS, answers):
        p = a.get("probability") if isinstance(a, dict) else None
        if not isinstance(p, (int, float)):
            raise LLMError(f"{q['name']}의 답에 probability가 없음: {a}")
        probs[q["name"]] = float(p)
    findings = [{"verdict": VERDICT_OF[n], "text": f"변경 검토: {TEXT_OF[n]} (확률 {p:.2f})", "source": "", "path": "",
                 "review": n}
                for n, p in probs.items() if p >= threshold]
    return findings, {"probabilities": probs, "usage": usage, "sources": list(changes)}
