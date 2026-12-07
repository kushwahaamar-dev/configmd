"""Z3 formal invariant proofs for configmd utility scripts.

Every proof checks the negation of an invariant for satisfiability:
  UNSAT => no counterexample exists => invariant is formally PROVEN.
"""

from __future__ import annotations

import sys
from z3 import (
    And,
    Concat,
    Contains,
    InRe,
    Length,
    Not,
    Or,
    Plus,
    Range,
    Re,
    Real,
    Reals,
    Solver,
    Star,
    String,
    StringVal,
    Union,
    unsat,
)


_PROVEN_COUNT = 0


def _prove(name: str, formula) -> None:
    global _PROVEN_COUNT
    s = Solver()
    s.add(Not(formula))
    res = s.check()
    if res != unsat:
        model = s.model() if str(res) == "sat" else res
        raise AssertionError(f"Invariant FAILED [{name}]: counterexample = {model}")
    _PROVEN_COUNT += 1
    print(f"PROVEN (UNSAT): {name}")


def _rects_intersect_z3(x0_a, y0_a, x1_a, y1_a, x0_b, y0_b, x1_b, y1_b):
    disjoint_h = Or(x0_a >= x1_b, x1_a <= x0_b)
    disjoint_v = Or(y0_a >= y1_b, y1_a <= y0_b)
    return Not(Or(disjoint_h, disjoint_v))


def prove_bounding_box_invariants() -> None:
    x0_a, y0_a, x1_a, y1_a = Reals("x0_a y0_a x1_a y1_a")
    x0_b, y0_b, x1_b, y1_b = Reals("x0_b y0_b x1_b y1_b")
    x0_c, y0_c, x1_c, y1_c = Reals("x0_c y0_c x1_c y1_c")

    # 1. Symmetry of rects_intersect over arbitrary Real coordinates (incl. degenerate/inverted)
    ab = _rects_intersect_z3(x0_a, y0_a, x1_a, y1_a, x0_b, y0_b, x1_b, y1_b)
    ba = _rects_intersect_z3(x0_b, y0_b, x1_b, y1_b, x0_a, y0_a, x1_a, y1_a)
    _prove("check_bounding_boxes: rects_intersect symmetry", ab == ba)

    # 2. Sweep-line pruning soundness & completeness:
    #    When sorted by x0 (x0_a <= x0_b <= x0_c), once x0_b >= x1_a,
    #    NEITHER b NOR any subsequent box c can intersect a.
    _prove(
        "check_bounding_boxes: sweep-line break (rj.x0 >= ri.x1) never misses an intersection",
        Not(
            And(
                x0_a <= x0_b,
                x0_b <= x0_c,
                x0_b >= x1_a,
                Or(
                    _rects_intersect_z3(x0_a, y0_a, x1_a, y1_a, x0_b, y0_b, x1_b, y1_b),
                    _rects_intersect_z3(x0_a, y0_a, x1_a, y1_a, x0_c, y0_c, x1_c, y1_c),
                ),
            )
        ),
    )

    # 3. Inner loop predicate equivalence:
    #    Given x0_b < x1_a, (x0_a < x1_b and y0_a < y1_b and y1_a > y0_b) == rects_intersect(a, b)
    fast_cond = And(x0_a < x1_b, y0_a < y1_b, y1_a > y0_b)
    _prove(
        "check_bounding_boxes: inlined sweep-line predicate exact equivalence",
        Or(x0_b >= x1_a, fast_cond == ab),
    )

    # 4. Edge-touching boxes are disjoint (x1_a == x0_b or y1_a == y0_b => no intersection)
    _prove(
        "check_bounding_boxes: edge-touching boxes do not intersect",
        Not(And(Or(x1_a == x0_b, y1_a == y0_b), ab)),
    )

    # 5. Entry height check soundness: if y1 - y0 >= font_size and font_size > 0, then y1 > y0
    fs = Real("font_size")
    _prove(
        "check_bounding_boxes: valid entry height implies non-degenerate vertical span",
        Not(And(fs > 0, y1_a - y0_a >= fs, y1_a <= y0_a)),
    )


