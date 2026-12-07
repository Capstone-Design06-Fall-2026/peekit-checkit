"""Local internship draft checkpoints. A saved revision records the inputs the author saw.

What a draft relies on (the posting still open, the question limits, the materials the answers are based on)
is not written here: each save goes through the core's preprocessing, and every review is the engine's check.
"""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from contextlib import closing
from pathlib import Path

from ..core import engine
from ..core.evidence import changed_files, file_name, fingerprint
from ..core.preprocess import PlanInput, preprocess
from ..core.sources import LocalFileSource, SourceRegistry
from ..providers import ConfiguredLLM
from .state import ProjectState

OLD_FORMAT = "이전 형식으로 저장된 초안입니다. 다시 저장해 주세요."


def digest(value) -> str:
    data = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(data.encode()).hexdigest()


def questions(fields: dict) -> list[str]:
    return sorted((key for key in fields if re.fullmatch(r"q[1-9][0-9]*", key)), key=lambda key: int(key[1:]))


def load_posting(path: Path) -> dict:
    item = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(item, dict) or not isinstance(item.get("fields"), dict):
        raise ValueError("공고에는 id와 fields가 필요합니다.")
    if not isinstance(item.get("detail", ""), str):
        raise ValueError("공고 본문(detail)은 문자열이어야 합니다.")
    fields = item["fields"]
    for name, value in {"id": item.get("id"), "company": fields.get("company")}.items():
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"공고의 {name} 값이 비어 있습니다.")
    keys = questions(fields)
    if not keys:
        raise ValueError("공고에 자기소개서 문항(q1 등)이 필요합니다.")
    for key in keys:
        limit = fields.get(f"{key}_max_len")
        if not isinstance(fields[key], str) or not fields[key].strip():
            raise ValueError(f"{key} 문항 내용이 비어 있습니다.")
        if limit is not None and (type(limit) is not int or limit < 1):
            raise ValueError(f"{key} 글자 수 제한은 양의 정수여야 합니다.")
    return {"id": item["id"], "fields": fields, "detail": item.get("detail", "")}


def changed_fields(before: dict, current: dict) -> dict:
    old, new = before["posting"]["fields"], current["posting"]["fields"]
    return {k: new.get(k) for k in sorted(old.keys() | new.keys()) if old.get(k) != new.get(k)}


