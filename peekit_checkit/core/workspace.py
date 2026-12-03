"""A workspace persists observed reads and the evidence for the next edit to each target."""

import json
import time
from collections.abc import Sequence
from contextlib import contextmanager
from pathlib import Path

from .evidence import FileRef, file_name, file_version, observed_version, selected_value, value_hash
from .sources import SCHEME_RE, LocalFileSource, SourceRef, SourceRegistry, SourceSnapshot, to_source_ref
from .state import ProjectState
from .world import STRENGTH


def _versions_consistent(peek_version: str, snap: SourceSnapshot) -> bool:
    """Confirm a read snapshot did not change mid-check relative to its peek version."""
    candidates = (snap.version, *snap.metadata.get("versions", ()))
    if peek_version in candidates:
        return True
    peek_kind = peek_version.partition(":")[0] if ":" in peek_version else "hash"
    same_kind = [v for v in candidates if (v.partition(":")[0] if ":" in v else "hash") == peek_kind]
    return not same_kind


def _target_name(root: Path, target: str) -> str:
    """PeekIt guards edits to workspace files. External sources are evidence only."""
    if SCHEME_RE.match(target):
        raise ValueError("수정 대상은 작업 폴더 안의 파일만 지정할 수 있습니다. 외부 소스는 sources에 넣어 주세요.")
    return file_name(root, target)


