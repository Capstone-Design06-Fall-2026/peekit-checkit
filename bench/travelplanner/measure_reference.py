"""Measure TravelPlanner reference information: tokens to re-read everything vs. only what the plan uses.

    python -I tp_measure.py DATA_DIR

Reads train.csv (has human-annotated plans) and validation.csv. Prints aggregate numbers only.
"""
import ast
import csv
import re
import statistics as st
import sys

import tiktoken

csv.field_size_limit(10**9)
enc = tiktoken.get_encoding("cl100k_base")


def tok(s):
    return len(enc.encode(s, disallowed_special=()))


def rows_of(content):
    lines = [l for l in content.split("\n") if l.strip()]
    if len(lines) <= 1 or "There is no" in content:
        return lines[:1], []
    return lines[:1], lines[1:]


def plan_days(annotated):
    data = ast.literal_eval(annotated)
    for part in data:
        if isinstance(part, list) and part and isinstance(part[0], dict) and "days" in part[0]:
            return part
    raise ValueError("no plan")


def used_keys(days):
    keys = set()
    for d in days:
        t = d.get("transportation") or "-"
        m = re.search(r"Flight Number:\s*(F\d+)", t)
        if m:
            keys.add(("flight", m.group(1)))
        elif t.strip() not in ("-", ""):
            low = t.lower()
            mode = "self-driving" if "self-driving" in low else "taxi" if "taxi" in low else None
            if mode:
                keys.add(("drive", mode + "|" + t.split(",")[1].strip() if "," in t else mode))
        for meal in ("breakfast", "lunch", "dinner"):
            v = (d.get(meal) or "-").strip()
            if v != "-":
                keys.add(("restaurant", v.rsplit(",", 1)[0].strip()))
        for a in (d.get("attraction") or "-").split(";"):
            a = a.strip()
            if a and a != "-":
                keys.add(("attraction", a.rsplit(",", 1)[0].strip()))
        v = (d.get("accommodation") or "-").strip()
        if v != "-":
            keys.add(("accommodation", v.rsplit(",", 1)[0].strip()))
    return keys


def measure(path, with_plan):
    out = []
    for row in csv.DictReader(open(path, newline="", encoding="utf-8")):
        ref = row["reference_information"]
        items = ast.literal_eval(ref)
        all_rows, total_tokens = 0, tok(ref)
        rec = {"tokens_all": total_tokens, "level": row["level"], "days": int(row["days"])}
        lines_by_kind = []
        for it in items:
            head, body = rows_of(it.get("Content", ""))
            all_rows += len(body)
            desc = it.get("Description", "")
            kind = ("flight" if desc.startswith("Flight") else "restaurant" if desc.startswith("Restaurant")
                    else "attraction" if desc.startswith("Attraction") else "accommodation"
                    if desc.startswith("Accommodation") else "drive" if ("driving" in desc.lower() or "taxi" in desc.lower())
                    else "other")
            lines_by_kind.append((kind, desc, head, body))
        rec["rows_all"] = all_rows
        if with_plan:
            keys = used_keys(plan_days(row["annotated_plan"]))
            used_lines, used_heads = set(), set()
            for kind, desc, head, body in lines_by_kind:
                for line in body:
                    for k, name in keys:
                        if k != kind and not (k == "drive" and kind == "drive"):
                            continue
                        probe = name.split("|")[0] if k == "drive" else name
                        if k == "drive" or probe in line:
                            used_lines.add(line)
                            if head:
                                used_heads.add(head[0])
                            break
            rec["rows_used"] = len(used_lines)
            rec["entities_used"] = len(keys)
            rec["tokens_used"] = sum(tok(l) for l in used_lines) + sum(tok(h) for h in used_heads)
        out.append(rec)
    return out


def summarize(name, recs, with_plan):
    ta = [r["tokens_all"] for r in recs]
    ra = [r["rows_all"] for r in recs]
    print(f"[{name}] queries {len(recs)}")
    print(f"  reference info tokens (cl100k): mean {st.mean(ta):,.0f}, median {st.median(ta):,.0f}, "
          f"min {min(ta):,}, max {max(ta):,}")
    print(f"  reference rows: mean {st.mean(ra):,.0f}, median {st.median(ra):,.0f}")
    for days in (3, 5, 7):
        sub = [r["tokens_all"] for r in recs if r["days"] == days]
        if sub:
            print(f"    {days}-day trips: n {len(sub)}, mean tokens {st.mean(sub):,.0f}")
    if with_plan:
        ru = [r["rows_used"] for r in recs]
        frac = [r["rows_used"] / r["rows_all"] for r in recs if r["rows_all"]]
        tu = [r["tokens_used"] for r in recs]
        tfrac = [r["tokens_used"] / r["tokens_all"] for r in recs]
        eu = [r["entities_used"] for r in recs]
        print(f"  plan entities used: mean {st.mean(eu):.1f}, median {st.median(eu):.0f}")
        print(f"  rows the plan uses: mean {st.mean(ru):.1f} of {st.mean(ra):,.0f} "
              f"(per-query share: mean {100 * st.mean(frac):.1f}%, median {100 * st.median(frac):.1f}%)")
        print(f"  tokens of only those rows (+ table headers): mean {st.mean(tu):,.0f} "
              f"(share of all: mean {100 * st.mean(tfrac):.1f}%, median {100 * st.median(tfrac):.1f}%)")


def main():
    d = sys.argv[1].rstrip("/")
    tr = measure(f"{d}/train.csv", True)
    va = measure(f"{d}/validation.csv", False)
    summarize("train (human-annotated plans)", tr, True)
    summarize("validation", va, False)


if __name__ == "__main__":
    main()
