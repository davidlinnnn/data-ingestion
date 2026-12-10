"""#512: each SCHEMA control of tests/test_canonical_mapping.py (REMOVED), run against the checks
before #512. Run from a checkout of the base commit, so `tests` and `kp_canonicalization` are the
old ones:

    cd <checkout at 77b9d192> && .venv/bin/python <this file>

Each control sets one removed field to the value the control adds back, on content the old
build made; the old check_content and validate must pass every one (so the new SCHEMA's refusal
is the removal's doing). Prints one line per control.
"""

import asyncio
import copy
import subprocess
import sys

sys.path.insert(0, ".")
from kp_canonicalization.methods import canonical_mapping as m  # noqa: E402
from kp_canonicalization.ports.object_store import DictObjectStore  # noqa: E402
from tests import test_canonical_mapping as t  # noqa: E402

TABLE = 2  # the table-status entry of #/tables/0
CONTROLS = {
    "bbox.unit": lambda c: t.block(c, "#/texts/1")["locators"][0]["bbox"].update(unit="pt"),
    "bbox.coord_origin": lambda c: t.block(c, "#/texts/1")["locators"][0]["bbox"].update(
        coord_origin="BOTTOMLEFT"),
    "native_text bbox.unit": lambda c: t.block(c, "#/pictures/0")["native_text"][0]["locators"][
        0]["bbox"].update(unit="pt"),
    "content.html": lambda c: c["enrichments"][TABLE]["content"].update(html="<table/>"),
    "method_ref.digest": lambda c: c["enrichments"][0]["method_ref"].update(digest="e" * 64),
    "module_digest": lambda c: c["processing"]["methods"][0].update(module_digest="9" * 64),
    "runtime_identity": lambda c: c["processing"].update(
        runtime_identity={"python": "3.12", "build_id": "1-r1"}),
    "evidence_refs": lambda c: c["enrichments"][0].update(evidence_refs=[]),
    "signals": lambda c: c["enrichments"][TABLE].update(signals=t.D3_SIGNALS),
    "evidence in artifacts.kind": lambda c: [a for a in c["artifacts"] if a["kind"] == "evidence"],
}  # fmt: skip


async def main() -> int:
    store = DictObjectStore()
    native = t.result()["native"]
    store.objects[native["page_images"][0]["ref"]] = t.PAGE_PNG
    store.objects[native["picture_images"][0]["ref"]] = t.PICTURE_PNG
    store.objects[f"{t.ITEMS}{t.CROP_KEY}/crop.png"] = t.CROP_PNG
    built = await t.built(store)
    head = subprocess.check_output(["git", "rev-parse", "--short", "HEAD"], text=True).strip()
    print(f"checks of {head}")
    failed = 0
    for name, change in CONTROLS.items():
        content = copy.deepcopy(built)
        found = change(content)
        if name == "evidence in artifacts.kind":  # the old build lists the formula's crop
            assert found, "no evidence entry in the old manifest"
        try:
            m.check_content(content)
            await m.validate(content, t.result(), t.document(), store)
            print(f"{name}: old checks pass")
        except Exception as exc:  # noqa: BLE001
            failed += 1
            print(f"{name}: old checks REFUSE {exc!r}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
