"""Property-based tests (Hypothesis) for configmd executable utility scripts.

Note: `git log` for this repository has 0 bug-fix commits (only initial import
and README documentation commits), so these tests target the core algebraic,
geometric, XML-rewriting, and validation invariants of the utility scripts.
"""

from __future__ import annotations

import importlib.util
import io
import json
import math
import re
import sys
import tempfile
import types
import zipfile
from pathlib import Path

import pytest
from hypothesis import given, settings, strategies as st

REPO_ROOT = Path(__file__).resolve().parent.parent

# ---------------------------------------------------------------------------
# Module loaders (scripts live in hyphenated skill directories)
# ---------------------------------------------------------------------------


def _load_module(name: str, rel_path: str):
    path = REPO_ROOT / rel_path
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


cbb = _load_module("check_bounding_boxes", "pdf/scripts/check_bounding_boxes.py")
easing = _load_module("slack_gif_easing", "slack-gif-creator/core/easing.py")
docx_redlining = _load_module(
    "docx_redlining", "docx/ooxml/scripts/validation/redlining.py"
)
pptx_redlining = _load_module(
    "pptx_redlining", "pptx/ooxml/scripts/validation/redlining.py"
)


def _install_minimal_yaml_stub_if_missing():
    """Provide a minimal flat-mapping YAML stub only when PyYAML is absent."""
    if "yaml" in sys.modules:
        return
    try:
        import yaml  # noqa: F401
        return
    except ImportError:
        pass

    stub = types.ModuleType("yaml")

    class YAMLError(Exception):
        pass

    def safe_load(text: str):
        result = {}
        for raw_line in text.splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#"):
                continue
            if ":" not in line:
                raise YAMLError(f"Invalid line: {line}")
            k, v = line.split(":", 1)
            k = k.strip()
            v = v.strip()
            if (v.startswith('"') and v.endswith('"')) or (
                v.startswith("'") and v.endswith("'")
            ):
                v = v[1:-1]
            result[k] = v
        return result

    stub.YAMLError = YAMLError
    stub.safe_load = safe_load
    sys.modules["yaml"] = stub


_install_minimal_yaml_stub_if_missing()
sys.path.insert(0, str(REPO_ROOT / "skill-creator" / "scripts"))
quick_validate = _load_module(
    "quick_validate", "skill-creator/scripts/quick_validate.py"
)
package_skill_mod = _load_module(
    "package_skill", "skill-creator/scripts/package_skill.py"
)


# ---------------------------------------------------------------------------
# 1. pdf/scripts/check_bounding_boxes.py
# ---------------------------------------------------------------------------

coord = st.integers(min_value=-200, max_value=200)


@st.composite
def rect_strategy(draw, allow_degenerate: bool = True):
    x0 = draw(coord)
    y0 = draw(coord)
    if allow_degenerate:
        x1 = draw(coord)
        y1 = draw(coord)
    else:
        x1 = x0 + draw(st.integers(min_value=1, max_value=100))
        y1 = y0 + draw(st.integers(min_value=1, max_value=100))
    return [x0, y0, x1, y1]


@st.composite
def form_fields_strategy(draw, max_fields: int = 12):
    n = draw(st.integers(min_value=0, max_value=max_fields))
    fields = []
    for i in range(n):
        f = {
            "description": f"Field_{i}",
            "page_number": draw(st.integers(min_value=1, max_value=3)),
            "label_bounding_box": draw(rect_strategy(allow_degenerate=True)),
            "entry_bounding_box": draw(rect_strategy(allow_degenerate=True)),
        }
        if draw(st.booleans()):
            f["entry_text"] = {"font_size": draw(st.integers(min_value=6, max_value=30))}
        fields.append(f)
    return {"form_fields": fields}


