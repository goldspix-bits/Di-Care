import json
from collections.abc import Callable
from typing import Any
from uuid import UUID

import httpx
import pytest

from app.identity.access import _ROLES, Binding, FixedRoles, PolicyUnavailable
from app.identity.relationships import RelationshipPolicy, Relationships, plan
from app.identity.scope import Scope

SETTINGS = Relationships(
    url="https://fga.example", store="STORE", model="01JF0000000000000000000000"
)
SCOPE = Scope(*(UUID(int=i) for i in range(1, 6)))
USER = f"user:{SCOPE.operator_id}/{SCOPE.principal_id}"
OBJECT = f"scope:{SCOPE.operator_id}/{SCOPE.site_id}/{SCOPE.entity_id}"


def policy(answer: Callable[[httpx.Request], httpx.Response]) -> RelationshipPolicy:
    return RelationshipPolicy(
        SETTINGS, httpx.Client(transport=httpx.MockTransport(answer))
    )


def binding(role: str = "capture") -> Binding:
    return Binding(subject="actor", role=role, scope=SCOPE)


def test_check_names_the_exact_model_person_role_and_scope() -> None:
    seen: list[Any] = []

    def answer(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/stores/STORE/check"
        seen.append(json.loads(request.content))
        return httpx.Response(200, json={"allowed": True})

    assert policy(answer).allows(binding(), "session.start")
    assert seen == [
        {
            "authorization_model_id": SETTINGS.model,
            "tuple_key": {"user": USER, "relation": "capture", "object": OBJECT},
            "consistency": "HIGHER_CONSISTENCY",
        }
    ]


def test_a_relationship_never_adds_an_action_to_a_role() -> None:
    def never(request: httpx.Request) -> httpx.Response:
        raise AssertionError("The role already refuses this")

    assert not policy(never).allows(binding(), "finance.review.read")
    assert not policy(never).allows(binding("superuser"), "site.read")


@pytest.mark.parametrize(
    "reply",
    [
        httpx.Response(500),
        httpx.Response(400, json={"code": "authorization_model_not_found"}),
        httpx.Response(200, text="not json"),
        httpx.Response(200, json=[]),
        httpx.Response(200, json={}),
        httpx.Response(200, json={"allowed": "true"}),
        httpx.Response(302, headers={"location": "https://elsewhere.example"}),
    ],
)
def test_anything_but_a_clear_answer_is_unavailable(reply: httpx.Response) -> None:
    with pytest.raises(PolicyUnavailable):
        policy(lambda _: reply).allows(binding(), "site.read")


def test_an_outage_never_reuses_an_earlier_answer() -> None:
    answers = iter([True])

    def answer(request: httpx.Request) -> httpx.Response:
        if next(answers, False):
            return httpx.Response(200, json={"allowed": True})
        raise httpx.ConnectError("down")

    checked = policy(answer)
    assert checked.allows(binding(), "site.read")
    with pytest.raises(PolicyUnavailable):
        checked.allows(binding(), "site.read")


def test_confirmed_relationships_decide_exactly_like_the_fixed_roles() -> None:
    fixed = FixedRoles()
    actions = {action for role in _ROLES.values() for action in role} | {"approval"}
    confirmed = policy(lambda _: httpx.Response(200, json={"allowed": True}))
    denied = policy(lambda _: httpx.Response(200, json={"allowed": False}))
    for role in (*_ROLES, "admin"):
        for action in actions:
            expected = fixed.allows(binding(role), action)
            assert confirmed.allows(binding(role), action) is expected, (role, action)
            assert denied.allows(binding(role), action) is False


def test_the_plan_only_touches_relationships_that_changed() -> None:
    wanted = {("u1", "capture", "s1"), ("u2", "billing", "s1")}
    found = {("u1", "capture", "s1"), ("u2", "capture", "s1"), ("u9", "manager", "s1")}
    assert plan(wanted, found) == (
        [("u2", "billing", "s1")],
        [("u2", "capture", "s1"), ("u9", "manager", "s1")],
    )


def test_the_service_address_must_be_encrypted_unless_it_is_the_demo() -> None:
    from pydantic import ValidationError

    from app.identity.oidc import Settings

    values: dict[str, Any] = dict(
        issuer="https://id.example",
        client_id="client",
        origin="https://app.example",
        bindings=(),
    )
    assert Settings(**values, relationships=SETTINGS)
    with pytest.raises(ValidationError):
        Settings(
            **values,
            relationships=SETTINGS.model_copy(update={"url": "http://fga.example"}),
        )


def test_many_questions_go_out_together_and_keep_their_order() -> None:
    sent: list[int] = []

    def answer(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/stores/STORE/batch-check"
        asked = json.loads(request.content)
        assert asked["consistency"] == "HIGHER_CONSISTENCY"
        assert asked["authorization_model_id"] == SETTINGS.model
        sent.append(len(asked["checks"]))
        return httpx.Response(
            200,
            json={
                "result": {
                    one["correlation_id"]: {"allowed": one["correlation_id"] != "61"}
                    for one in reversed(asked["checks"])
                }
            },
        )

    many = [binding("superuser"), *[binding("headoffice")] * 70]
    found = policy(answer).allows_each(many, "network.read")
    assert sent == [50, 20]
    assert [n for n, yes in enumerate(found) if not yes] == [0, 61]


@pytest.mark.parametrize(
    "result",
    [None, {}, {"0": {"allowed": True}}, {"0": {"allowed": True}, "1": {"error": {}}}],
)
def test_one_missing_answer_fails_all_questions(result: Any) -> None:
    asked = policy(lambda _: httpx.Response(200, json={"result": result}))
    with pytest.raises(PolicyUnavailable):
        asked.allows_each([binding("headoffice")] * 2, "network.read")
