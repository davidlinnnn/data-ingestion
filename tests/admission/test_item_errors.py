"""An item refused as INVALID_ARGUMENT names its field and rule (#460, admission spec §4, §6.1
rule 1, §12), and no value the Source sent reaches the answer, the record or the log."""

# ruff: noqa: F811 (the fixtures of test_batches, imported, are test parameters)

import json
import logging
import re
from pathlib import Path
from typing import Any, get_args

import pytest

from kp_admission import cli
from kp_admission.batches import _RULES, DeclaredFile, DeclaredItem, Rule, _invalid
from tests.admission.test_batches import (  # noqa: F401 (fixtures)
    B2,
    C1,
    NUL,
    OVER_LIMIT,
    OVER_SIZE,
    PDF,
    SURROGATE,
    UNSTORABLE_METADATA,
    api,
    declare_raw,
    file,
    fresh,
    in_field,
    item_of,
    platform,
    pool,
    seeded,
    store,
    submit,
    upload,
)

pytestmark = pytest.mark.docker


def changed(item: dict, index: int, **changes: Any) -> dict:
    """`item` with its file at `index` changed by `changes`."""
    files = [dict(f) for f in item["files"]]
    files[index] |= changes
    return item | {"files": files}


def two_files(document_id: str, **second: Any) -> dict:
    """An item of a PDF main and a PNG attachment changed by `second`."""
    attachment = file("b.png", f"{document_id}-b", "image/png", "attachment") | second
    return fresh(document_id) | {"files": [fresh(document_id)["files"][0], attachment]}


def deep(levels: int) -> Any:
    value: Any = 1
    for _ in range(levels):
        value = [value]
    return value


# (items of one declaration, the JSON text written for each "@raw"). Every refused kind of the
# existing tests and the pairs of the design note; each declaration has a good item.
CORPUS: dict[str, tuple[list[dict], str]] = {
    "one-by-one": (
        [
            fresh("bad id!"),
            fresh("two-mains") | {"files": [file("a.pdf", "1", PDF), file("b.pdf", "2", PDF)]},
            changed(fresh("big"), 0, size=50 * 2**20 + 1),
            fresh("meta") | {"metadata": {"bad key": "v"}},
            fresh("no-resource") | {"resources": None},
            changed(fresh("ok"), 0, sha256=fresh("ok")["files"][0]["sha256"].upper()),
            changed(fresh("ok"), 0, size=50 * 2**20 + 1),
            fresh("week") | {"source_version": "2026-W47-3T10:00:00Z"},
        ],
        "",
    ),
    "metadata-kinds": (
        [
            fresh("size") | {"metadata": {"k": [1e308] * 1000}},
            fresh("count") | {"metadata": {f"k{n}": n for n in range(51)}},
            fresh("k50") | {"metadata": {f"k{n}": n for n in range(50)}},
            fresh("key") | {"metadata": {"bad key": 1}},
            fresh("nested") | {"metadata": {"ok": {"bad key!": 1}}},
            fresh("title") | {"title": "t" * 1025, "metadata": {"k": 1}},
            fresh("max") | {"metadata": {"k": 2**63 - 1}},
            fresh("over") | {"metadata": {"k": 2**63}},
            fresh("min") | {"metadata": {"k": [-(2**63)]}},
            fresh("under") | {"metadata": {"k": {"n": -(2**63) - 1}}},
            fresh("decimal") | {"metadata": {"k": 9223372036854775808.0, "e": 1e19}},
            fresh("eight") | {"metadata": {"k": deep(7)}},
            fresh("fine") | {"metadata": {"k": 1}},
        ],
        "",
    ),
    "limits": (
        [
            fresh("t1024") | {"title": "t" * 1024},
            fresh("t1025") | {"title": "t" * 1025},
            fresh("u2048") | {"source_url": "u" * 2048},
            fresh("u2049") | {"source_url": "u" * 2049},
        ],
        "",
    ),
    "over-1000-files": (
        [
            item_of("title", 1001) | {"title": "a\x00b"},
            changed(item_of("sha", 1001), 1000, sha256="x"),
            OVER_LIMIT,
            fresh("good"),
        ],
        "",
    ),
    "file-list-size": ([OVER_SIZE, fresh("good")], ""),
    "pairs": (
        [
            fresh("bad id!"),
            fresh("bad id!"),
            fresh("dup"),
            fresh("dup") | {"title": "a\x00b"},
            changed(fresh("d2"), 0, sha256="x") | {"title": "a\x00b"},
            fresh("nul-long") | {"title": "t" * 1025, "metadata": {"k": "a\x00b"}},
            fresh("deep-key") | {"metadata": {"bad key": deep(9)}},
            fresh("deep-count") | {"metadata": {f"k{n}": deep(9) for n in range(51)}},
            fresh("nan-range") | {"metadata": {"b": float("nan"), "a": 2**63}},
            fresh("range-nan") | {"metadata": {"a": 2**63, "b": float("nan")}},
            changed(two_files("sha-path", path="/abs.png"), 0, sha256="x"),
            fresh("good"),
        ],
        "",
    ),
    "structure": (
        [
            changed(fresh("role"), 0, role="x"),
            two_files("role2", role="x"),
            two_files("same-path", path="same-path.pdf"),
            two_files("abs", path="/a.png"),
            two_files("dots", path="a/../b.png"),
            two_files("empty", path="a//b.png"),
            two_files("trailing", path="a/"),
            fresh("two-keys") | {"resources": ["hr-all", "other"]},
            fresh("empty-key") | {"resources": [""]},
            fresh("no-keys") | {"resources": []},
            fresh("decimal-version") | {"source_version": "1.5"},
            fresh("19-digits") | {"source_version": "1" * 19},
            fresh("no-offset") | {"source_version": "2026-12-07T10:00:00"},
            fresh("offset") | {"source_version": "2026-12-07T10:00:00+08:00"},
            fresh("by") | {"uploaded_by": "a\x00b"},
            changed(fresh("media"), 0, media_type="a\x00b"),
            changed(fresh("big-sha"), 0, size=50 * 2**20 + 1, sha256="x"),
            fresh("good"),
        ],
        "",
    ),
    **{
        f"metadata-{name}": ([fresh("bad") | {"metadata": "@raw"}, fresh("good")], raw)
        for name, raw in UNSTORABLE_METADATA.items()
    },
    **{
        f"{field}-{name}": ([in_field(field), fresh("good")], raw)
        for field in (
            "document_id",
            "source_version",
            "title",
            "source_url",
            "resources",
            "uploaded_by",
            "path",
            "role",
            "sha256",
            "media_type",
        )
        for name, raw in (("NUL", NUL), ("surrogate", SURROGATE))
        if (field, name) not in (("path", "surrogate"), ("media_type", "surrogate"))
    },
}


