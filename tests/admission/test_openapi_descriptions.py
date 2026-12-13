"""The OpenAPI document reads on its own for a Source (#597): /docs groups the /v1/ operations by
the Source API document's sections and marks every other operation as the platform's own."""

from psycopg_pool import AsyncConnectionPool

from kp_admission.api import app, source_openapi
from kp_admission.authz import AllowAll
from tests.admission.support import INTAKE

# The Source's groups: docs/api/source-api.md §5.1, §5.2–§5.4, §6, §7–§8 and §9.
SOURCE_TAGS = ["Resources", "Submitting", "Requests", "Documents", "Canonical content"]


def operations(document: dict) -> dict[str, dict]:
    return {f"{method.upper()} {path}": operation for path, item in document["paths"].items()
            for method, operation in item.items()}  # fmt: skip


def test_each_operation_has_a_tag_of_its_audience():
    unopened = AsyncConnectionPool("host=127.0.0.1 port=9", open=False)
    whole = app(AllowAll(unopened), {}, {}, unopened, INTAKE).openapi()
    shipped = source_openapi()

    for name, operation in operations(whole).items():
        tags = operation.get("tags", [])
        if " /v1/" in name:
            assert len(tags) == 1 and tags[0] in SOURCE_TAGS, f"{name}: {tags}"
        else:
            assert tags and all(t.startswith("Internal: ") for t in tags), f"{name}: {tags}"
    assert [t["name"] for t in shipped["tags"]] == SOURCE_TAGS
    assert all(t.get("description") for t in shipped["tags"])
    assert {t for op in operations(shipped).values() for t in op["tags"]} == set(SOURCE_TAGS)
