"""Line diff for text sources, so a watch on some lines of a file ignores changes to the rest of it.

hunks() is a histogram diff (the algorithm of git diff --histogram, a generalization of patience diff): in each
region it anchors on the common run whose rarest line occurs least often in the old text, then splits around it.
Unique lines such as headings anchor first, so a hunk does not slide over common lines such as "}" or blank lines
into the neighbouring section, as a minimal (Myers) diff may. A region with no usable anchor is one hunk.
"""
from __future__ import annotations

from collections.abc import Sequence

MAX_CHAIN = 64      # lines more common than this in a region are not tried as anchors (as in JGit)


def _anchor(a: Sequence[str], alo: int, ahi: int, b: Sequence[str], blo: int, bhi: int):
    """The common run (a_start, a_end, b_start, b_end) whose rarest line is rarest in a, the longest among ties."""
    where: dict[str, list[int]] = {}
    for i in range(alo, ahi):
        where.setdefault(a[i], []).append(i)
    best, found = None, None
    j = blo
    while j < bhi:
        occ = where.get(b[j])
        if not occ or len(occ) > MAX_CHAIN:
            j += 1
            continue
        nxt = j + 1
        for i in occ:
            sa, sb = i, j
            while sa > alo and sb > blo and a[sa - 1] == b[sb - 1]:
                sa, sb = sa - 1, sb - 1
            ea, eb = i + 1, j + 1
            while ea < ahi and eb < bhi and a[ea] == b[eb]:
                ea, eb = ea + 1, eb + 1
            score = (min(len(where[a[k]]) for k in range(sa, ea)), sa - ea)
            if best is None or score < best:
                best, found = score, (sa, ea, sb, eb)
            nxt = max(nxt, eb)
        j = nxt
    return found


def hunks(a: Sequence[str], b: Sequence[str]) -> list[tuple[int, int, int, int]]:
    """The changes from a to b, in order: a[a0:a1] became b[b0:b1] (0-based, end exclusive)."""
    out = []
    todo = [(0, len(a), 0, len(b))]
    while todo:
        alo, ahi, blo, bhi = todo.pop()
        if alo == ahi or blo == bhi:
            if alo < ahi or blo < bhi:
                out.append((alo, ahi, blo, bhi))
            continue
        found = _anchor(a, alo, ahi, b, blo, bhi)
        if found is None:
            out.append((alo, ahi, blo, bhi))
            continue
        sa, ea, sb, eb = found
        todo += [(ea, ahi, eb, bhi), (alo, sa, blo, sb)]
    return sorted(out)


def touches(a: Sequence[str], b: Sequence[str], start: int, end: int) -> bool:
    """Whether changing a into b changes lines start..end of a (1-based, inclusive). Lines inserted right before
    or after the range leave it as it was; lines inserted between two of its lines change it."""
    lo, hi = start - 1, end
    return any((a0 < hi and lo < a1) if a0 < a1 else lo < a0 < hi for a0, a1, _, _ in hunks(a, b))
