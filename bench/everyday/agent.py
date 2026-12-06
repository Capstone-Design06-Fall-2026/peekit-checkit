"""벤치마크의 주 에이전트: Anthropic Messages API 또는 OpenAI Responses API로 도는 도구 호출 반복.

대화는 이 프로세스가 들고 있다(JSON으로 저장할 수 있는 목록). 2회차는 1회차가 끝난 대화를 복사해 사용자 메시지 하나를
더하고 이어 간다. 도구는 모든 정의(tools)와 지금 보이는 이름(visible)을 받는다. 보이지 않는 도구는
- Anthropic: defer_loading으로 선언만 해 두고, 보이게 될 때 tool_addition 시스템 메시지를 덧붙인다(베타
  mid-conversation-tool-changes-2026-07-01). 대화 앞부분(system, tools, 이전 메시지)이 그대로여야 앞선 thinking 블록이
  유효하므로 도구 목록을 중간에 바꾸지 않는다.
- OpenAI, BAZE: 보낼 도구 목록에서 뺀다.
BAZE(https://api.baze.co/v1/gateway)는 여러 회사 모델을 한 키로 내주는 게이트웨이다. Chat Completions로 부르고,
effort는 reasoning_effort로 보낸다.
추론: effort(low/medium/high/...)를 주면 Anthropic은 output_config.effort, OpenAI는 reasoning.effort로 보낸다.
주지 않으면 Anthropic은 모델 기본값(Haiku 5.5는 adaptive thinking)을 쓰고, OpenAI는 기본값이 추론 없음(effort none)이라
OPENAI_REASONING으로 정해 둔다.
사용량은 API 호출마다 모아 같은 꼴로 맞춘다:
    input_tokens(캐시 아닌 입력), cache_creation_input_tokens, cache_read_input_tokens, output_tokens, processed(넷의 합)
키는 환경 변수 ANTHROPIC_API_KEY, OPENAI_API_KEY, BAZE_API_KEY에서 읽는다.
"""
from __future__ import annotations

import copy
import json
import time
from typing import Callable

SYSTEM = "당신은 주어진 도구로 사용자의 일을 처리하는 비서입니다. 도구 결과에 나온 정보만 사실로 씁니다."
USAGE_KEYS = ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens", "output_tokens")
PROVIDERS = {"anthropic": "claude-haiku-5-5", "openai": "gpt-5.4-mini", "baze": "qwen3.8-flash"}
BAZE_URL = "https://api.baze.co/v1/gateway"
OPENAI_REASONING = {"effort": "medium"}
MAX_TOKENS = 64000                # 응답 하나의 상한 (생각 포함). 긴 글을 쓰는 작업에서 16000은 생각만 하다 잘렸다
UNFINISHED = ("max_tokens", "incomplete", "refusal", "max_turns")   # 대화가 끝나지 않은 멈춤

# USD per 1M tokens: (input, cache write, cache read, output). 모델 이름의 앞부분으로 찾는다(날짜가 붙은 이름도 맞게).
# 요청 하나의 프롬프트(input + cache write + cache read)가 문턱을 넘으면 다음 가격을 쓴다. 2026-12-04에 확인한 값:
# Anthropic https://platform.claude.com/docs/en/about-claude/pricing (5분 캐시 쓰기),
# OpenAI https://developers.openai.com/api/docs/models/gpt-5.4-mini (캐시 쓰기는 따로 받지 않음).
PRICES: dict[str, list[tuple[int | None, tuple[float, float, float, float]]]] = {
    "claude-haiku-5-5": [(100_000, (0.10, 0.125, 0.01, 0.50)), (None, (0.50, 0.625, 0.05, 2.50))],
    "gpt-5.4-mini": [(None, (0.75, 0.0, 0.075, 4.50))],
    # 2026-12-06 확인. Anthropic은 claude-api 모델 문서(5분 캐시 쓰기 = 입력의 1.25배),
    # OpenAI는 https://developers.openai.com/api/docs/pricing.md (입력 272K 초과는 장문 가격, 캐시 쓰기 없음).
    "claude-sonnet-5-5": [(None, (2.00, 2.50, 0.10, 10.00))],
    "claude-opus-5-5": [(None, (4.00, 5.00, 0.20, 20.00))],
    "gpt-6-luna": [(272_000, (0.10, 0.0, 0.01, 0.50)), (None, (0.20, 0.0, 0.02, 0.75))],
    "gpt-6.1-terra": [(272_000, (1.00, 0.0, 0.05, 5.00)), (None, (2.00, 0.0, 0.10, 7.50))],
    "gpt-6.2-sol": [(272_000, (2.00, 0.0, 0.10, 10.00)), (None, (4.00, 0.0, 0.20, 15.00))],
    # BAZE 게이트웨이 /models의 pricing (2026-12-06 확인)
    "qwen3.8-flash": [(None, (0.15, 0.0, 0.03, 0.47))],
    "glm-5.3-flash": [(None, (0.15, 0.0, 0.03, 0.50))],
    "gpt-6-luna-decisions": [(None, (0.10, 0.0, 0.0, 0.0))],   # 검사 단계 변경 검토(입력만 과금)
}