async def decide(api, conn, corpus: dict[str, tuple[list[dict], str]]) -> dict[str, list]:
    """(status, reason) of every item of every declaration, each with a full intake quota."""
    seen = {}
    async with api() as hr:
        for name, (items, raw) in corpus.items():
            await conn.execute("UPDATE intake_quota SET refilled_at = refilled_at - interval '1 h'")
            body = (await declare_raw(hr, items, raw)).json()
            seen[name] = [(i["status"], i.get("error", {}).get("reason")) for i in body["items"]]
    return seen


@pytest.mark.parametrize("name", CORPUS)
async def test_the_same_items_are_refused_with_the_same_reason_as_before(name, platform, api, conn):
    """Naming the rule reorders the checks and changes nothing else: every item's status and
    reason equal the recorded ones."""
    assert DECISIONS.keys() == CORPUS.keys()
    assert await decide(api, conn, {name: CORPUS[name]}) == {name: DECISIONS[name]}


# Each item's (status, reason), first recorded by running CORPUS at 05e7785d, before #460 changed
# batches.py: #460 orders the item rules and names them, and refuses the same items for the same
# reasons. A change here changes which items are refused or why, so it needs a change of §6.1 in
# the specification first. To regenerate, print `await decide(api, conn, CORPUS)` at the commit
# wanted.
DECISIONS: dict[str, list] = {
    "one-by-one": [
        ("rejected", "INVALID_ARGUMENT"),
        ("rejected", "INVALID_ARGUMENT"),
        ("rejected", "FILE_TOO_LARGE"),
        ("rejected", "INVALID_ARGUMENT"),
        ("rejected", "RESOURCE_REQUIRED"),
        ("declared", None),
        ("rejected", "INVALID_ARGUMENT"),
        ("rejected", "INVALID_ARGUMENT"),
    ],
    "metadata-kinds": [
        ("rejected", "INVALID_ARGUMENT"),
        ("rejected", "INVALID_ARGUMENT"),
        ("declared", None),
        ("rejected", "INVALID_ARGUMENT"),
        ("declared", None),
        ("rejected", "INVALID_ARGUMENT"),
        ("declared", None),
        ("rejected", "INVALID_ARGUMENT"),
        ("declared", None),
        ("rejected", "INVALID_ARGUMENT"),
        ("declared", None),
        ("declared", None),
        ("declared", None),
    ],
    "limits": [
        ("declared", None),
        ("rejected", "INVALID_ARGUMENT"),
        ("declared", None),
        ("rejected", "INVALID_ARGUMENT"),
    ],
    "over-1000-files": [
        ("rejected", "INVALID_ARGUMENT"),
        ("rejected", "INVALID_ARGUMENT"),
        ("rejected", "TOO_MANY_FILES"),
        ("declared", None),
    ],
    "file-list-size": [("rejected", "FILE_LIST_TOO_LARGE"), ("declared", None)],
    "pairs": [
        ("rejected", "INVALID_ARGUMENT"),
        ("rejected", "INVALID_ARGUMENT"),
        ("declared", None),
        ("rejected", "INVALID_ARGUMENT"),
        ("rejected", "INVALID_ARGUMENT"),
        ("rejected", "INVALID_ARGUMENT"),
        ("rejected", "INVALID_ARGUMENT"),
        ("rejected", "INVALID_ARGUMENT"),
        ("rejected", "INVALID_ARGUMENT"),
        ("rejected", "INVALID_ARGUMENT"),
        ("rejected", "INVALID_ARGUMENT"),
        ("declared", None),
    ],
    "structure": [
        ("rejected", "INVALID_ARGUMENT"),
        ("rejected", "INVALID_ARGUMENT"),
        ("rejected", "INVALID_ARGUMENT"),
        ("rejected", "INVALID_ARGUMENT"),
        ("rejected", "INVALID_ARGUMENT"),
        ("rejected", "INVALID_ARGUMENT"),
        ("rejected", "INVALID_ARGUMENT"),
        ("rejected", "INVALID_ARGUMENT"),
        ("rejected", "INVALID_ARGUMENT"),
        ("rejected", "INVALID_ARGUMENT"),
        ("rejected", "INVALID_ARGUMENT"),
        ("rejected", "INVALID_ARGUMENT"),
        ("rejected", "INVALID_ARGUMENT"),
        ("declared", None),
        ("rejected", "INVALID_ARGUMENT"),
        ("rejected", "INVALID_ARGUMENT"),
        ("rejected", "INVALID_ARGUMENT"),
        ("declared", None),
    ],
    "metadata-9 levels": [("rejected", "INVALID_ARGUMENT"), ("declared", None)],
    "metadata-9 levels of objects": [("rejected", "INVALID_ARGUMENT"), ("declared", None)],
    "metadata-9 levels, the last an empty object": [
        ("rejected", "INVALID_ARGUMENT"),
        ("declared", None),
    ],
    "metadata-4000 levels of arrays": [("rejected", "INVALID_ARGUMENT"), ("declared", None)],
    "metadata-1300 levels of objects": [("rejected", "INVALID_ARGUMENT"), ("declared", None)],
    "metadata-NaN": [("rejected", "INVALID_ARGUMENT"), ("declared", None)],
    "metadata-Infinity": [("rejected", "INVALID_ARGUMENT"), ("declared", None)],
    "metadata--Infinity": [("rejected", "INVALID_ARGUMENT"), ("declared", None)],
    "metadata-beyond a double": [("rejected", "INVALID_ARGUMENT"), ("declared", None)],
    "metadata-NUL in a value": [("rejected", "INVALID_ARGUMENT"), ("declared", None)],
    "metadata-NUL in a nested key": [("rejected", "INVALID_ARGUMENT"), ("declared", None)],
    "metadata-NUL in a top-level key": [("rejected", "INVALID_ARGUMENT"), ("declared", None)],
    "metadata-lone high surrogate": [("rejected", "INVALID_ARGUMENT"), ("declared", None)],
    "metadata-lone low surrogate in a nested key": [
        ("rejected", "INVALID_ARGUMENT"),
        ("declared", None),
    ],
    "metadata-surrogates in the wrong order": [
        ("rejected", "INVALID_ARGUMENT"),
        ("declared", None),
    ],
    "document_id-NUL": [("rejected", "INVALID_ARGUMENT"), ("declared", None)],
    "document_id-surrogate": [("rejected", "INVALID_ARGUMENT"), ("declared", None)],
    "source_version-NUL": [("rejected", "INVALID_ARGUMENT"), ("declared", None)],
    "source_version-surrogate": [("rejected", "INVALID_ARGUMENT"), ("declared", None)],
    "title-NUL": [("rejected", "INVALID_ARGUMENT"), ("declared", None)],
    "title-surrogate": [("rejected", "INVALID_ARGUMENT"), ("declared", None)],
    "source_url-NUL": [("rejected", "INVALID_ARGUMENT"), ("declared", None)],
    "source_url-surrogate": [("rejected", "INVALID_ARGUMENT"), ("declared", None)],
    "resources-NUL": [("rejected", "INVALID_ARGUMENT"), ("declared", None)],
    "resources-surrogate": [("rejected", "INVALID_ARGUMENT"), ("declared", None)],
    "uploaded_by-NUL": [("rejected", "INVALID_ARGUMENT"), ("declared", None)],
    "uploaded_by-surrogate": [("rejected", "INVALID_ARGUMENT"), ("declared", None)],
    "path-NUL": [("rejected", "INVALID_ARGUMENT"), ("declared", None)],
    "role-NUL": [("rejected", "INVALID_ARGUMENT"), ("declared", None)],
    "role-surrogate": [("rejected", "INVALID_ARGUMENT"), ("declared", None)],
    "sha256-NUL": [("rejected", "INVALID_ARGUMENT"), ("declared", None)],
    "sha256-surrogate": [("rejected", "INVALID_ARGUMENT"), ("declared", None)],
    "media_type-NUL": [("rejected", "INVALID_ARGUMENT"), ("declared", None)],
}