def _oracle_failures(data: dict) -> tuple[set[tuple], set[str]]:
    """Reference O(N^2) oracle returning (unordered_intersections, height_errors)."""
    boxes = []
    height_errors = set()
    for idx, f in enumerate(data["form_fields"]):
        boxes.append((idx, "label", f["page_number"], f["label_bounding_box"]))
        boxes.append((idx, "entry", f["page_number"], f["entry_bounding_box"]))
        if "entry_text" in f:
            fs = f["entry_text"].get("font_size", 14)
            eh = f["entry_bounding_box"][3] - f["entry_bounding_box"][1]
            if eh < fs:
                height_errors.add(f["description"])

    intersections = set()
    for i in range(len(boxes)):
        idx_i, t_i, p_i, r_i = boxes[i]
        for j in range(i + 1, len(boxes)):
            idx_j, t_j, p_j, r_j = boxes[j]
            if p_i == p_j and cbb.rects_intersect(r_i, r_j):
                pair = tuple(sorted([(idx_i, t_i), (idx_j, t_j)]))
                intersections.add(pair)
    return intersections, height_errors


@settings(max_examples=200)
@given(data=form_fields_strategy(max_fields=10))
def test_sweep_line_matches_quadratic_oracle(data):
    """Optimized sweep-line detector must match O(N^2) oracle on validity & counts."""
    msgs = cbb.get_bounding_box_messages(io.StringIO(json.dumps(data)))
    intersections, height_errors = _oracle_failures(data)
    total_expected_errors = len(intersections) + len(height_errors)

    aborted = any("Aborting" in m for m in msgs)
    failure_msgs = [m for m in msgs if m.startswith("FAILURE:")]
    success_msgs = [m for m in msgs if m.startswith("SUCCESS:")]

    assert msgs[0] == f"Read {len(data['form_fields'])} fields"
    assert len(msgs) <= 21

    if total_expected_errors == 0:
        assert len(success_msgs) == 1
        assert len(failure_msgs) == 0
        assert not aborted
    else:
        assert len(success_msgs) == 0
        if total_expected_errors < 19:
            assert not aborted
            assert len(failure_msgs) == total_expected_errors
        else:
            assert aborted
            assert len(failure_msgs) == 19


@settings(max_examples=150)
@given(r1=rect_strategy(), r2=rect_strategy())
def test_rects_intersect_symmetric(r1, r2):
    assert cbb.rects_intersect(r1, r2) == cbb.rects_intersect(r2, r1)


@settings(max_examples=100)
@given(r1=rect_strategy(allow_degenerate=False), r2=rect_strategy(allow_degenerate=False))
def test_different_pages_never_collide(r1, r2):
    data = {
        "form_fields": [
            {
                "description": "A",
                "page_number": 1,
                "label_bounding_box": r1,
                "entry_bounding_box": [r1[2] + 10, r1[1], r1[2] + 60, r1[3]],
            },
            {
                "description": "B",
                "page_number": 2,
                "label_bounding_box": r1,
                "entry_bounding_box": [r1[2] + 10, r1[1], r1[2] + 60, r1[3]],
            },
        ]
    }
    msgs = cbb.get_bounding_box_messages(io.StringIO(json.dumps(data)))
    assert any("SUCCESS" in m for m in msgs)


# ---------------------------------------------------------------------------
# 2. docx/ooxml/scripts/validation/redlining.py (and pptx sync)
# ---------------------------------------------------------------------------

W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
safe_xml_text = st.text(
    alphabet=st.characters(
        whitelist_categories=("Lu", "Ll", "Nd"), whitelist_characters=" .,-_"
    ),
    min_size=1,
    max_size=24,
)