def price(model: str, prompt_tokens: int) -> tuple[float, float, float, float] | None:
    keys = [k for k in PRICES if model.startswith(k)]
    if not keys:
        return None
    for limit, p in PRICES[max(keys, key=len)]:
        if limit is None or prompt_tokens <= limit:
            return p
    return None


def total(usages: list[dict]) -> dict:
    out = {k: sum(int(u.get(k) or 0) for u in usages) for k in USAGE_KEYS}
    out["processed"] = sum(out[k] for k in USAGE_KEYS)
    out["calls"] = len(usages)
    return out


def cost(usages: list[dict]) -> float | None:
    """사용량 목록의 비용. 가격을 모르는 모델이 하나라도 있으면 None."""
    usd = 0.0
    for u in usages:
        n = {k: int(u.get(k) or 0) for k in USAGE_KEYS}
        p = price(str(u.get("model")), n["input_tokens"] + n["cache_creation_input_tokens"] + n["cache_read_input_tokens"])
        if p is None:
            return None
        usd += sum(n[k] * rate for k, rate in zip(USAGE_KEYS, p)) / 1e6
    return round(usd, 6)


class Result:
    def __init__(self, transcript: list, usages: list[dict], texts: list[str], turns: int, stop: str):
        self.transcript, self.usages, self.texts, self.turns, self.stop = transcript, usages, texts, turns, stop

    @property
    def final_text(self) -> str:
        return self.texts[-1] if self.texts else ""


class AnthropicAgent:
    BETAS = ["mid-conversation-tool-changes-2026-07-01"]

    def __init__(self, model: str, max_tokens: int = MAX_TOKENS, client=None, effort: str | None = None):
        import anthropic
        self.model, self.max_tokens = model, max_tokens
        self.extra = {"output_config": {"effort": effort}} if effort else {}
        self.client = client or anthropic.Anthropic(max_retries=8, timeout=300)

    def run(self, transcript: list, user: str, tools: list[dict], call: Callable[[str, dict], tuple[str, bool]],
            max_turns: int, *, late: list[str] = (), show: list[str] = ()) -> Result:
        messages = copy.deepcopy(transcript) + [{"role": "user", "content": user}]
        shown = {b["tool"]["name"] for m in messages if m["role"] == "system" for b in m["content"]
                 if b.get("type") == "tool_addition"}
        add = [n for n in show if n in late and n not in shown]
        if add:
            messages.append({"role": "system", "content": [
                {"type": "tool_addition", "tool": {"type": "tool_reference", "name": n}} for n in add]})
        decl = [dict(t, defer_loading=True) if t["name"] in late else t for t in tools]
        usages, texts = [], []
        for turn in range(1, max_turns + 1):
            t0 = time.time()
            with self.client.beta.messages.stream(model=self.model, max_tokens=self.max_tokens, system=SYSTEM,
                                                  messages=messages, tools=decl, betas=self.BETAS,
                                                  cache_control={"type": "ephemeral"}, **self.extra) as stream:
                r = stream.get_final_message()
            u = r.usage
            usages.append({**{k: int(getattr(u, k, 0) or 0) for k in USAGE_KEYS}, "model": r.model,
                           "ms": round((time.time() - t0) * 1000)})
            messages.append({"role": "assistant", "content": [b.model_dump(mode="json", exclude_none=True) for b in r.content]})
            texts += [b.text for b in r.content if b.type == "text" and b.text.strip()]
            uses = [b for b in r.content if b.type == "tool_use"]
            if r.stop_reason != "tool_use" or not uses:
                return Result(messages, usages, texts, turn, str(r.stop_reason))
            results = []
            for b in uses:
                text, is_err = call(b.name, b.input if isinstance(b.input, dict) else {})
                results.append({"type": "tool_result", "tool_use_id": b.id, "content": text, "is_error": is_err})
            messages.append({"role": "user", "content": results})
        return Result(messages, usages, texts, max_turns, "max_turns")