def refused(field: str, rule: str, message: str) -> dict:
    return {"reason": "INVALID_ARGUMENT", "message": message,
            "metadata": {"field": field, "rule": rule}}  # fmt: skip


NESTED_NUL = '{"km_folder": {"a\\u0000": 1}}'
NOT_FINITE = '{"km_folder": [NaN]}'


def case(items: list[dict], index: int, field: str, rule: str, message: str, raw: str = ""):
    """A case of RULES; `raw` is the JSON text written for each "@raw" of `items`."""
    return items, raw, index, field, rule, message


# (items, the refused item's index, its field, rule and message): one per rule of §6.1 rule 1
# (#460, specification §12), rule 18 once per field it names, and the unstorable strings an
# earlier rule catches.
RULES = {
    "document-id-format": case([fresh("bad id!")], 0, "document_id", "DOCUMENT_ID_FORMAT",
        "document_id is not 1 to 256 characters of [A-Za-z0-9-_.~:]."),
    "document-id-repeated": case([fresh("x"), fresh("x")], 1, "document_id", "DOCUMENT_ID_REPEATED",
        "document_id is declared by an earlier item of this request."),
    "main-file-count": case([changed(two_files("m"), 1, role="main")], 0, "files",
        "MAIN_FILE_COUNT", "files does not have exactly one file whose role is main."),
    "file-role": case([two_files("r", role="extra")], 0, "files.1.role", "FILE_ROLE",
        "files.1.role is neither main nor attachment."),
    "file-path-repeated": case([two_files("p", path="p.pdf")], 0, "files.1.path",
        "FILE_PATH_REPEATED", "files.1.path repeats the path of an earlier file."),
    "file-path-form": case([two_files("f", path="a/../b.png")], 0, "files.1.path", "FILE_PATH_FORM",
        "files.1.path starts with /, or has an empty or .. segment."),
    "file-sha256-format": case([two_files("s", sha256="x")], 0, "files.1.sha256",
        "FILE_SHA256_FORMAT", "files.1.sha256 is not 64 hexadecimal characters."),
    "resources-count": case([fresh("r") | {"resources": ["hr-all", "x"]}], 0, "resources",
        "RESOURCES_COUNT", "resources does not hold exactly one non-empty key."),
    "source-version-format": case([fresh("v") | {"source_version": "1.5"}], 0, "source_version",
        "SOURCE_VERSION_FORMAT", "source_version is neither an integer of at most 18 digits nor"
        " an RFC 3339 date-time with an offset."),
    "metadata-depth": case([fresh("d") | {"metadata": {"k": deep(8)}}], 0, "metadata",
        "METADATA_DEPTH", "metadata is deeper than 8 levels of arrays and objects."),
    "metadata-key-count": case([fresh("c") | {"metadata": {f"k{n}": n for n in range(51)}}], 0,
        "metadata", "METADATA_KEY_COUNT", "metadata has more than 50 top-level keys."),
    "metadata-key-format": case([fresh("k") | {"metadata": {"bad key": 1}}], 0, "metadata",
        "METADATA_KEY_FORMAT",
        "A top-level key of metadata is not 1 to 64 characters of [A-Za-z0-9_.-]."),
    "metadata-size": case([fresh("z") | {"metadata": {"k": "x" * 8200}}], 0, "metadata",
        "METADATA_SIZE", "metadata is larger than 8192 bytes as stored."),
    "metadata-number-not-finite": case([fresh("n") | {"metadata": "@raw"}], 0, "metadata.km_folder",
        "METADATA_NUMBER_NOT_FINITE", "metadata.km_folder holds a number that is not finite.",
        raw=NOT_FINITE),
    "metadata-integer-range": case([fresh("i") | {"metadata": {"owner": {"n": 2**63}}}], 0,
        "metadata.owner", "METADATA_INTEGER_RANGE",
        "metadata.owner holds an integer outside the signed 64-bit range."),
    "title-length": case([fresh("t") | {"title": "t" * 1025}], 0, "title", "TITLE_LENGTH",
        "title is longer than 1024 characters."),
    "source-url-length": case([fresh("u") | {"source_url": "u" * 2049}], 0, "source_url",
        "SOURCE_URL_LENGTH", "source_url is longer than 2048 characters."),
    **{
        f"unstorable-{field}": case([bad], 0, field, "UNSTORABLE_CHARACTER",
            f"{field} holds U+0000 or a lone surrogate.", raw=raw)
        for field, bad, raw in (
            ("title", fresh("t") | {"title": "a\x00b"}, ""),
            ("source_url", fresh("u") | {"source_url": "a\ud800b"}, ""),
            ("resources.0", fresh("r") | {"resources": ["a\x00b"]}, ""),
            ("uploaded_by", fresh("b") | {"uploaded_by": "a\x00b"}, ""),
            ("files.1.path", two_files("p", path="a\x00b.png"), ""),
            ("files.1.media_type", two_files("m", media_type="image/\x00"), ""),
            ("metadata.km_folder", fresh("k") | {"metadata": "@raw"}, NESTED_NUL),
        )
    },
    "unstorable-document-id": case([fresh("x") | {"document_id": "a\x00b"}], 0, "document_id",
        "DOCUMENT_ID_FORMAT", "document_id is not 1 to 256 characters of [A-Za-z0-9-_.~:]."),
    "unstorable-source-version": case([fresh("v") | {"source_version": "1\x00"}], 0,
        "source_version", "SOURCE_VERSION_FORMAT", "source_version is neither an integer of at"
        " most 18 digits nor an RFC 3339 date-time with an offset."),
    "unstorable-role": case([two_files("r", role="a\ud800")], 0, "files.1.role", "FILE_ROLE",
        "files.1.role is neither main nor attachment."),
    "unstorable-sha256": case([changed(fresh("s"), 0, sha256="a\x00")], 0, "files.0.sha256",
        "FILE_SHA256_FORMAT", "files.0.sha256 is not 64 hexadecimal characters."),
    "unstorable-top-level-key": case([fresh("k") | {"metadata": {"a\x00b": 1}}], 0, "metadata",
        "METADATA_KEY_FORMAT",
        "A top-level key of metadata is not 1 to 64 characters of [A-Za-z0-9_.-]."),
}  # fmt: skip


