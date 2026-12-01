"""The projection owner guide (#301) lists every public call of the consumer SDK, no more and no
fewer: each call has a level-4 heading that starts with the call's name and `()` in backticks."""

import inspect
import re
from pathlib import Path

from kp_sdk.projection import ProjectionClient

GUIDE = Path(__file__).parents[1] / "docs/design/knowledge-platform-projection-owner-guide.md"


def test_the_guide_lists_every_public_call_of_the_projection_client():
    listed = re.findall(r"^#### `(\w+)\(\)`", GUIDE.read_text(), flags=re.MULTILINE)
    public = [
        name
        for name, member in vars(ProjectionClient).items()
        if not name.startswith("_") and inspect.isfunction(member)
    ]
    assert len(listed) == len(set(listed)), "a call is listed twice"
    assert sorted(listed) == sorted(public)