class OpenAIAgent:
    def __init__(self, model: str, max_tokens: int = MAX_TOKENS, client=None, effort: str | None = None):
        import openai
        self.model, self.max_tokens = model, max_tokens
        self.reasoning = {"effort": effort} if effort else OPENAI_REASONING
        self.client = client or openai.OpenAI(max_retries=8, timeout=900)

    def run(self, transcript: list, user: str, tools: list[dict], call: Callable[[str, dict], tuple[str, bool]],
            max_turns: int, *, late: list[str] = (), show: list[str] = ()) -> Result:
        items = copy.deepcopy(transcript) + [{"role": "user", "content": user}]
        fns = [{"type": "function", "name": t["name"], "description": t["description"], "parameters": t["input_schema"],
                "strict": False} for t in tools if t["name"] not in late or t["name"] in show]
        usages, texts = [], []
        for turn in range(1, max_turns + 1):
            t0 = time.time()
            r = self.client.responses.create(model=self.model, instructions=SYSTEM, input=items, tools=fns,
                                             max_output_tokens=self.max_tokens, store=False, reasoning=self.reasoning,
                                             include=["reasoning.encrypted_content"])
            u = r.usage
            cached = int(getattr(getattr(u, "input_tokens_details", None), "cached_tokens", 0) or 0)
            usages.append({"input_tokens": int(u.input_tokens) - cached, "cache_creation_input_tokens": 0,
                           "cache_read_input_tokens": cached, "output_tokens": int(u.output_tokens),
                           "model": r.model, "ms": round((time.time() - t0) * 1000)})
            calls = []
            for item in r.output:
                d = item.model_dump(mode="json", exclude_none=True)
                items.append(d)
                if item.type == "function_call":
                    calls.append(item)
                elif item.type == "message":
                    texts += [c.text for c in item.content if getattr(c, "type", "") == "output_text" and c.text.strip()]
            if not calls:
                return Result(items, usages, texts, turn, str(r.status))
            for c in calls:
                try:
                    args = json.loads(c.arguments or "{}")
                except ValueError:
                    args = None
                text, is_err = call(c.name, args) if isinstance(args, dict) else ("인자가 JSON 객체가 아닙니다.", True)
                items.append({"type": "function_call_output", "call_id": c.call_id, "output": text})
        return Result(items, usages, texts, max_turns, "max_turns")


class ChatAgent:
    """OpenAI Chat Completions 형식(BAZE 게이트웨이)."""

    def __init__(self, model: str, max_tokens: int = MAX_TOKENS, client=None, effort: str | None = None):
        import os
        import openai
        self.model, self.max_tokens = model, max_tokens
        self.extra = {"reasoning_effort": effort} if effort else {}
        self.client = client or openai.OpenAI(base_url=BAZE_URL, api_key=os.environ["BAZE_API_KEY"], max_retries=8,
                                              timeout=900)

    def run(self, transcript: list, user: str, tools: list[dict], call: Callable[[str, dict], tuple[str, bool]],
            max_turns: int, *, late: list[str] = (), show: list[str] = ()) -> Result:
        messages = copy.deepcopy(transcript) or [{"role": "system", "content": SYSTEM}]
        messages.append({"role": "user", "content": user})
        fns = [{"type": "function", "function": {"name": t["name"], "description": t["description"],
                                                 "parameters": t["input_schema"]}}
               for t in tools if t["name"] not in late or t["name"] in show]
        usages, texts = [], []
        for turn in range(1, max_turns + 1):
            t0 = time.time()
            r = self.client.chat.completions.create(model=self.model, messages=messages, tools=fns,
                                                    max_tokens=self.max_tokens, **self.extra)
            u = r.usage
            cached = int(getattr(getattr(u, "prompt_tokens_details", None), "cached_tokens", 0) or 0)
            usages.append({"input_tokens": int(u.prompt_tokens) - cached, "cache_creation_input_tokens": 0,
                           "cache_read_input_tokens": cached, "output_tokens": int(u.completion_tokens),
                           "model": r.model, "ms": round((time.time() - t0) * 1000)})
            ch = r.choices[0]
            msg = ch.message
            calls = list(msg.tool_calls or [])
            out = {"role": "assistant", "content": msg.content or ""}
            if calls:
                out["tool_calls"] = [{"id": c.id, "type": "function",
                                      "function": {"name": c.function.name, "arguments": c.function.arguments or "{}"}}
                                     for c in calls]
            messages.append(out)
            if (msg.content or "").strip():
                texts.append(msg.content)
            if not calls:
                stop = "max_tokens" if ch.finish_reason == "length" else str(ch.finish_reason)
                return Result(messages, usages, texts, turn, stop)
            for c in calls:
                try:
                    args = json.loads(c.function.arguments or "{}")
                except ValueError:
                    args = None
                text, is_err = call(c.function.name, args) if isinstance(args, dict) else ("인자가 JSON 객체가 아닙니다.", True)
                messages.append({"role": "tool", "tool_call_id": c.id, "content": text})
        return Result(messages, usages, texts, max_turns, "max_turns")


def make_agent(provider: str, model: str | None = None, effort: str | None = None):
    model = model or PROVIDERS[provider]
    cls = {"anthropic": AnthropicAgent, "openai": OpenAIAgent, "baze": ChatAgent}[provider]
    return cls(model, effort=effort)