@pytest.mark.parametrize(("items", "raw", "index", "field", "rule", "message"), RULES.values(),
                         ids=RULES.keys())  # fmt: skip
async def test_each_rule_of_rule_1_names_its_field_and_rule(
    items, raw, index, field, rule, message, platform, api
):
    """The refused item says which field and which rule; the declaration's other item is
    declared."""
    async with api() as hr:
        body = (await declare_raw(hr, [*items, fresh("good")], raw)).json()

    assert body["items"][index]["error"] == refused(field, rule, message)
    assert body["items"][-1]["status"] == "declared"


LONG_TITLE, LONG_URL = {"title": "t" * 1025}, {"source_url": "u" * 2049}
# (items, the refused item's index, its field and rule): an item breaking two rules gets the
# first in the specification's order (§6.1 rule 1), whatever order its fields or keys come in.
# The first cases take two rules next to each other in that order, the earlier first.
PAIRS = {
    "repeated-over-main-count": ([fresh("d"), changed(two_files("d"), 1, role="main")], 1,
        "document_id", "DOCUMENT_ID_REPEATED"),
    "main-count-over-role": ([changed(two_files("m", role="x"), 0, role="attachment")], 0,
        "files", "MAIN_FILE_COUNT"),
    "role-over-repeated-path": ([two_files("r", role="x", path="r.pdf")], 0, "files.1.role",
        "FILE_ROLE"),
    "repeated-path-over-path-form": ([changed(two_files("f", path="/a.png"), 0, path="/a.png")],
        0, "files.1.path", "FILE_PATH_REPEATED"),
    "sha256-over-resources": ([changed(fresh("s"), 0, sha256="x") | {"resources": ["a", "b"]}],
        0, "files.0.sha256", "FILE_SHA256_FORMAT"),
    "resources-over-source-version": ([fresh("r") | {"resources": [], "source_version": "1.5"}],
        0, "resources", "RESOURCES_COUNT"),
    "source-version-over-depth": (
        [fresh("v") | {"source_version": "1.5", "metadata": {"k": deep(8)}}], 0,
        "source_version", "SOURCE_VERSION_FORMAT"),
    "key-count-over-key-format": (
        [fresh("c") | {"metadata": {f"k{n}": n for n in range(50)} | {"bad key": 1}}], 0,
        "metadata", "METADATA_KEY_COUNT"),
    "key-format-over-size": ([fresh("k") | {"metadata": {"bad key": "x" * 8200}}], 0,
        "metadata", "METADATA_KEY_FORMAT"),
    "size-over-not-finite": ([fresh("z") | {"metadata": {"a": float("nan"), "b": "x" * 8200}}],
        0, "metadata", "METADATA_SIZE"),
    "not-finite-over-range-on-one-key": (
        [fresh("n") | {"metadata": {"k": [2**63, float("inf")]}}], 0, "metadata.k",
        "METADATA_NUMBER_NOT_FINITE"),
    "range-over-title": ([fresh("i") | LONG_TITLE | {"metadata": {"k": 2**63}}], 0,
        "metadata.k", "METADATA_INTEGER_RANGE"),
    "title-over-source-url": ([fresh("t") | LONG_TITLE | LONG_URL], 0, "title",
        "TITLE_LENGTH"),
    "source-url-over-unstorable-title": ([fresh("u") | LONG_URL | {"title": "a\x00"}], 0,
        "source_url", "SOURCE_URL_LENGTH"),
    "title-long-and-unstorable": ([fresh("t") | {"title": "\x00" * 1025}], 0, "title",
        "TITLE_LENGTH"),
    "source-url-long-and-unstorable": ([fresh("u") | {"source_url": "\ud800" * 2049}], 0,
        "source_url", "SOURCE_URL_LENGTH"),
    "unstorable-first-key-in-code-point-order": (
        [fresh("o") | {"metadata": {"b": "a\x00", "B": "a\x00"}}], 0, "metadata.B",
        "UNSTORABLE_CHARACTER"),
    "format-before-repeated": ([fresh("bad id!"), fresh("bad id!")], 1, "document_id",
        "DOCUMENT_ID_FORMAT"),
    "repeated-before-unstorable": ([fresh("d"), fresh("d") | {"title": "a\x00"}], 1,
        "document_id", "DOCUMENT_ID_REPEATED"),
    "sha256-before-unstorable": ([changed(fresh("s"), 0, sha256="x") | {"title": "a\x00"}], 0,
        "files.0.sha256", "FILE_SHA256_FORMAT"),
    "title-before-unstorable-metadata": (
        [fresh("t") | {"title": "t" * 1025, "metadata": {"k": "a\x00"}}], 0, "title",
        "TITLE_LENGTH"),
    "depth-before-key-format": ([fresh("d") | {"metadata": {"bad key": deep(8)}}], 0, "metadata",
        "METADATA_DEPTH"),
    "depth-before-key-count": (
        [fresh("d") | {"metadata": {f"k{n}": deep(8) for n in range(51)}}], 0, "metadata",
        "METADATA_DEPTH"),
    "size-before-range": ([fresh("z") | {"metadata": {"a": 2**63, "b": "x" * 8200}}], 0,
        "metadata", "METADATA_SIZE"),
    "finite-before-range": ([fresh("n") | {"metadata": {"b": float("nan"), "a": 2**63}}], 0,
        "metadata.b", "METADATA_NUMBER_NOT_FINITE"),
    "first-key-in-code-point-order": ([fresh("o") | {"metadata": {"b": 2**63, "B": 2**63}}],
        0, "metadata.B", "METADATA_INTEGER_RANGE"),
    "path-form-before-sha256": ([changed(two_files("p", path="/b.png"), 0, sha256="x")], 0,
        "files.1.path", "FILE_PATH_FORM"),
    "lowest-file-index": ([changed(two_files("l", sha256="x"), 0, sha256="y")], 0,
        "files.0.sha256", "FILE_SHA256_FORMAT"),
    "the-later-of-a-repeated-path": (
        [fresh("r") | {"files": [*two_files("r")["files"], two_files("r")["files"][1]]}], 0,
        "files.2.path", "FILE_PATH_REPEATED"),
    "invalid-before-file-size": ([changed(fresh("b"), 0, sha256="x", size=50 * 2**20 + 1)], 0,
        "files.0.sha256", "FILE_SHA256_FORMAT"),
    "invalid-before-file-count": ([changed(item_of("c", 1001), 1000, sha256="x")], 0,
        "files.1000.sha256", "FILE_SHA256_FORMAT"),
    "title-before-uploaded-by": ([fresh("u") | {"uploaded_by": "a\x00", "title": "b\x00"}], 0,
        "title", "UNSTORABLE_CHARACTER"),
    "path-before-media-type": ([changed(two_files("m", media_type="\x00"), 1, path="\x00")], 0,
        "files.1.path", "UNSTORABLE_CHARACTER"),
}  # fmt: skip


