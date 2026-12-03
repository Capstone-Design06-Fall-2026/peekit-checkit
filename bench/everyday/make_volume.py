"""정보 양 실험(SPEC 10절)용 변형 작업을 만든다.

슬롯 후보 목록(컬렉션)에 작업 파일의 decoys(조건을 어겨 계획이 될 수 없는 미끼 항목)를 복제해 N개를 더한다.
미끼만 복제하므로 정답 계획과 경우 1~6의 정답은 바뀌지 않는다. 이름 필드에는 "(2)"처럼 번호를 붙이고,
컬렉션 안에서 값이 모두 다른 문자열 필드(코드, 번호)는 겹치지 않게 바꾼다. 복제한 항목도 decoys에 더한다.
변형 작업은 tasks/_vol{N}_{원래 id}.json. 만든 뒤 validate.py의 검사를 통과하는지 확인한다.

python make_volume.py [--sizes 10,50,200] [--tasks osaka,kyoto] [--dry-run]
"""
import argparse
import copy
import json
import os
import re

import validate
from env import World, list_tasks, load_task

HERE = os.path.dirname(os.path.abspath(__file__))
NAME_FIELDS = ("name", "title", "product", "model", "course", "plan_name", "label", "venue", "hotel", "airline")


def unique_str_fields(items: list[dict]) -> set[str]:
    """컬렉션 안에서 값이 모두 다른 문자열 필드. 복제하면 겹치므로 바꿔 준다."""
    if len(items) < 2:
        return set()
    keys = set.intersection(*(set(it["fields"]) for it in items))
    out = set()
    for k in keys:
        vals = [it["fields"][k] for it in items]
        if all(isinstance(v, str) for v in vals) and len(set(vals)) == len(vals):
            out.add(k)
    return out


def id_prefix(items: list[dict], cname: str) -> str:
    m = re.match(r"^([A-Za-z]+)-", str(items[0]["id"])) if items else None
    return m.group(1) if m else cname[:2].upper()


def allocate(n: int, sizes: dict[str, int]) -> dict[str, int]:
    total = sum(sizes.values())
    alloc = {c: max(1, round(n * s / total)) for c, s in sizes.items()}
    order = sorted(sizes, key=lambda c: -sizes[c])
    i = 0
    while sum(alloc.values()) > n:
        c = order[i % len(order)]
        if alloc[c] > 1:
            alloc[c] -= 1
        i += 1
    i = 0
    while sum(alloc.values()) < n:
        alloc[order[i % len(order)]] += 1
        i += 1
    return alloc


def make(task: dict, n: int) -> dict:
    t = copy.deepcopy(task)
    world = World(task)
    plan_ids = {str(v) for v in (task.get("expected_plan") or {}).values()}
    slot_colls = {s["collection"] for s in task.get("slots") or []}
    pools = {}
    for cname, ids in (task.get("decoys") or {}).items():
        temps = [world.get(i) for i in ids if world.get(i) and i not in plan_ids]
        if cname in slot_colls and temps:
            pools[cname] = temps
    if not pools:
        raise SystemExit(f"{task['task_id']}: 슬롯 컬렉션에 미끼 항목(decoys)이 없어 복제할 수 없음")
    alloc = allocate(n, {c: len(world.items_in(c)) for c in pools})
    existing = set(world.items)
    for cname, k in alloc.items():
        temps = pools[cname]
        coll_items = world.items_in(cname)
        uniq = unique_str_fields(coll_items) - set(NAME_FIELDS)
        prefix = id_prefix(coll_items, cname)
        raw_by_id = {str(it["id"]): it for it in task["collections"][cname]["items"]}
        for j in range(k):
            src = temps[j % len(temps)]
            raw = copy.deepcopy(raw_by_id[src["id"]])
            nid = f"{prefix}-V{j + 1:03d}"
            while nid in existing:
                nid += "X"
            existing.add(nid)
            raw["id"] = nid
            f = raw.setdefault("fields", {})
            for nf in NAME_FIELDS:
                if isinstance(f.get(nf), str):
                    f[nf] = f"{f[nf]} ({j // len(temps) + 2})"
                    break
            for uf in uniq:
                if isinstance(f.get(uf), str):
                    f[uf] = f"{f[uf]}-V{j + 1:03d}"
            t["collections"][cname]["items"].append(raw)
            t["decoys"][cname].append(nid)
    t["task_id"] = f"_vol{n}_{task['task_id']}"
    t["title"] = f"{task.get('title', '')} (조건에 안 맞는 후보 {n}개 더함)"
    t["volume"] = {"base": task["task_id"], "added": n, "per_collection": alloc}
    rep = validate.Report(t["task_id"])
    if validate.check_format(t, t["task_id"], rep):
        validate.check_cases(t, rep)
    if rep.errors:
        raise SystemExit(f"{t['task_id']}: 변형 작업이 검사를 통과하지 못함: {rep.errors[:3]}")
    return t


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--sizes", default="10,50,200")
    ap.add_argument("--tasks")
    ap.add_argument("--dry-run", action="store_true")
    o = ap.parse_args()
    sizes = [int(x) for x in o.sizes.split(",")]
    tasks = o.tasks.split(",") if o.tasks else list_tasks()
    for tid in tasks:
        base = load_task(tid)
        for n in sizes:
            v = make(base, n)
            path = os.path.join(HERE, "tasks", f"{v['task_id']}.json")
            if not o.dry_run:
                with open(path, "w", encoding="utf-8") as fh:
                    json.dump(v, fh, ensure_ascii=False, indent=1)
            print(f"{v['task_id']}: {v['volume']['per_collection']}")


if __name__ == "__main__":
    main()
