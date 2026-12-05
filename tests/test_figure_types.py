"""#391: one set of figure_type definitions, the same in both Picture Interpretation packages and
in the content specification §3.3, added to prompts that otherwise stay as validated."""

import hashlib
import json
import re
from pathlib import Path

import pytest

from kp_canonicalization.methods import InvalidOutput
from kp_canonicalization.methods import picture_interpretation as pdf
from kp_canonicalization.methods import standalone_picture_interpretation as standalone

SPEC = Path(__file__).parents[1] / "docs/design/knowledge-platform-canonical-content-spec.md"
PACKAGES = [pdf, standalone]
# sha256 of each PROMPT and of the schema at b4f49c16, before #391 added the definitions and map
PROMPT_BEFORE = {
    "picture-interpretation": "a737c86967abfd5156a3cfeac8ed3f61b7684ca7a93896d9c6baba70c0319fdc",
    "standalone-picture-interpretation": (
        "29b1b868a3407428ccdfb4dc9ad9234a38d00ce8bd1b8349737d649eff3a5807"
    ),
}
SCHEMA_BEFORE = "6fa1d77528105aeeee2dd7f4403156770c42ff4323b42d50864ca40f546e2819"
SIX = ["chart", "diagram", "photo", "screenshot", "table", "other"]


def sha256(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def picture_interpretation_section() -> str:
    text = SPEC.read_text()
    return text[text.index("**Picture Interpretation.**") : text.index("**Tables.**")]


def test_both_packages_carry_the_same_definitions_and_types():
    assert pdf.FIGURE_TYPES == standalone.FIGURE_TYPES
    assert pdf.DEFINITIONS == standalone.DEFINITIONS
    assert pdf.RULES == standalone.RULES
    assert pdf.FIGURE_TYPE_TEXT == standalone.FIGURE_TYPE_TEXT
    assert list(pdf.DEFINITIONS) == list(pdf.FIGURE_TYPES)
    assert "map" in pdf.FIGURE_TYPES


def test_the_specification_lists_the_same_types_with_the_same_words():
    section = picture_interpretation_section()
    listed = re.findall(r"^\| `(\w+)` \| ", section, flags=re.MULTILINE)
    assert listed == list(pdf.FIGURE_TYPES)
    for name, definition in pdf.DEFINITIONS.items():
        assert f"| `{name}` | {definition} |" in section
    flat = " ".join(section.split())
    for rule in pdf.RULES:
        assert " ".join(rule.split()) in flat


@pytest.mark.parametrize("method", PACKAGES, ids=lambda m: m.ID)
def test_the_prompt_is_the_validated_one_plus_the_definitions_only(method):
    assert method.PROMPT.count(method.FIGURE_TYPE_TEXT) == 1
    assert sha256(method.PROMPT.replace(method.FIGURE_TYPE_TEXT, "")) == PROMPT_BEFORE[method.ID]


@pytest.mark.parametrize("method", PACKAGES, ids=lambda m: m.ID)
def test_the_schema_differs_only_by_map(method):
    schema = method.Interpretation.model_json_schema(union_format="primitive_type_array")
    assert schema["properties"]["figure_type"]["enum"] == list(method.FIGURE_TYPES)
    schema["properties"]["figure_type"]["enum"] = SIX
    assert sha256(json.dumps(schema, sort_keys=True)) == SCHEMA_BEFORE


MAP = {"caption": "c", "description": "d", "figure_type": "map", "chart_values": []}
VALUE = {"series": None, "category": "A", "x": None, "value": 1.0, "value_status": "printed"}


@pytest.mark.parametrize("method", PACKAGES, ids=lambda m: m.ID)
def test_a_map_has_no_chart_values(method):
    output = method.parse({}, [], json.dumps(MAP))
    assert output.outcome == "success" and output.content["figure_type"] == "map"
    with pytest.raises(InvalidOutput) as raised:
        method.parse({}, [], json.dumps({**MAP, "chart_values": [VALUE]}))
    assert raised.value.reason == "SCHEMA_INVALID"


@pytest.mark.parametrize("method", PACKAGES, ids=lambda m: m.ID)
def test_control_another_type_with_chart_values_still_parses(method):
    output = method.parse(
        {}, [], json.dumps({**MAP, "figure_type": "diagram", "chart_values": [VALUE]})
    )
    assert output.outcome == "success"