@pytest.mark.parametrize(("items", "index", "field", "rule"), PAIRS.values(), ids=PAIRS.keys())
async def test_an_item_breaking_two_rules_gets_the_first_in_the_fixed_order(
    items, index, field, rule, platform, api, conn
):
    """A resend gets the same answer."""
    async with api() as hr:
        first = (await declare_raw(hr, [*items, fresh("good")], "")).json()
        await conn.execute("UPDATE intake_quota SET refilled_at = refilled_at - interval '1 h'")
        again = (await declare_raw(hr, [*items, fresh("good")], "")).json()

    assert first["items"][index]["error"]["metadata"] == {"field": field, "rule": rule}
    assert again["items"][index]["error"] == first["items"][index]["error"]


async def test_two_bodies_alike_but_for_metadata_past_the_depth_limit_get_one_answer(platform, api):
    """§5.1 makes them one body, so a replay answers the second with the first's response, and a
    fresh declaration of either answers the same."""
    one = fresh("d") | {"metadata": {"bad key": deep(8)}}
    other = fresh("d") | {"metadata": {f"k{n}": deep(8) for n in range(51)}}
    async with api() as hr:
        first = await declare_raw(hr, [one, fresh("good")], "", **{"idempotency-key": "k"})
        replayed = await declare_raw(hr, [other, fresh("good")], "", **{"idempotency-key": "k"})
        fresh_other = await declare_raw(hr, [other, fresh("good")], "")

    assert replayed.json() == first.json()
    assert fresh_other.json()["items"][0]["error"] == first.json()["items"][0]["error"]


