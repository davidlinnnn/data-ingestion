"""The request schemas show the format rules the platform checks (#597), and showing them changed
no answer: a value that breaks a rule gets the status code, reason and rule it got before (these
answers were recorded on dev before the schema said anything), and a value just within it is
accepted. The schema is only a picture of the item rules: an item-level rule still rejects its
item alone (admission spec §6.1 rule 1), never the whole call."""

# ruff: noqa: F811 (the fixtures of test_batches, imported, are test parameters)

import re
from dataclasses import dataclass
from typing import Any

import httpx
import pytest

from kp_admission.api import source_openapi
from tests.admission.test_batches import (  # noqa: F401 (fixtures)
    PDF,
    PNG,
    api,
    file,
    fresh,
    item_of,
    platform,
    pool,
    store,
)

REJECTED = (422, "ALL_ITEMS_REJECTED")
MALFORMED = (400, "INVALID_ARGUMENT", None, None)
HEX = "0123456789abcdef" * 4
KEY = ("Az09_.-" * 10)[:64]  # a top-level metadata key of every kind of character it may hold


@dataclass(frozen=True)
class Case:
    """`where` names a request schema's property, `keyword` the schema keyword (with the path to
    it inside the property); `bad` breaks it and gets `answer` (status code, the call's reason,
    the item's reason, the item's rule), and `good` is just within it."""

    where: str
    keyword: str
    bad: Any
    good: Any
    answer: tuple[int, str, str | None, str | None]


def item_rule(
    rule: str | None, reason: str = "INVALID_ARGUMENT"
) -> tuple[int, str, str, str | None]:
    return (*REJECTED, reason, rule)


CASES = [
    Case("Declaration.items", "minItems", [], [fresh("one")], MALFORMED),
    Case("Declaration.items", "maxItems", [fresh(f"d{k}") for k in range(51)],
         [fresh(f"d{k}") for k in range(50)], (400, "TOO_MANY_ITEMS", None, None)),
    Case("DeclaredItem.document_id", "pattern", "hr/leave", ("Az09-_.~:" * 29)[:256],
         item_rule("DOCUMENT_ID_FORMAT")),
    Case("DeclaredItem.document_id", "pattern", "d" * 257, "d" * 256,
         item_rule("DOCUMENT_ID_FORMAT")),
    Case("DeclaredItem.source_version", "pattern", "1" * 19, "9" * 18,
         item_rule("SOURCE_VERSION_FORMAT")),
    Case("DeclaredItem.source_version", "pattern", "2026-12-13T08:00:00z",
         "2026-12-13t08:00:00Z", item_rule("SOURCE_VERSION_FORMAT")),
    Case("DeclaredItem.source_version", "pattern", "2026-12-13T08:00:00",
         "2026-12-13T08:00:00.5+08:00", item_rule("SOURCE_VERSION_FORMAT")),
    Case("DeclaredItem.title", "maxLength", "t" * 1025, "t" * 1024, item_rule("TITLE_LENGTH")),
    Case("DeclaredItem.source_url", "maxLength", "u" * 2049, "u" * 2048,
         item_rule("SOURCE_URL_LENGTH")),
    Case("DeclaredItem.resources", "minItems", [], ["hr-all"], item_rule("RESOURCES_COUNT")),
    Case("DeclaredItem.resources", "maxItems", ["hr-all", "hr-all"], ["hr-all"],
         item_rule("RESOURCES_COUNT")),
    Case("DeclaredItem.resources", "items.minLength", [""], ["hr-all"],
         item_rule("RESOURCES_COUNT")),
    Case("DeclaredItem.metadata", "maxProperties", {f"k{n}": n for n in range(51)},
         {f"k{n}": n for n in range(50)}, item_rule("METADATA_KEY_COUNT")),
    Case("DeclaredItem.metadata", "propertyNames.pattern", {"bad key": 1}, {KEY: 1},
         item_rule("METADATA_KEY_FORMAT")),
    Case("DeclaredItem.metadata", "propertyNames.pattern", {"k" * 65: 1}, {"k" * 64: 1},
         item_rule("METADATA_KEY_FORMAT")),
    Case("DeclaredItem.files", "maxItems", item_of("x", 1001)["files"],
         item_of("x", 1000)["files"], item_rule(None, "TOO_MANY_FILES")),
    Case("DeclaredFile.role", "enum", "Attachment", "attachment", item_rule("FILE_ROLE")),
    Case("DeclaredFile.sha256", "pattern", HEX[:-1] + "g", HEX.upper(),
         item_rule("FILE_SHA256_FORMAT")),
    Case("DeclaredFile.sha256", "pattern", HEX[:-1], HEX, item_rule("FILE_SHA256_FORMAT")),
    Case("DeclaredFile.sha256", "pattern", HEX + "0", HEX, item_rule("FILE_SHA256_FORMAT")),
    Case("DeclaredFile.path", "minLength", "", "a", MALFORMED),
    Case("DeclaredFile.path", "maxLength", "a" * 1025, "a" * 1024, MALFORMED),
    Case("DeclaredFile.size", "minimum", -1, 0, MALFORMED),
    Case("DeclaredFile.media_type", "minLength", "", "a", MALFORMED),
    Case("DeclaredFile.media_type", "maxLength", "x/" + "y" * 254, "x/" + "y" * 253, MALFORMED),
    Case("Registration-Input.name", "maxLength", "n" * 201, "n" * 200, MALFORMED),
]  # fmt: skip
IDS = [f"{c.where}.{c.keyword}:{n}" for n, c in enumerate(CASES)]
# Every other keyword constrains a value; `items` and `propertyNames` hold the constraints of an
# array's members and of an object's keys.
NOT_CONSTRAINTS = {"type", "title", "description", "default", "examples", "$ref", "anyOf", "items",
                   "additionalProperties", "propertyNames"}  # fmt: skip