def prove_easing_invariants() -> None:
    t, t1, t2, h, half = Reals("t t1 t2 h half")

    # Quadratic & cubic strict monotonicity and unit-interval range on [0, 1]
    for label, fn in [
        ("ease_in_quad", lambda x: x * x),
        ("ease_out_quad", lambda x: x * (2 - x)),
        ("ease_in_cubic", lambda x: x * x * x),
        ("ease_out_cubic", lambda x: (x - 1) * (x - 1) * (x - 1) + 1),
    ]:
        _prove(
            f"easing: {label} maps [0,1] into [0,1]",
            Not(And(0 <= t, t <= 1, Or(fn(t) < 0, fn(t) > 1))),
        )
        _prove(
            f"easing: {label} strictly monotonic on [0,1]",
            Not(And(0 <= t1, t1 < t2, t2 <= 1, fn(t1) >= fn(t2))),
        )

    # Continuity at t = 0.5 for ease_in_out_quad and ease_in_out_cubic
    _prove(
        "easing: ease_in_out_quad continuous at t=0.5",
        Not(And(half == 0.5, 2 * half * half != -1 + (4 - 2 * half) * half)),
    )
    _prove(
        "easing: ease_in_out_cubic continuous at t=0.5",
        Not(And(half == 0.5, 4 * half * half * half != (half - 1) * (2 * half - 2) * (2 * half - 2) + 1)),
    )

    # Parabolic arc offset: 4 * h * t * (1 - t)
    # For h >= 0 and t in [0, 1]: 0 <= arc_offset(t) <= h, and arc_offset(t) == h iff t == 0.5 (for h > 0)
    arc = 4 * h * t * (1 - t)
    _prove(
        "easing: calculate_arc_motion offset bounded in [0, height]",
        Not(And(h >= 0, 0 <= t, t <= 1, Or(arc < 0, arc > h))),
    )
    _prove(
        "easing: calculate_arc_motion unique peak at t=0.5 for height > 0",
        Not(And(h > 0, 0 <= t, t <= 1, arc == h, t != 0.5)),
    )


def prove_skill_name_invariants() -> None:
    s = String("skill_name")
    alnum = Union(Range("a", "z"), Range("0", "9"))
    alnum_or_hyphen = Union(alnum, Re("-"))
    any_str = Star(alnum_or_hyphen)

    # Pure regular-language formulation of quick_validate.py's name checks:
    # non-empty, only [a-z0-9-], no leading '-', no trailing '-', no '--'
    starts_with_hyphen = Concat(Re("-"), any_str)
    ends_with_hyphen = Concat(any_str, Re("-"))
    has_double_hyphen = Concat(any_str, Re("--"), any_str)

    validator_lang = And(
        InRe(s, Plus(alnum_or_hyphen)),
        Not(InRe(s, starts_with_hyphen)),
        Not(InRe(s, ends_with_hyphen)),
        Not(InRe(s, has_double_hyphen)),
    )

    # Canonical hyphen-case grammar: [a-z0-9]+(-[a-z0-9]+)*
    canonical_re = Concat(Plus(alnum), Star(Concat(Re("-"), Plus(alnum))))
    canonical_lang = InRe(s, canonical_re)

    _prove(
        "quick_validate: validator rules <=> canonical hyphen-case regex",
        validator_lang == canonical_lang,
    )

    # Path-safety invariant: no accepted skill_name can be empty or contain '/', '\\', or '..'
    _prove(
        "package_skill: accepted skill_name is non-empty and excludes '/', '\\\\', '..'",
        Not(
            And(
                validator_lang,
                Or(
                    Length(s) == 0,
                    Contains(s, StringVal("/")),
                    Contains(s, StringVal("\\")),
                    Contains(s, StringVal("..")),
                ),
            )
        ),
    )


def main() -> int:
    prove_bounding_box_invariants()
    prove_easing_invariants()
    prove_skill_name_invariants()
    print(f"All {_PROVEN_COUNT} Z3 formal invariants PROVEN.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