class Workspace:
    def __init__(self, root: str | Path, *, registry: SourceRegistry | None = None):
        self.root = Path(root).resolve(strict=True)
        if not self.root.is_dir():
            raise ValueError("작업 폴더가 필요합니다.")
        self.state = ProjectState(self.root)
        self.db_file = self.state.folder / "workspace.sqlite3"
        self.registry = registry if registry is not None else SourceRegistry(default=LocalFileSource(self.root))

    @contextmanager
    def _db(self):
        db = self.state.connect(self.db_file, timeout=5)
        try:
            schema = db.execute("PRAGMA user_version").fetchone()[0]
            if schema > 4:
                raise ValueError("작업 기록이 더 새 버전의 피킷에서 저장됐습니다.")
            if schema < 4:
                db.executescript("""
                    BEGIN IMMEDIATE;
                    CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
                    CREATE TABLE IF NOT EXISTS reads (session TEXT, path TEXT, version TEXT, PRIMARY KEY(session,path));
                    CREATE TABLE IF NOT EXISTS plans (target TEXT PRIMARY KEY, revision INTEGER NOT NULL,
                        label TEXT NOT NULL, baseline TEXT, sources TEXT NOT NULL, pending INTEGER NOT NULL);
                    CREATE TABLE IF NOT EXISTS claims (target TEXT PRIMARY KEY, session TEXT, call_id TEXT,
                        revision INTEGER, expires REAL, UNIQUE(session,call_id));
                    CREATE TABLE IF NOT EXISTS gaps (target TEXT PRIMARY KEY, label TEXT, reason TEXT);
                    CREATE TABLE IF NOT EXISTS tasks (session TEXT, task_id TEXT, label TEXT NOT NULL,
                        target TEXT, revision INTEGER, PRIMARY KEY(session,task_id));
                    CREATE TABLE IF NOT EXISTS writes (target TEXT PRIMARY KEY, revision INTEGER, session TEXT, version TEXT);
                    PRAGMA user_version=4;
                    COMMIT;
                """)
            with db:
                yield db
        finally:
            db.close()

    def enabled(self) -> bool:
        return self.state.enabled()

    def set_enabled(self, enabled: bool):
        if not enabled:
            self.state.set_consent(False)
            return
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            if not self.enabled():
                db.execute("DELETE FROM claims")
                db.execute("DELETE FROM settings WHERE key='last_check' OR key LIKE 'prompt:%'")
                self.state.set_consent(True)

    def setting(self, key: str):
        if self.db_file.exists():
            with self._db() as db:
                row = db.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
                if row:
                    return json.loads(row[0])
        return None

    def record(self, key: str, value):
        with self._db() as db:
            db.execute("INSERT OR REPLACE INTO settings VALUES (?,?)", (key, json.dumps(value, ensure_ascii=False)))

    def previous_reads(self, session: str) -> list[str]:
        if not self.db_file.exists():
            return []
        with self._db() as db:
            rows = db.execute("""SELECT path FROM reads WHERE session!=? AND version IS NOT NULL
                                 GROUP BY path ORDER BY max(rowid) DESC LIMIT 5""", (session,))
            return [r["path"] for r in rows]

    def note_task(self, session: str, task_id: str, label: str):
        """Keep an ordinary host task resumable even before it has any verified dependencies."""
        with self._db() as db:
            db.execute("""INSERT INTO tasks(session,task_id,label) VALUES (?,?,?)
                          ON CONFLICT(session,task_id) DO UPDATE SET label=excluded.label""", (session, task_id, label))

    def close_task(self, session: str, task_id: str, *, deleted: bool):
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT target,revision FROM tasks WHERE session=? AND task_id=?",
                             (session, task_id)).fetchone()
            if not row:
                return
            if row["target"] is not None:
                if db.execute("SELECT 1 FROM claims WHERE target=? AND expires>?",
                              (row["target"], time.time())).fetchone():
                    return
                if deleted:
                    finish = True
                else:
                    written = db.execute("SELECT version FROM writes WHERE target=? AND revision=? AND session=?",
                                         (*row, session)).fetchone()
                    finish = written and file_version(self.root / file_name(self.root, row["target"])) == written["version"]
                if finish:
                    # A later revision or an in-flight edit is a different operation.
                    db.execute("UPDATE plans SET pending=0 WHERE target=? AND revision=?", tuple(row))
                    if deleted:
                        db.execute("""DELETE FROM gaps WHERE target=? AND NOT EXISTS
                                      (SELECT 1 FROM plans WHERE target=? AND pending=1)""", (row["target"], row["target"]))
                elif not deleted:
                    return  # A task status alone cannot confirm a write.
            db.execute("DELETE FROM tasks WHERE session=? AND task_id=?", (session, task_id))

    def observe(self, session: str, path: str, content: str | None) -> bool:
        """Record only a complete successful read consistent with what the host actually returned."""
        name = self.registry.normalize(path)
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            version = self.registry.observe(name, content)
            db.execute("INSERT OR REPLACE INTO reads VALUES (?,?,?)", (session, name, version))
        return version is not None

    def observe_source(self, session: str, uri: str) -> SourceSnapshot:
        """Fetch a source directly through the registry and record its observed version for this session."""
        snap = self.registry.read(uri)
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("INSERT OR REPLACE INTO reads VALUES (?,?,?)", (session, snap.uri, snap.version))
        return snap

    def record_read(self, session: str, uri: str, version: str):
        """Record the version of a source that PeekIt's own read tool returned to this session."""
        name = self.registry.normalize(uri)
        with self._db() as db:
            db.execute("INSERT OR REPLACE INTO reads VALUES (?,?,?)", (session, name, version))

    @staticmethod
    def _read_version(db, session: str, name: str):
        row = db.execute("SELECT version FROM reads WHERE session=? AND path=?", (session, name)).fetchone()
        return row["version"] if row else None

    def _verified_sources(self, db, session, sources, prior):
        old_refs = {(r["path"], r["pointer"], r["use"]): r for r in json.loads(prior["sources"])} if prior else {}
        refs = []
        inputs: dict[str, SourceSnapshot] = {}
        for raw_ref in sources:
            ref = to_source_ref(raw_ref)
            name = self.registry.normalize(ref.uri)
            if name not in inputs:
                inputs[name] = self.registry.read(name)
            snap = inputs[name]
            item = {"path": name, "pointer": ref.pointer, "use": ref.use, "version": snap.version}
            if ref.pointer is not None:
                item["value_hash"] = value_hash(selected_value(snap.data, ref.pointer))
            previous = old_refs.get((name, ref.pointer, ref.use))
            same_input = previous and (previous["version"] == snap.version or
                          (ref.pointer is not None and previous["value_hash"] == item["value_hash"]))
            if not same_input and self._read_version(db, session, name) != snap.version:
                raise ValueError(f"이 세션에서 근거 파일을 다시 읽어 주세요: {name}")
            refs.append(item)
        return json.dumps(refs, ensure_ascii=False, sort_keys=True)

    def checkpoint(self, session: str, target: str, label: str | None, sources: Sequence[FileRef | SourceRef],
                   revision: int = 0, *, task_id: str | None = None) -> int:
        """Bind an action to observed input versions. Subsequent edits supply the last known revision."""
        target = _target_name(self.root, target)
        if not sources:
            raise ValueError("실제로 읽은 근거가 필요합니다.")
        if type(revision) is not int or revision < 0:
            raise ValueError("작업 버전을 확인해 주세요.")
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT * FROM plans WHERE target=?", (target,)).fetchone()
            prior = row if row and row["pending"] and row["revision"] == revision else None
            if label is None and prior:
                label = prior["label"]
            if not isinstance(label, str) or not label.strip():
                raise ValueError("다음 행동의 제목이 필요합니다.")
            baseline = file_version(self.root / target)
            target_known = prior and prior["baseline"] == baseline
            if baseline is not None and not target_known and self._read_version(db, session, target) != baseline:
                raise ValueError(f"수정할 파일을 다시 읽어 주세요: {target}")
            encoded = self._verified_sources(db, session, sources, prior)
            same = row and row["pending"] and (row["label"], row["baseline"], row["sources"]) == (label, baseline, encoded)
            current = row["revision"] if row else 0
            if not same:
                allowed = {current} if row and row["pending"] else {0, current}
                if revision not in allowed:
                    raise ValueError(f"작업 버전이 달라졌습니다: {target} (revision {current})")
                if db.execute("SELECT 1 FROM claims WHERE target=? AND expires>?", (target, time.time())).fetchone():
                    raise ValueError("다른 수정이 진행 중입니다.")
                current += 1
                db.execute("INSERT OR REPLACE INTO plans VALUES (?,?,?,?,?,1)",
                           (target, current, label, baseline, encoded))
            db.execute("DELETE FROM gaps WHERE target=?", (target,))
            if task_id:
                db.execute("INSERT OR REPLACE INTO tasks VALUES (?,?,?,?,?)", (session, task_id, label, target, current))
            return current

    def unverified(self, target: str, label: str, reason: str, revision: int, session: str, task_id: str):
        """A native task may succeed even when its declared evidence could not be verified."""
        name = _target_name(self.root, target)
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            plan = db.execute("SELECT revision FROM plans WHERE target=? AND pending=1", (name,)).fetchone()
            if not plan or plan["revision"] == revision:
                db.execute("INSERT OR REPLACE INTO gaps VALUES (?,?,?)", (name, label, reason))
                if task_id:
                    db.execute("INSERT OR REPLACE INTO tasks VALUES (?,?,?,?,?)", (session, task_id, label, name, revision))

    @staticmethod
    def _gap(row):
        return {"target": row["target"], "revision": row["revision"], "action": row["label"], "verdict": "BLOCK",
                "changes": [{"verdict": "BLOCK", "path": row["target"], "reason": row["reason"]}]}

    def _check(self, row):
        target = row["target"]
        reasons = []

        def note(code, path, why, **extra):
            reasons.append({"verdict": code, "path": path, "reason": why, **extra})

        try:
            name = file_name(self.root, target)
            if file_version(self.root / name) != row["baseline"]:
                note("BLOCK", target, "수정할 파일이 바뀌었습니다. 다시 읽어 주세요.")
        except (OSError, ValueError) as exc:
            note("BLOCK", target, str(exc))
        peeks, snapshots = {}, {}
        refs = json.loads(row["sources"])
        for ref in refs:
            path = ref["path"]
            try:
                if path not in peeks:
                    peeks[path] = self.registry.peek(path)
                peek = peeks[path]
                if peek.status == "missing":
                    note("BLOCK", path, "작성 근거가 사라졌습니다.")
                    continue
                if peek.status == "ok" and ref["version"] == peek.version:
                    continue
                pointer = ref["pointer"]
                if peek.status == "ok" and pointer is None:
                    note("REPLAN", path, "행동의 근거 파일이 바뀌었습니다.")
                    continue
                if path not in snapshots:
                    snap = self.registry.read(path)
                    if peek.status == "ok" and not _versions_consistent(peek.version, snap):
                        raise ValueError("확인 중 파일이 바뀌었습니다. 다시 확인해 주세요.")
                    snapshots[path] = snap
                snap = snapshots[path]
                if snap.version == ref["version"] or ref["version"] in snap.metadata.get("versions", ()):
                    continue
                if pointer is None:
                    note("REPLAN", path, "행동의 근거 파일이 바뀌었습니다.")
                    continue
                value = selected_value(snap.data, pointer)
                if value_hash(value) != ref["value_hash"]:
                    code = "REPLAN" if ref["use"] == "condition" else "REFRESH"
                    detail = {"pointer": pointer}
                    if len(json.dumps(value, ensure_ascii=False)) <= 160:
                        detail["value"] = value
                    note(code, path, "행동에 쓰인 값이 바뀌었습니다.", **detail)
            except (OSError, ValueError, RecursionError) as exc:
                note("BLOCK", path, str(exc))
        verdict = max((x["verdict"] for x in reasons), key=STRENGTH.get, default="KEEP")
        return {"target": target, "revision": row["revision"], "action": row["label"], "verdict": verdict,
                "changes": reasons}

    def resume(self, *, adapters=()) -> list[dict]:
        """Check pending file actions plus any supplied domain adapters implementing resume()."""
        rows, gaps, tasks = [], [], []
        if self.db_file.exists():
            with self._db() as db:
                db.execute("BEGIN")
                rows = db.execute("SELECT * FROM plans WHERE pending=1 ORDER BY target").fetchall()
                gaps = db.execute("""SELECT g.*, coalesce(p.revision,0) AS revision FROM gaps g
                                      LEFT JOIN plans p ON p.target=g.target AND p.pending=1 ORDER BY g.target""").fetchall()
                tasks = db.execute("SELECT task_id,label FROM tasks WHERE target IS NULL ORDER BY rowid").fetchall()
        blocked = {g["target"] for g in gaps}
        result = [self._gap(g) for g in gaps] + [self._check(row) for row in rows if row["target"] not in blocked]
        for task in tasks:
            result.append({"kind": "unbound", "target": f"Task {task['task_id']}", "revision": 0,
                           "action": task["label"], "verdict": "BLOCK", "changes": [
                               {"verdict": "BLOCK", "path": "", "reason": "이 행동에 쓰인 근거가 아직 연결되지 않았습니다."}]})
        for adapter in adapters:
            result.extend(adapter.resume())
        return result

    def begin_write(self, session: str, call_id: str, path: str) -> dict | None:
        """Check the current disk state at the native write boundary and reserve a matching edit."""
        name = file_name(self.root, path)
        if not call_id:
            raise ValueError("수정 요청 ID가 없습니다.")
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT * FROM plans WHERE target=? AND pending=1", (name,)).fetchone()
            gap = db.execute("SELECT *, ? AS revision FROM gaps WHERE target=?", (row["revision"] if row else 0, name)).fetchone()
            if gap:
                return self._gap(gap)
            if row:
                check = self._check(row)
                if check["verdict"] != "KEEP":
                    return check
            else:
                # Plain edits also protect the target the agent read. They have no declared source rules.
                seen = self._read_version(db, session, name)
                if seen is not None and seen != file_version(self.root / name):
                    raise ValueError(f"수정하기 전에 현재 파일을 다시 읽어 주세요: {name}")
            db.execute("DELETE FROM claims WHERE expires<=?", (time.time(),))
            claim = db.execute("SELECT session,call_id FROM claims WHERE target=?", (name,)).fetchone()
            if claim and tuple(claim) != (session, call_id):
                raise ValueError("다른 세션이 이 파일을 수정 중입니다.")
            db.execute("INSERT OR REPLACE INTO claims VALUES (?,?,?,?,?)",
                       (name, session, call_id, row["revision"] if row else 0, time.time() + 120))
        return None

    def finish_write(self, session: str, call_id: str, success: bool, *, complete: bool = True,
                     content: str | None = None):
        """SDK callers may confirm the action. Native hooks wait for the matching task completion."""
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            claim = db.execute("SELECT target,revision FROM claims WHERE session=? AND call_id=?",
                               (session, call_id)).fetchone()
            if claim:
                if success:
                    if complete:
                        db.execute("UPDATE plans SET pending=0 WHERE target=? AND revision=?", tuple(claim))
                    elif claim["revision"]:
                        version = observed_version(self.root / file_name(self.root, claim["target"]), content)
                        if version is not None:
                            db.execute("UPDATE plans SET baseline=? WHERE target=? AND revision=?", (version, *claim))
                            db.execute("INSERT OR REPLACE INTO writes VALUES (?,?,?,?)", (*claim, session, version))
                    db.execute("DELETE FROM reads WHERE session=? AND path=?", (session, claim["target"]))
                    shown = db.execute("SELECT value FROM settings WHERE key='last_check'").fetchone()
                    if shown and json.loads(shown[0])["result"]["target"] == claim["target"]:
                        db.execute("DELETE FROM settings WHERE key='last_check'")
                db.execute("DELETE FROM claims WHERE session=? AND call_id=?", (session, call_id))