# Swagger UI makes up a value from these, one the platform refuses, unless an example is shown.
MADE_UP = {"pattern", "enum", "minLength", "maxLength"}
SCHEMAS = ("Declaration", "DeclaredItem", "DeclaredFile", "Registration-Input")


def found(where: str) -> dict:
    """The property `where` names in the shipped document."""
    name, field = where.split(".")
    return source_openapi()["components"]["schemas"][name]["properties"][field]


def branch(where: str) -> dict:
    """The property `where` names, its non-null branch if nullable."""
    shapes = [s for s in found(where).get("anyOf", [found(where)]) if s.get("type") != "null"]
    assert len(shapes) == 1, where
    return shapes[0]


def keywords(schema: dict, at: str = "") -> set[str]:
    shown = {at + k for k in schema if k not in NOT_CONSTRAINTS}
    for inner in ("items", "propertyNames"):
        if isinstance(schema.get(inner), dict):
            shown |= keywords(schema[inner], f"{at}{inner}.")
    return shown


def holds(schema: dict, keyword: str, value: Any) -> bool:
    """Whether `value` meets the one `keyword` of `schema`, as JSON Schema reads it."""
    inner, _, rest = keyword.partition(".")
    if rest:
        return all(holds(schema[inner], rest, member) for member in value)
    limit = schema[keyword]
    return {
        "minLength": lambda: len(value) >= limit,
        "maxLength": lambda: len(value) <= limit,
        "minItems": lambda: len(value) >= limit,
        "maxItems": lambda: len(value) <= limit,
        "maxProperties": lambda: len(value) <= limit,
        "minimum": lambda: value >= limit,
        "pattern": lambda: re.search(limit, value) is not None,
        "enum": lambda: value in limit,
    }[keyword]()


def properties() -> set[str]:
    schemas = source_openapi()["components"]["schemas"]
    return {f"{name}.{field}" for name in SCHEMAS for field in schemas[name]["properties"]}


def test_the_request_schemas_show_exactly_the_listed_constraints():
    shown = {(where, k) for where in properties() for k in keywords(branch(where))}

    assert shown == {(c.where, c.keyword) for c in CASES}


def test_each_property_swagger_would_make_up_shows_examples_that_keep_its_rules():
    """Swagger UI's "Try it out" starts from a property's example, else from a value it makes up
    from the rules, such as a random string for a pattern, which the platform refuses."""
    unshown, broken = [], []
    for where in sorted(properties()):
        rules, examples = keywords(branch(where)), found(where).get("examples", [])
        if not examples and {rule.rsplit(".", 1)[-1] for rule in rules} & MADE_UP:
            unshown.append(where)
        broken += [f"{where} {rule}: {example!r}" for example in examples for rule in rules
                   if not holds(branch(where), rule, example)]  # fmt: skip

    assert not unshown, f"no example: {unshown}"
    assert not broken, broken


@pytest.mark.parametrize("case", CASES, ids=IDS)
def test_the_schema_refuses_each_bad_value_and_takes_each_good_one(case: Case):
    schema = branch(case.where)

    assert not holds(schema, case.keyword, case.bad)
    assert holds(schema, case.keyword, case.good)


def two_files(**attachment: Any) -> dict[str, Any]:
    """An item of a PDF main and a PNG attachment changed by `attachment`."""
    item = fresh("doc")
    return item | {"files": [*item["files"], file("b.png", "b", PNG, "attachment") | attachment]}


async def send(client: httpx.AsyncClient, where: str, value: Any) -> httpx.Response:
    name, field = where.split(".")
    if name == "Registration-Input":
        return await client.put("/v1/resources/named", json={"name": value})
    items = {
        "Declaration": lambda: value,
        "DeclaredItem": lambda: [fresh("doc") | {field: value}],
        "DeclaredFile": lambda: [two_files(**{field: value})],
    }[name]()
    return await client.post("/v1/batches", json={"items": items})


def answer(response: httpx.Response) -> tuple[int, str, str | None, str | None]:
    body = response.json()
    reason = body["error"]["details"][0]["reason"]
    if response.status_code != 422:
        return response.status_code, reason, None, None
    [rejected] = body["items"]
    return (
        422,
        reason,
        rejected["error"]["reason"],
        rejected["error"].get("metadata", {}).get("rule"),
    )


@pytest.mark.docker
@pytest.mark.parametrize("case", CASES, ids=IDS)
async def test_each_bad_value_is_answered_as_before_and_each_good_one_accepted(
    case: Case, platform, api
):
    async with api() as hr:
        bad = await send(hr, case.where, case.bad)
        good = await send(hr, case.where, case.good)

    assert answer(bad) == case.answer
    assert good.status_code in (200, 201), good.text
    assert all(i["status"] == "declared" for i in good.json().get("items", [])), good.text
