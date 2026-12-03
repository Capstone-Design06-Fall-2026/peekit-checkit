"""A stand-in for PeekIt's internal model in runtime tests: it answers with the rules a test gives it."""
import json

NONE = ""


def spec(*, bindings=(), watches=(), conditions=(), contracts=()):
    return {"choices": [], "conditions": list(conditions), "watches": list(watches), "bindings": list(bindings),
            "budget": {"limit": 0, "terms": []}, "contracts": list(contracts)}


def value(arg, source, path, step=0):
    return {"step": step, "arg": arg, "kind": "value", "ref": f"{source}#{path}", "times": 1, "max_len": NONE}


def text(arg, source, max_len_path, step=0):
    return {"step": step, "arg": arg, "kind": "text", "ref": NONE, "times": 1, "max_len": f"{source}#{max_len_path}"}


def watch(source, path="", reason="작성 근거"):
    return {"source": source, "path": path, "reason": reason}


def condition(source, path, op, literal, reason="계획의 전제"):
    return {"source": source, "path": path, "op": op, "value": json.dumps(literal, ensure_ascii=False),
            "reason": reason}


def planned_args(prompt: str, step: int = 0) -> dict:
    """The arguments of a plan step as the prompt shows them to the model."""
    plan = json.loads(prompt.split("<plan>")[1].split("</plan>")[0])
    return plan["steps"][step]["args"]


class FakeLLM:
    """Answers every call with the same rules (or the next of several, or what a function of the prompt
    returns), and keeps the prompts it saw."""

    def __init__(self, *answers):
        self.answers = list(answers)
        self.prompts = []

    def structured(self, system, prompt, schema):
        self.prompts.append(prompt)
        answer = self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]
        if isinstance(answer, Exception):
            raise answer
        if callable(answer):
            answer = answer(prompt)
        return json.loads(json.dumps(answer)), {"input_tokens": 10, "output_tokens": 5}
