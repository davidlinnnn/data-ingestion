"""The test Authorizer reads model-1 (src/kp_admission/authz.zed) and records each question the
model could never allow."""

import pytest

from kp_admission.authz import Ref
from tests.admission.authz_fake import MODEL, UNGRANTABLE, FakeAuthorizer, grantable


def test_model_1_grants_manage_and_place_to_a_source_and_read_to_a_user_or_client():
    assert grantable(MODEL.read_text()) == {
        ("source", "manage"), ("source", "place"), ("user", "read"), ("client", "read"),
    }  # fmt: skip


def test_a_line_the_reader_does_not_know_fails_rather_than_drops_out():
    with pytest.raises(ValueError, match="permission edit = reader->owner"):
        grantable("definition resource {\n    permission edit = reader->owner\n}")


async def test_a_question_the_model_cannot_allow_is_recorded_and_an_allowed_one_is_not():
    authorizer = FakeAuthorizer()
    await authorizer.check(Ref(type="user", id="alice"), "read", "s1/hr-all", trace_id="t")
    await authorizer.check(Ref(type="user", id="alice"), "manage", "s1/hr-all", trace_id="t")
    await authorizer.list_resources(Ref(type="client", id="agent"), "place", trace_id="t")

    asked = list(UNGRANTABLE)
    UNGRANTABLE.clear()  # the conftest fixture would fail this test otherwise
    assert asked == [("user", "manage"), ("client", "place")]
