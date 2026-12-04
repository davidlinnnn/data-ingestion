"""corpus.py's target resolution and construct detection, from hand-worked documents.

    .venv/bin/python -m pytest docs/validation/351/test_corpus.py
"""

import corpus


def test_targets_resolve_as_the_content_spec_matches_attachments():
    main = "docs/guide/a.md"
    assert corpus.resolve("img/x.png", main) == "docs/guide/img/x.png"
    assert corpus.resolve("./img/../img/x.png", main) == "docs/guide/img/x.png"
    assert corpus.resolve("../../x.png", main) == "x.png"
    assert corpus.resolve("/images/x.png", main) == "images/x.png"
    assert corpus.resolve("my%20img.png", main) == "docs/guide/my img.png"
    assert corpus.resolve("X.PNG", main) == "docs/guide/X.PNG"  # case kept: matching is exact
    # what fails ATTACHMENT_MISSING before any lookup
    assert corpus.resolve("../../../x.png", main) is None
    assert corpus.resolve("", main) is None
    assert corpus.resolve("%ff.png", main) is None
    assert corpus.is_url("https://example.com/a.png") and corpus.is_url("//cdn/a.png")
    assert corpus.is_url("data:image/png;base64,AA") and not corpus.is_url("a.png")


DOC = """---
title: t
---

# ![icon](i.png) Title

Text[^1] and $$a_1 * b$$.

[^1]: note

| a | b |
|---|---|
| ![](c.png) | [![d](c.png)](https://example.com) |

> one
>
> two

<!-- <img src="hidden.png"> -->

<table><tr><td rowspan="2"><img src="h.png"></td></tr></table>

![remote](https://example.com/r.png)
"""


def test_scan_finds_each_edge_construct_and_where_each_image_stands():
    found = corpus.scan(DOC)
    assert found["front_matter"] and found["footnote"]
    assert found["math_with_emphasis_chars"] and found["multi_paragraph_blockquote"]
    assert [(i["target"], i["in_heading"], i["in_table"], i["in_link"]) for i in found["images"]] == [
        ("i.png", True, False, False),
        ("c.png", False, True, False),
        ("c.png", False, True, True),
        ("https://example.com/r.png", False, False, False),
    ]
    # a commented-out <img> is not raw HTML the mapper delivers
    assert found["html_image_targets"] == ["h.png"]
    assert found["counts"] == {"pipe_tables": 1, "html_blocks": 1, "html_tables": 1, "html_images": 1}


def test_plain_document_has_no_edge_constructs():
    found = corpus.scan("# T\n\n> one paragraph\n\n$$a+b$$\n\n---\n\n```\n[^x] $$a*b$$\n```\n\ntext\n")
    assert not any(found[k] for k in ("front_matter", "footnote", "math_with_emphasis_chars",
                                      "multi_paragraph_blockquote"))  # fmt: skip
    assert found["images"] == []
    assert found["counts"] == {"pipe_tables": 0, "html_blocks": 0, "html_tables": 0, "html_images": 0}


def test_package_reports_a_missing_attachment_and_an_unlabelled_image(tmp_path):
    (tmp_path / "img").mkdir()
    (tmp_path / "img" / "a.png").write_bytes(b"a")
    (tmp_path / "main.md").write_text("![](img/a.png)\n\n![](img/a.png)\n\n![](img/b.png)\n", encoding="utf-8")
    doc = {"id": "x", "origin": "self-made", "language": "en", "title": "t", "licence": "l",
           "source": "s", "root": str(tmp_path), "main": "main.md"}  # fmt: skip
    entry = corpus.package(doc)
    assert entry["missing"] == ["img/b.png", "(no label) img/a.png"]
    assert entry["edges"] == ["image_used_twice"]
    labelled = corpus.package({**doc, "image_labels": {"img/a.png": {"figure_type": "table", "has_text": True}}})
    assert labelled["missing"] == ["img/b.png"]
    assert labelled["edges"] == ["image_used_twice", "table_as_image"]


def test_visual_tokens_follow_the_documented_examples():
    assert corpus.visual_tokens(200, 200) == 64
    assert corpus.visual_tokens(1000, 1000) == 1296
    assert corpus.visual_tokens(1920, 1080) == 2691
    assert 4700 < corpus.visual_tokens(3840, 2160) <= 4784