class DraftWorkspace:
    def __init__(self, root: Path, *, llm=None, registry: SourceRegistry | None = None):
        self.root = root.resolve(strict=True)
        self.state = ProjectState(self.root)
        self.db_file = self.state.folder / "drafts.sqlite3"
        self.llm = llm if llm is not None else ConfiguredLLM()
        self.registry = registry if registry is not None else SourceRegistry(default=LocalFileSource(self.root))

    def name(self, name: str) -> str:
        # Older draft databases use canonical paths as their keys.
        file_name(self.root, name)
        return (self.root / name).resolve().relative_to(self.root).as_posix()

    def connect(self) -> sqlite3.Connection:
        db = self.state.connect(self.db_file, timeout=10)
        try:
            db.execute("""CREATE TABLE IF NOT EXISTS drafts (
                posting TEXT PRIMARY KEY, revision INTEGER NOT NULL, snapshot TEXT NOT NULL,
                answers TEXT NOT NULL, request_hash TEXT NOT NULL, registration TEXT)""")
            if "registration" not in {row[1] for row in db.execute("PRAGMA table_info(drafts)")}:
                db.execute("ALTER TABLE drafts ADD COLUMN registration TEXT")
            return db
        except BaseException:
            db.close()
            raise

    def list(self) -> list[dict]:
        if not self.db_file.exists():
            return []
        with closing(self.connect()) as db:
            return [dict(row) for row in db.execute("SELECT posting, revision FROM drafts ORDER BY posting")]

    def saved(self, name: str) -> dict | None:
        if not self.db_file.exists():
            return None
        with closing(self.connect()) as db:
            row = db.execute("SELECT * FROM drafts WHERE posting = ?", (name,)).fetchone()
        if row is None:
            return None
        registration = json.loads(row["registration"]) if row["registration"] else engine.invalid({}, [OLD_FORMAT])
        return {"revision": row["revision"], "snapshot": json.loads(row["snapshot"]),
                "answers": json.loads(row["answers"]), "registration": registration}

    def decision(self, saved: dict | None, current: dict) -> dict:
        """The engine's verdict on the saved plan, plus what changed in the posting and materials as data."""
        if saved is None:
            return {"verdict": None, "reasons": ["저장된 초안이 없습니다."]}
        before = saved["snapshot"]
        if before["posting"]["id"] != current["posting"]["id"]:
            return {"verdict": "BLOCK", "reasons": ["같은 파일의 공고 ID가 바뀌었습니다."]}
        result = engine.check(saved["registration"], self.registry)
        return {"verdict": result["verdict"], "reasons": result["blocks"] + result["replans"] + result["refresh"],
                "changed_sources": changed_files(before["materials"], current["materials"]),
                "changed_fields": changed_fields(before, current)}

    def resume(self) -> list[dict]:
        """Present saved applications through the same workspace resume and UI contract."""
        actions = []
        for draft in self.list():
            name = draft["posting"]
            try:
                result = self.review(name)
            except (OSError, ValueError) as exc:
                result = {"verdict": "BLOCK", "reasons": [str(exc)]}
            code = result["verdict"]
            if code == "KEEP" and not result["unanswered"]:
                continue
            actions.append({"kind": "application", "target": name, "revision": draft["revision"],
                            "action": "지원서 초안 이어 쓰기", "verdict": code,
                            "unanswered": result.get("unanswered", []), "over_limit": result.get("over_limit", {}),
                            "changes": [{"verdict": code, "path": name, "reason": why} for why in result["reasons"]]})
        return actions

    def sources(self, name: str, paths: list[str], read_text: set[str] | None) -> tuple[dict, dict]:
        """Hash every registered source. None includes all source text in the model response."""
        if not paths:
            raise ValueError("이력서나 프로젝트 경험 파일을 한 개 이상 지정해 주세요.")
        if not (self.root / name).is_file():
            raise ValueError(f"공고를 읽을 수 없습니다: {name}")
        posting = load_posting(self.root / name)
        versions, contents = {}, {}
        for raw in paths:
            path = self.name(raw)
            if path == name or path in versions:
                raise ValueError("공고와 작성 자료는 서로 다른 파일이어야 합니다.")
            file = self.root / path
            if not file.is_file():
                raise ValueError(f"작성 자료를 읽을 수 없습니다: {path}")
            data = file.read_bytes()
            decoded = data.decode("utf-8")
            versions[path] = fingerprint(data)
            if read_text is None or path in read_text:
                contents[path] = decoded
        return {"posting": posting, "materials": versions}, contents

    def review(self, posting: str, materials: list[str] | None = None, *, full: bool = False,
               question_ids: list[str] | None = None, read_materials: list[str] | None = None) -> dict:
        name = self.name(posting)
        saved = self.saved(name)
        before = saved["snapshot"] if saved else None
        paths = materials
        if paths is None:
            paths = list(before["materials"]) if before else []
        answers = saved["answers"] if saved else {}
        selected = question_ids is not None or read_materials is not None
        read_text = {self.name(p) for p in read_materials or []} if selected or not full else None
        if read_text and not read_text.issubset(self.name(p) for p in paths):
            raise ValueError("이 공고에 등록한 작성 자료만 골라 읽을 수 있습니다.")
        try:
            snapshot, contents = self.sources(name, paths, read_text)
        except (OSError, ValueError) as err:
            if not saved:
                raise
            blocked = {"posting": name, "revision": saved["revision"], "verdict": "BLOCK", "reasons": [str(err)]}
            if full and not selected:
                blocked.update(last_saved_form=before["posting"], answers=answers)
            elif selected:
                blocked["last_saved_answers"] = {k: answers[k] for k in question_ids or [] if k in answers}
            return blocked
        decision = self.decision(saved, snapshot)
        fields = snapshot["posting"]["fields"]
        keys = questions(fields)
        if set(question_ids or []) - set(keys):
            raise ValueError("현재 공고에 없는 문항을 요청했습니다.")
        over_limit = {k: {"chars": len(answers[k]), "limit": fields[f"{k}_max_len"]}
                      for k in keys if k in answers and fields.get(f"{k}_max_len") is not None
                      and len(answers[k]) > fields[f"{k}_max_len"]}
        result = {"posting": name, "revision": saved["revision"] if saved else 0,
                  "evidence": digest([name, snapshot]), **decision,
                  "unanswered": [key for key in keys if not answers.get(key)],
                  "over_limit": over_limit,
                  "materials": list(snapshot["materials"])}
        if selected:
            result["questions"] = {k: {"prompt": fields[k], "max_len": fields.get(f"{k}_max_len"),
                                       "answer": answers.get(k)} for k in question_ids or []}
            result["source_text"] = contents
        elif full:
            result.update(form=snapshot["posting"], source_text=contents, answers={k: answers[k] for k in keys if k in answers})
            removed = {k: v for k, v in answers.items() if k not in keys}
            if removed:
                result["removed_answers"] = removed
        return result

    def save(self, posting: str, materials: list[str], evidence: str, revision: int, updates: dict[str, str],
             request: str = "") -> dict:
        """Check the answers against the form, preprocess what the draft relies on, then store it. The model call
        runs outside the database transaction; the transaction checks again that nothing moved meanwhile."""
        name = self.name(posting)
        request_hash = digest([name, sorted(materials), evidence, revision, updates])
        saved = self.saved(name)
        with closing(self.connect()) as db:
            row = db.execute("SELECT revision, request_hash FROM drafts WHERE posting = ?", (name,)).fetchone()
        if row and row["request_hash"] == request_hash:
            return {"posting": name, "revision": row["revision"]}
        if revision != (saved["revision"] if saved else 0):
            raise ValueError("다른 세션에서 초안을 먼저 저장했습니다. 현재 초안을 다시 열어 주세요.")
        paths = [self.name(p) for p in materials]
        observed = [self.registry.read(p) for p in [name, *paths]]
        snapshot, _ = self.sources(name, materials, set())
        if digest([name, snapshot]) != evidence:
            raise ValueError("읽은 뒤 자료가 바뀌었습니다. 현재 자료를 확인하고 다시 저장해 주세요.")
        before = saved["snapshot"] if saved else None
        previous = saved["answers"] if saved else {}
        if saved and not saved["registration"].get("invalid"):
            check = self.decision(saved, snapshot)
            if check["verdict"] == "BLOCK":
                raise ValueError("저장 보류: " + ", ".join(check["reasons"]))
        fields = snapshot["posting"]["fields"]
        keys = questions(fields)
        if updates.keys() - set(keys):
            raise ValueError("현재 공고에 없는 문항이 포함돼 있습니다.")
        answers = {k: previous[k] for k in keys if k in previous}
        answers.update(updates)
        if before:
            old = before["posting"]
            form_keys = set(keys) | set(questions(old["fields"]))
            editorial = set(changed_fields(before, snapshot)) - {"deadline", *form_keys,
                                                                 *(f"{k}_max_len" for k in form_keys)}
            review_all = (before["materials"] != snapshot["materials"] or old["detail"] != snapshot["posting"]["detail"]
                          or bool(editorial))
            unreviewed = [k for k in answers if k not in updates and (review_all or old["fields"].get(k) != fields[k])]
            if unreviewed:
                raise ValueError("바뀐 근거로 답을 재확인해 주세요: " + ", ".join(unreviewed))
        for key, answer in answers.items():
            limit = fields.get(f"{key}_max_len")
            if not answer.strip() or (limit is not None and len(answer) > limit):
                raise ValueError(f"{key} 답변이 비어 있거나 글자 수 제한({limit})을 넘었습니다.")
        if not isinstance(request, str) or not request.strip():
            raise ValueError("사용자의 요청이 필요합니다.")
        plan = {"choices": {}, "steps": [{"action": "save_draft", "target": name, "args": answers}]}
        context = (f"The plan saves local answers to the application questions of the posting {name}; it never "
                   "submits. args are the answers by question id. The other sources are the applicant's own "
                   "materials the answers are based on.")
        out = preprocess(PlanInput(request=request, plan=plan, observed=observed, context=context),
                         self.registry, self.llm)
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT revision FROM drafts WHERE posting = ?", (name,)).fetchone()
            if revision != (row["revision"] if row else 0):
                raise ValueError("다른 세션에서 초안을 먼저 저장했습니다. 현재 초안을 다시 열어 주세요.")
            current, _ = self.sources(name, materials, set())
            if digest([name, current]) != evidence:
                raise ValueError("읽은 뒤 자료가 바뀌었습니다. 현재 자료를 확인하고 다시 저장해 주세요.")
            db.execute("INSERT OR REPLACE INTO drafts VALUES (?, ?, ?, ?, ?, ?)",
                       (name, revision + 1, json.dumps(snapshot, ensure_ascii=False),
                        json.dumps(previous | answers, ensure_ascii=False), request_hash,
                        json.dumps(out.registration, ensure_ascii=False)))
        return {"posting": name, "revision": revision + 1, "registered": out.ok, "errors": out.errors,
                "warnings": out.warnings}