async def test_a_refusal_reads_back_the_same_from_the_replay_the_batch_and_the_422(platform, api):
    """The item record keeps the field and the rule (scope 4 of #460)."""
    bad = two_files("bad", sha256="x")
    expected = refused("files.1.sha256", "FILE_SHA256_FORMAT",
                       "files.1.sha256 is not 64 hexadecimal characters.")  # fmt: skip
    async with api() as hr:
        declared = await hr.post("/v1/batches", json={"items": [bad, fresh("good")]},
                                 headers={"idempotency-key": "k"})  # fmt: skip
        replayed = await hr.post("/v1/batches", json={"items": [bad, fresh("good")]},
                                 headers={"idempotency-key": "k"})  # fmt: skip
        batch = await hr.get(f"/v1/batches/{declared.json()['batch_id']}")
        alone = await hr.post("/v1/batches", json={"items": [bad]})

    assert declared.json()["items"][0]["error"] == expected
    assert replayed.json() == declared.json()
    assert batch.json()["items"][0]["error"] == expected
    assert alone.status_code == 422 and alone.json()["items"][0]["error"] == expected


async def test_another_reason_carries_no_metadata(platform, api):
    async with api() as hr:
        body = (await hr.post("/v1/batches", json={"items": [OVER_LIMIT, fresh("good")]})).json()

    assert body["items"][0]["error"] == {
        "reason": "TOO_MANY_FILES",
        "message": "The item has more than 1000 files.",
    }