def _make_docx_and_unpacked(td: Path, orig_body: str, mod_body: str) -> tuple[Path, Path]:
    unpacked = td / "unpacked"
    (unpacked / "word").mkdir(parents=True, exist_ok=True)
    orig_xml = (
        f'<?xml version="1.0" encoding="UTF-8"?>'
        f'<w:document xmlns:w="{W_NS}"><w:body>{orig_body}</w:body></w:document>'
    )
    mod_xml = (
        f'<?xml version="1.0" encoding="UTF-8"?>'
        f'<w:document xmlns:w="{W_NS}"><w:body>{mod_body}</w:body></w:document>'
    )
    (unpacked / "word" / "document.xml").write_text(mod_xml, encoding="utf-8")
    docx_path = td / "orig.docx"
    with zipfile.ZipFile(docx_path, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("word/document.xml", orig_xml)
    return unpacked, docx_path


@settings(max_examples=60)
@given(
    paras=st.lists(
        st.tuples(safe_xml_text, safe_xml_text, st.booleans()),
        min_size=1,
        max_size=8,
    )
)
def test_redlining_roundtrip_tracked_changes_valid(paras):
    """Any combination of Claude w:del + w:ins wrapping original text passes validation."""
    orig_parts = []
    mod_parts = []
    for idx, (orig_t, new_t, edit) in enumerate(paras):
        orig_parts.append(f"<w:p><w:r><w:t>{orig_t}</w:t></w:r></w:p>")
        if edit:
            mod_parts.append(
                f'<w:p>'
                f'<w:del w:id="{idx}" w:author="Claude"><w:r><w:delText>{orig_t}</w:delText></w:r></w:del>'
                f'<w:ins w:id="{idx + 100}" w:author="Claude"><w:r><w:t>{new_t}</w:t></w:r></w:ins>'
                f'</w:p>'
            )
        else:
            mod_parts.append(f"<w:p><w:r><w:t>{orig_t}</w:t></w:r></w:p>")

    with tempfile.TemporaryDirectory() as td:
        unpacked, docx_path = _make_docx_and_unpacked(
            Path(td), "".join(orig_parts), "".join(mod_parts)
        )
        v = docx_redlining.RedliningValidator(unpacked, docx_path, verbose=False)
        assert v.validate() is True


@settings(max_examples=40)
@given(orig_t=safe_xml_text, extra_t=safe_xml_text, claude_ins=safe_xml_text)
def test_redlining_detects_untracked_tampering(orig_t, extra_t, claude_ins):
    """Untracked modification alongside a Claude tracked change must fail validation."""
    orig_body = f"<w:p><w:r><w:t>{orig_t}</w:t></w:r></w:p>"
    mod_body = (
        f"<w:p><w:r><w:t>{orig_t}{extra_t}</w:t></w:r>"
        f'<w:ins w:id="1" w:author="Claude"><w:r><w:t>{claude_ins}</w:t></w:r></w:ins>'
        f"</w:p>"
    )
    with tempfile.TemporaryDirectory() as td:
        unpacked, docx_path = _make_docx_and_unpacked(Path(td), orig_body, mod_body)
        v = docx_redlining.RedliningValidator(unpacked, docx_path, verbose=False)
        assert v.validate() is False


def test_docx_and_pptx_redlining_stay_in_sync():
    docx_src = (REPO_ROOT / "docx/ooxml/scripts/validation/redlining.py").read_text()
    pptx_src = (REPO_ROOT / "pptx/ooxml/scripts/validation/redlining.py").read_text()
    assert docx_src == pptx_src


# ---------------------------------------------------------------------------
# 3. slack-gif-creator/core/easing.py
# ---------------------------------------------------------------------------

NON_OVERSHOOT_EASINGS = [
    "linear",
    "ease_in",
    "ease_out",
    "ease_in_out",
    "bounce_in",
    "bounce_out",
    "bounce",
]


@pytest.mark.parametrize("name", list(easing.EASING_FUNCTIONS.keys()))
def test_all_easings_hit_endpoints(name):
    fn = easing.get_easing(name)
    assert math.isclose(fn(0.0), 0.0, abs_tol=1e-9)
    assert math.isclose(fn(1.0), 1.0, abs_tol=1e-9)


@settings(max_examples=150)
@given(
    name=st.sampled_from(NON_OVERSHOOT_EASINGS),
    t=st.floats(min_value=0.0, max_value=1.0, allow_nan=False, allow_infinity=False),
)
def test_non_overshoot_easings_bounded_in_unit_interval(name, t):
    val = easing.get_easing(name)(t)
    assert -1e-9 <= val <= 1.0 + 1e-9


@settings(max_examples=100)
@given(
    x1=st.floats(min_value=-1e4, max_value=1e4, allow_nan=False, allow_infinity=False),
    y1=st.floats(min_value=-1e4, max_value=1e4, allow_nan=False, allow_infinity=False),
    x2=st.floats(min_value=-1e4, max_value=1e4, allow_nan=False, allow_infinity=False),
    y2=st.floats(min_value=-1e4, max_value=1e4, allow_nan=False, allow_infinity=False),
    height=st.floats(min_value=0.0, max_value=1e3, allow_nan=False, allow_infinity=False),
    t=st.floats(min_value=0.0, max_value=1.0, allow_nan=False, allow_infinity=False),
)
def test_calculate_arc_motion_invariants(x1, y1, x2, y2, height, t):
    sx, sy = easing.calculate_arc_motion((x1, y1), (x2, y2), height, 0.0)
    ex, ey = easing.calculate_arc_motion((x1, y1), (x2, y2), height, 1.0)
    mx, my = easing.calculate_arc_motion((x1, y1), (x2, y2), height, 0.5)
    _, ty = easing.calculate_arc_motion((x1, y1), (x2, y2), height, t)

    assert math.isclose(sx, x1, abs_tol=1e-6)
    assert math.isclose(sy, y1, abs_tol=1e-6)
    assert math.isclose(ex, x2, abs_tol=1e-6)
    assert math.isclose(ey, y2, abs_tol=1e-6)
    assert math.isclose(mx, (x1 + x2) / 2, abs_tol=1e-6)
    assert math.isclose(my, (y1 + y2) / 2 - height, abs_tol=1e-6)

    linear_y = y1 + (y2 - y1) * t
    assert ty <= linear_y + 1e-6


# ---------------------------------------------------------------------------
# 4. skill-creator/scripts/quick_validate.py & package_skill.py
# ---------------------------------------------------------------------------

CANONICAL_NAME_RE = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")


@settings(max_examples=120)
@given(
    name=st.text(
        alphabet=st.characters(
            whitelist_categories=("Lu", "Ll", "Nd"), whitelist_characters="-_ /."
        ),
        min_size=0,
        max_size=75,
    )
)
def test_quick_validate_name_matches_canonical_spec(name):
    """validate_skill accepts a name iff stripped name is canonical hyphen-case, 1..64 chars."""
    with tempfile.TemporaryDirectory() as td:
        skill_dir = Path(td) / "demo-skill"
        skill_dir.mkdir()
        (skill_dir / "SKILL.md").write_text(
            f'---\nname: "{name}"\ndescription: "Valid description"\n---\n# Body\n',
            encoding="utf-8",
        )
        valid, _ = quick_validate.validate_skill(skill_dir)
        stripped = name.strip()
        expected = (
            1 <= len(stripped) <= 64 and CANONICAL_NAME_RE.match(stripped) is not None
        )
        assert valid is expected


@settings(max_examples=80)
@given(
    desc=st.text(
        alphabet=st.characters(
            whitelist_categories=("Lu", "Ll", "Nd"), whitelist_characters=" <>.,!?"
        ),
        min_size=0,
        max_size=40,
    )
)
def test_quick_validate_description_rejects_empty_and_angle_brackets(desc):
    with tempfile.TemporaryDirectory() as td:
        skill_dir = Path(td) / "demo-skill"
        skill_dir.mkdir()
        (skill_dir / "SKILL.md").write_text(
            f'---\nname: "demo-skill"\ndescription: "{desc}"\n---\n# Body\n',
            encoding="utf-8",
        )
        valid, _ = quick_validate.validate_skill(skill_dir)
        stripped = desc.strip()
        expected = bool(stripped) and ("<" not in stripped) and (">" not in stripped)
        assert valid is expected


def test_package_skill_no_self_inclusion_and_blocks_symlink_escape():
    with tempfile.TemporaryDirectory() as td:
        td_path = Path(td)
        skill_dir = td_path / "my-skill"
        skill_dir.mkdir()
        (skill_dir / "SKILL.md").write_text(
            '---\nname: "my-skill"\ndescription: "A test skill"\n---\n# Body\n',
            encoding="utf-8",
        )
        # Packaging into skill_dir itself must not include my-skill.skill inside itself
        archive = package_skill_mod.package_skill(skill_dir, output_dir=skill_dir)
        assert archive is not None and archive.exists()
        with zipfile.ZipFile(archive, "r") as zf:
            names = zf.namelist()
            assert "my-skill/SKILL.md" in names
            assert all(not n.endswith(".skill") for n in names)

        # Symlink escaping skill_dir must be rejected
        outside = td_path / "secret.txt"
        outside.write_text("top-secret", encoding="utf-8")
        (skill_dir / "escape.txt").symlink_to(outside)
        archive2 = package_skill_mod.package_skill(skill_dir, output_dir=td_path / "out")
        assert archive2 is None
