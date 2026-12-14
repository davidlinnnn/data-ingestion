"""The OpenAPI document reads on its own for a Source (#597): /docs groups the /v1/ operations by
the Source API document's sections and marks every other operation as the platform's own."""

import re
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from psycopg_pool import AsyncConnectionPool

from kp_admission.api import app, source_openapi
from kp_admission.authz import AllowAll
from tests.admission.support import INTAKE

ROOT = Path(__file__).parents[2]
SOURCE_API = ROOT / "docs/api/source-api.md"
OWNER_GUIDE = "docs/design/knowledge-platform-projection-owner-guide.md"
# The Source's groups: docs/api/source-api.md §5.1, §5.2–§5.4, §6, §7–§8 and §9.
SOURCE_TAGS = ["Resources", "Submitting", "Requests", "Documents", "Canonical content"]


def operations(document: dict) -> dict[str, dict]:
    return {f"{method.upper()} {path}": operation for path, item in document["paths"].items()
            for method, operation in item.items()}  # fmt: skip


def served() -> dict:
    """The whole OpenAPI document /openapi.json serves, the internal routes included."""
    unopened = AsyncConnectionPool("host=127.0.0.1 port=9", open=False)
    return app(AllowAll(unopened), {}, {}, unopened, INTAKE).openapi()


def test_each_operation_has_a_tag_of_its_audience():
    whole = served()
    shipped = source_openapi()
    declared = {tag["name"] for tag in whole["tags"]}

    for name, operation in operations(whole).items():
        tags = operation.get("tags", [])
        assert set(tags) <= declared, f"{name}: {tags} has no description in /docs"
        if " /v1/" in name:
            assert len(tags) == 1 and tags[0] in SOURCE_TAGS, f"{name}: {tags}"
        else:
            assert tags and all(t.startswith("Internal: ") for t in tags), f"{name}: {tags}"
    assert [t["name"] for t in shipped["tags"]] == SOURCE_TAGS
    assert all(t.get("description") for t in shipped["tags"])
    assert {t for op in operations(shipped).values() for t in op["tags"]} == set(SOURCE_TAGS)


def strings(value: Any, at: str = "") -> Iterator[tuple[str, str]]:
    """Every string in `value` with its path, decoded (json.dumps would write § as \\u00a7) and
    its whitespace as single spaces, as Markdown reads a docstring's line breaks."""
    if isinstance(value, str):
        yield at, " ".join(value.split())
    elif isinstance(value, dict):
        for key, member in value.items():
            yield from strings(member, f"{at}/{key}")
    elif isinstance(value, list):
        for n, member in enumerate(value):
            yield from strings(member, f"{at}/{n}")


def prose(document: dict) -> list[tuple[str, str]]:
    return [(at, text) for at, text in strings(document)
            if at.rsplit("/", 1)[1] in ("description", "summary")]  # fmt: skip


def described(held: dict) -> bool:
    return bool(held.get("description", "").strip())


def test_every_operation_schema_property_and_parameter_is_described():
    document = source_openapi()
    missing = []
    for name, operation in operations(document).items():
        # FastAPI makes a summary up when a route has none, so only the description can be missing.
        missing += [] if described(operation) else [f"{name} description"]
        parameters = operation.get("parameters", [])
        missing += [f"{name} parameter {p['in']}.{p['name']}"
                    for p in parameters if not described(p)]  # fmt: skip
    for name, schema in document["components"]["schemas"].items():
        missing += [] if described(schema) else [f"schema {name}"]
        missing += [f"{name}.{field}" for field, held in schema.get("properties", {}).items()
                    if not described(held)]  # fmt: skip

    assert not missing, f"{len(missing)} without a description: {', '.join(missing)}"


def test_no_description_cites_an_internal_document():
    """/docs shows every route, so the internal ones too cite only what their readers have:
    no design document, its sections, an ADR or a ticket (#613)."""
    internal = re.compile(
        r"admission spec|specification §|design record|\bADR\b|#\d|(?<!Source API document )§",
        re.I,
    )
    found = [f"{at}: {text}" for at, text in strings(served()) if internal.search(text)]
    # A cited file is the projection owner guide or a Source's document, and it exists.
    paths = {p for _, text in strings(served()) for p in re.findall(r"docs/[\w./-]+?\.md", text)}
    readable = {p for p in paths if p == OWNER_GUIDE or p.startswith("docs/api/")}
    found += [f"cited: {p}" for p in sorted(paths) if p not in readable or not (ROOT / p).is_file()]

    assert not found, "\n".join(found)


def test_descriptions_use_the_source_vocabulary():
    """Only the terms of the Source API document's §1 and plain English: a field name such as
    source_revision_id is not prose, so it never matches."""
    platform = re.compile(
        r"\b(Source Revision|Canonical Revision|Source Deletion|generation|workflow)s?\b", re.I
    )
    found = [f"{at}: {text}" for at, text in prose(source_openapi()) if platform.search(text)]

    assert not found, "\n".join(found)


def test_the_idempotency_key_says_what_a_repeat_answers():
    """As the Source API document's §5.2 says: a repeat answers the first call's status code and
    body, with its own trace id unless both calls send the same trace id in `traceparent`."""
    parameters = operations(source_openapi())["POST /v1/batches"]["parameters"]
    [key] = [" ".join(p["description"].split()) for p in parameters
             if p["name"] == "idempotency-key"]  # fmt: skip

    assert "the first call's status code and body" in key, key
    assert "`429` or `503`" in key, key  # not kept under the key
    assert "its trace id is this call's own" in key, key
    assert "`traceparent`" in key, key


def test_each_cited_section_exists_in_the_source_api_document():
    headings = set(re.findall(r"^#{2,3} (\d+(?:\.\d+)?)\.? ", SOURCE_API.read_text(), re.M))
    cited = {section for _, text in strings(served())
             for section in re.findall(r"Source API document §(\d+(?:\.\d+)?)", text)}  # fmt: skip

    assert cited, "no description points to the Source API document"
    assert cited <= headings, f"no such section: {sorted(cited - headings)}"