async def test_the_openapi_document_describes_the_item_error(api):
    async with api() as hr:
        schemas = (await hr.get("/openapi.json")).json()["components"]["schemas"]

    for outcome in ("DeclaredOutcome", "BatchItem"):
        assert schemas[outcome]["properties"]["error"]["$ref"] == "#/components/schemas/ItemError"
    error = schemas["ItemError"]
    assert error["required"] == ["reason", "message"]
    assert error["properties"]["metadata"]["additionalProperties"] == {"type": "string"}
    assert "null" not in json.dumps(error["properties"]["metadata"])
    assert "metadata.rule" in error["properties"]["message"]["description"]
    assert "ItemError" in schemas["ErrorResponse"]["properties"]["items"]["description"]


CANARY = "CANARY460"
# Each kind of refused item, with CANARY in the value, key or string that breaks the rule, or in
# a string inside the structure that does; the item before a repeated one is declared.
CANARIES = {
    "document_id": fresh("x") | {"document_id": f"{CANARY}!"},
    "repeated": [fresh("x") | {"document_id": CANARY}] * 2,
    "main-file-count": changed(two_files("m", path=f"{CANARY}.pdf"), 1, role="main"),
    "role": two_files("r", role=CANARY),
    "repeated-path": fresh("p")
    | {
        "files": [
            *two_files("p", path=f"{CANARY}.png")["files"],
            two_files("p", path=f"{CANARY}.png")["files"][1],
        ]
    },  # fmt: skip
    "path-form": two_files("f", path=f"{CANARY}/../b.png"),
    "sha256": two_files("s", sha256=CANARY),
    "resources": fresh("r") | {"resources": [CANARY, CANARY]},
    "source_version": fresh("v") | {"source_version": CANARY},
    "depth": fresh("d") | {"metadata": {"k": [deep(7), CANARY]}},
    "key-count": fresh("c") | {"metadata": {f"k{n}": CANARY for n in range(51)}},
    "key-format": fresh("k") | {"metadata": {f"{CANARY} key": 1}},
    "size": fresh("z") | {"metadata": {"k": CANARY * 1000}},
    "not-finite": fresh("n") | {"metadata": {"k": {CANARY: float("inf")}}},
    "integer-range": fresh("i") | {"metadata": {"k": {CANARY: 2**63}}},
    "title": fresh("t") | {"title": CANARY * 200},
    "source_url": fresh("u") | {"source_url": CANARY * 300},
    **{
        f"unstorable-{name}": bad
        for name, bad in (
            ("document_id", fresh("x") | {"document_id": f"\x00{CANARY}"}),
            ("title", fresh("t") | {"title": f"\x00{CANARY}"}),
            ("source_url", fresh("u") | {"source_url": f"\ud800{CANARY}"}),
            ("resources", fresh("r") | {"resources": [f"\x00{CANARY}"]}),
            ("uploaded_by", fresh("b") | {"uploaded_by": f"\x00{CANARY}"}),
            ("path", two_files("p", path=f"\x00{CANARY}.png")),
            ("media_type", two_files("m", media_type=f"\x00{CANARY}")),
            ("nested-key", fresh("k") | {"metadata": {"k": {f"\x00{CANARY}": 1}}}),
            ("value", fresh("k") | {"metadata": {"k": [f"\ud800{CANARY}"]}}),
        )
    },
}


def without_document_ids(body: dict) -> str:
    """The body as text, less each item's document_id: a document_id of the wrong format is
    answered as sent (the item's own field, which #460 leaves as it is)."""
    items = [{k: v for k, v in i.items() if k != "document_id"} for i in body.get("items", [])]
    return json.dumps(body | {"items": items})


