"""Line diff for text sources: hunks anchored on rare lines, and whether a change touches a line range."""
import random

from peekit_checkit.core.linediff import hunks, touches


def apply(old, new, found):
    out, at = [], 0
    for a0, a1, b0, b1 in found:
        out += old[at:a0] + new[b0:b1]
        at = a1
    return out + old[at:]


def test_identical_text_has_no_hunks():
    assert hunks(["a", "b", "c"], ["a", "b", "c"]) == []
    assert hunks([], []) == []


def test_hunks_rebuild_the_new_text():
    rng = random.Random(6)
    for _ in range(300):
        old = [rng.choice("ab{}x ") for _ in range(rng.randrange(12))]
        new = [rng.choice("ab{}x ") for _ in range(rng.randrange(12))]
        found = hunks(old, new)
        assert apply(old, new, found) == new
        assert all(a0 < a1 or b0 < b1 for a0, a1, b0, b1 in found)
        assert all(x[1] <= y[0] for x, y in zip(found, found[1:]))


def test_hunks_anchor_on_rare_lines_not_on_braces():
    # Deleting the first block must not take the second block's opening brace with it.
    old = ["{", "a", "}", "{", "b", "}"]
    assert hunks(old, ["{", "b", "}"]) == [(0, 3, 0, 0)]


def test_unique_lines_keep_a_moved_section_apart():
    old = ["# 설치", "uv sync", "", "# 사용", "uv run app", ""]
    new = ["# 설치", "uv sync --frozen", "", "# 사용", "uv run app", ""]
    assert hunks(old, new) == [(1, 2, 1, 2)]


def test_touches_only_changes_inside_the_range():
    old = ["l1", "l2", "l3", "l4", "l5"]
    assert touches(old, ["l1", "l2", "L3", "l4", "l5"], 3, 4)
    assert touches(old, ["l1", "l2", "l4", "l5"], 3, 4)              # a range line deleted
    assert touches(old, ["l1", "l2", "l3", "new", "l4", "l5"], 3, 4)  # inserted between range lines
    assert not touches(old, ["L1", "l2", "l3", "l4", "l5"], 3, 4)
    assert not touches(old, ["l1", "l2", "l3", "l4", "L5"], 3, 4)
    assert not touches(old, ["l1", "l2", "new", "l3", "l4", "l5"], 3, 4)  # right before the range
    assert not touches(old, ["l1", "l2", "l3", "l4", "new", "l5"], 3, 4)  # right after the range
    assert not touches(old, old, 1, 5)
