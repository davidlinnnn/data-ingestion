"""An Authorizer for PEP tests (#113); never selectable in a deployment's configuration. It
answers as told, and records every question model-1 could never allow, so that a PEP asking one
fails its test (tests/admission/conftest.py) before a real provider denies it in production."""

import re
from pathlib import Path

import kp_admission
from kp_admission.authz import Action, Decision, Outcome, Reason, Ref, new_decision

MODEL = Path(kp_admission.__file__).with_name("authz.zed")
# A question a PEP asks although model-1 grants it to no such subject, and the ruling that allows
# it: a real provider would deny every such check.
OUTSIDE_THE_MODEL = {
    ("source", "read"): "the Source-facing reads ask about the Source only until the authorization "
    "release, then about the user (#76, user ruling 2026-12-08; admission spec §5.9)",
}
UNGRANTABLE: list[tuple[str, str]] = []  # asked outside model-1 and OUTSIDE_THE_MODEL


def grantable(model: str) -> frozenset[tuple[str, str]]:
    """The (subject type, action) pairs `model` can grant: a permission is a union of relations,
    a relation a union of subject types. Any other line fails, so the model is read in full."""
    relations: dict[str, set[str]] = {}
    pairs: set[tuple[str, str]] = set()
    for line in (raw.split("//")[0].strip() for raw in model.splitlines()):
        if relation := re.fullmatch(r"relation (\w+): ([\w |]+)", line):
            relations[relation[1]] = {t.strip() for t in relation[2].split("|")}
        elif permission := re.fullmatch(r"permission (\w+)\s*=\s*([\w +]+)", line):
            for name in permission[2].split("+"):
                pairs |= {(t, permission[1]) for t in relations[name.strip()]}
        elif line and not re.fullmatch(r"definition \w+ \{\}|definition resource \{|\}", line):
            raise ValueError(f"authz.zed has a line this reader does not know: {line}")
    return frozenset(pairs)


GRANTABLE = grantable(MODEL.read_text())


def _asked(subject: Ref, action: Action) -> None:
    if (subject.type, action) not in GRANTABLE.union(OUTSIDE_THE_MODEL):
        UNGRANTABLE.append((subject.type, action))


class FakeAuthorizer:
    """Every call returns `outcome`. A deny carries `reason`; `list_resources` returns
    `resource_ids`, `page_size` at a time (all in one page without it), or nothing visible when
    the outcome is deny. `pages` gives the pages themselves instead, so one can be empty with
    more to follow."""

    decided_by = "fake/model-1"

    def __init__(
        self,
        outcome: Outcome = "allow",
        reason: Reason = "no_relation",
        resource_ids: tuple[str, ...] = (),
        page_size: int | None = None,
        pages: tuple[tuple[str, ...], ...] | None = None,
    ) -> None:
        self.outcome: Outcome = outcome
        self.reason: Reason = reason
        self.resource_ids = resource_ids
        self.page_size = page_size
        self.pages = pages

    async def check(
        self,
        subject: Ref,
        action: Action,
        resource_id: str,
        *,
        actor: Ref | None = None,
        trace_id: str,
    ) -> Decision:
        _asked(subject, action)
        reason = self.reason if self.outcome == "deny" else None
        args = (self.decided_by, subject, action, resource_id, actor, trace_id)
        return new_decision(self.outcome, *args, reason=reason)

    async def list_resources(
        self,
        subject: Ref,
        action: Action,
        *,
        actor: Ref | None = None,
        cursor: str | None = None,
        trace_id: str,
    ) -> Decision:
        _asked(subject, action)
        args = (self.decided_by, subject, action, None, actor, trace_id)
        if self.outcome == "unavailable":
            return new_decision("unavailable", *args)
        ids = list(self.resource_ids) if self.outcome == "allow" else []
        size = self.page_size or len(ids) or 1
        pages = [ids[start : start + size] for start in range(0, len(ids), size)] or [[]]
        if self.pages is not None and self.outcome == "allow":
            pages = [list(page) for page in self.pages]
        page = int(cursor or 0)
        more = str(page + 1) if page + 1 < len(pages) else None
        return new_decision("allow", *args, resource_ids=pages[page], next_cursor=more)