@pytest.mark.parametrize("kind", CANARIES.values(), ids=CANARIES.keys())
async def test_no_refused_value_reaches_the_answer_the_record_or_the_log(
    kind, platform, api, caplog
):
    """The answer, its replay, the record (the batch as GET /v1/batches/{id} answers it, not
    the stored row), a declaration of the item alone (422) and every log line, as the JSON
    formatter writes it with its correlation fields, hold no part of the value that refused the
    item."""
    alone = kind if isinstance(kind, list) else [kind]
    items = [*alone, fresh("good")]
    with caplog.at_level(logging.DEBUG):
        async with api() as hr:
            sent = await declare_raw(hr, items, "", **{"idempotency-key": "k"})
            replayed = await declare_raw(hr, items, "", **{"idempotency-key": "k"})
            batch = await hr.get(f"/v1/batches/{sent.json()['batch_id']}")
            by_itself = await declare_raw(hr, alone, "")
        logging.getLogger("kp_admission").warning("control %s", CANARY)
    logged = [cli.JsonFormatter().format(r) for r in caplog.records]

    assert CANARY in json.dumps(items)  # the scan can see the canary where it is
    assert [i["status"] for i in sent.json()["items"]].count("rejected") == 1
    assert by_itself.json()["items"][-1]["status"] == "rejected"
    assert (by_itself.status_code == 422) is (len(alone) == 1)
    for body in (sent.json(), replayed.json(), batch.json(), by_itself.json()):
        assert CANARY not in without_document_ids(body)
    assert f"control {CANARY}" in logged[-1]  # a logged canary is seen
    assert not [line for line in logged[:-1] if CANARY in line]


KIND = refused("source_version", "SOURCE_VERSION_KIND", "source_version is not of the kind,"
               " integer or date-time, of the document's latest Source Revision.")  # fmt: skip


async def test_a_source_version_of_the_other_kind_names_its_field_at_declaration_and_finalization(
    seeded, api, store, conn
):
    """§6.1 rule 6 and §6.2 rule 4. C's latest Source Revision has no source_version, as one
    made while the Source ordered by arrival, so a date-time is declared for it, then meets the
    integer another batch admitted first."""
    kind = KIND
    await conn.execute(
        "UPDATE source_revision SET source_version = NULL WHERE document_uid ="
        " (SELECT document_uid FROM document WHERE document_id = 'C')"
    )
    timed = C1 | {"source_version": "2026-12-07T10:00:00Z", "files": [file("c.pdf", "t", PDF)]}
    numbered = C1 | {"source_version": "5", "files": [file("c.pdf", "5", PDF)]}
    async with api() as hr:
        b = B2 | {"source_version": "2026-12-07T10:00:00Z"}
        declared = (await hr.post("/v1/batches", json={"items": [b, fresh("good")]})).json()
        first = (await hr.post("/v1/batches", json={"items": [timed]})).json()
        upload(store, first, [timed])
        await submit(hr, store, [numbered])
        finalized = await hr.post(f"/v1/batches/{first['batch_id']}/finalize")
        batch = (await hr.get(f"/v1/batches/{first['batch_id']}")).json()

    assert declared["items"][0]["error"] == kind
    assert first["items"][0]["status"] == "declared"
    assert finalized.status_code == 422 and finalized.json()["items"][0]["error"] == kind
    assert batch["items"][0]["error"] == kind


SPEC = Path(__file__).parents[2] / "docs/design/knowledge-platform-admission-spec.md"


def test_the_rule_codes_are_the_same_in_the_code_the_specification_and_the_tests():
    """§12's table lists the rules and their messages; RULES and KIND exercise each."""
    table = SPEC.read_text().split("| `metadata.rule` | `metadata.field` | `message` |\n")[1]
    rows = re.findall(r"^\| `([A-Z0-9_]+)`[^|]*\| `([^`]+)`[^|]*\| `([^`]+)` \|$",
                      table.split("\n\n")[0], re.M)  # fmt: skip
    tested = {rule for _, _, _, _, rule, _ in RULES.values()} | {KIND["metadata"]["rule"]}

    assert set(get_args(Rule)) == set(_RULES) == {code for code, _, _ in rows} == tested
    # A row naming several fields writes {field} in its message.
    messages = [message.replace("{field}", field) for _, field, message in rows]
    assert [_RULES[code].format(field) for code, field, _ in rows] == messages


def test_every_string_field_of_an_item_is_checked_for_what_text_cannot_hold():
    """faults() reads the item's fields from the model; the item rule lists its strings by hand,
    so a string field added to DeclaredItem or DeclaredFile and not to that list fails here."""
    for model, put in (
        (DeclaredItem, lambda name, value: fresh("x") | {name: value}),
        (DeclaredFile, lambda name, value: two_files("x", **{name: value})),
    ):
        for name, info in model.model_fields.items():
            if name == "metadata" or "str" not in str(info.annotation):
                continue
            value = ["a\x00"] if "list" in str(info.annotation) else "a\x00"
            item = DeclaredItem.model_validate(put(name, value))
            violation = _invalid(item, False)

            assert item.faults(), name
            assert violation and name in violation.field, name
