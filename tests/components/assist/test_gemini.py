import base64
import json
import logging
from pathlib import Path
from typing import Any

import httpx
import pytest
from pydantic import ValidationError

from app.assist.briefing.facts import Fact, check
from app.assist.gateway import MARK, Unreadable, dot, hide, propose
from app.assist.gemini import FreeGemini, Gemini, bare
from app.identity.oidc import Settings

KEY = "synthetic-key-for-this-test"
PICTURE = hide(dot(), "label", {"serial": {"value": "HIDDEN-1", "confidence": 0.9}})
FACTS = [
    {"id": "F1", "text": "Open: 4.", "source": "cases", "window": "w", "fresh": True}
]


def says(answer: object, finish: str = "STOP") -> httpx.Response:
    parts = [{"text": "hm", "thought": True}, {"text": json.dumps(answer)}]
    return httpx.Response(
        200,
        json={"candidates": [{"content": {"parts": parts}, "finishReason": finish}]},
    )


def connect(
    folder: Path,
    answer: httpx.Response | Exception,
    key: str | None = "\ufeff" + KEY + "\r\n",
) -> tuple[Gemini, list[httpx.Request]]:
    sent: list[httpx.Request] = []

    def reply(request: httpx.Request) -> httpx.Response:
        sent.append(request)
        if isinstance(answer, Exception):
            raise answer
        return answer

    file = folder / "key.txt"
    if key is not None:
        file.write_text(key, encoding="utf-8")
    return Gemini(FreeGemini(key_file=file), httpx.MockTransport(reply)), sent


def test_a_made_up_picture_goes_out_without_its_hidden_answer(tmp_path: Path) -> None:
    gemini, sent = connect(tmp_path, says({"serial": " SEEN-1 "}))
    found = propose(gemini, "label", PICTURE)
    assert (found["serial"].value, found["serial"].confidence) == ("SEEN-1", None)
    assert gemini.model == "gemini-3.5-flash-lite"
    (request,) = sent
    assert request.url.host == "generativelanguage.googleapis.com"
    assert request.headers["x-goog-api-key"] == KEY
    assert KEY not in str(request.url)
    picture = json.loads(request.content)["contents"][0]["parts"][0]["inlineData"]
    assert base64.b64decode(picture["data"]) == dot()
    assert b"HIDDEN" not in request.content and MARK not in bare(PICTURE)


@pytest.mark.parametrize(
    "content",
    [
        dot(),
        b"\xff\xd8\xff\xe0 a photo",
        hide(dot(), "meter", {"value": {"value": "1"}}),
    ],
)
def test_no_other_picture_is_ever_sent(tmp_path: Path, content: bytes) -> None:
    gemini, sent = connect(tmp_path, says({"serial": "SEEN-1"}))
    with pytest.raises(Unreadable):
        propose(gemini, "label", content)
    assert not sent and gemini.model == "stand-in"


def test_a_question_is_never_sent(tmp_path: Path) -> None:
    gemini, sent = connect(tmp_path, says({}))
    assert gemini.understand("Which bill needs a review?")
    assert not sent


@pytest.mark.parametrize(
    "answer",
    [
        httpx.Response(429, json={}),
        httpx.Response(302, headers={"location": "https://example.org"}),
        httpx.Response(200, content=b"no"),
        httpx.Response(200, json={"candidates": []}),
        httpx.Response(200, json=[]),
        says({"serial": "SEEN-1"}, "MAX_TOKENS"),
        says({"serial": "SEEN-1", "patient": "x"}),
        says(["SEEN-1"]),
        httpx.ReadTimeout("slow"),
        httpx.ConnectError("offline"),
    ],
)
def test_the_stand_in_answers_when_gemini_does_not(
    tmp_path: Path,
    answer: httpx.Response | Exception,
    caplog: pytest.LogCaptureFixture,
) -> None:
    gemini, sent = connect(tmp_path, answer)
    with caplog.at_level(logging.DEBUG):
        found = propose(gemini, "label", PICTURE)
    assert found["serial"].value == "HIDDEN-1" and gemini.model == "stand-in"
    assert len(sent) == 1
    assert KEY not in caplog.text and "HIDDEN" not in caplog.text


@pytest.mark.parametrize("key", [None, "", "two words", "k\u00e9y"])
def test_nothing_is_sent_without_a_key(tmp_path: Path, key: str | None) -> None:
    gemini, sent = connect(tmp_path, says({"serial": "SEEN-1"}), key)
    assert propose(gemini, "label", PICTURE)["serial"].value == "HIDDEN-1"
    assert not sent


def test_what_gemini_cannot_read_stays_unread(tmp_path: Path) -> None:
    gemini, _ = connect(tmp_path, says({"serial": None}))
    with pytest.raises(Unreadable):
        propose(gemini, "label", PICTURE)


def test_a_text_is_drafted_from_the_facts_and_checked(tmp_path: Path) -> None:
    facts = [Fact(**fact) for fact in FACTS]  # type: ignore[arg-type]
    line = {"text": "4 cases are open.", "facts": ["F1"], "hypothesis": False}
    gemini, sent = connect(tmp_path, says([line]))
    assert check(gemini.draft(FACTS), facts)[0].text == "4 cases are open."
    assert gemini.model == "gemini-3.5-flash-lite" and len(sent) == 1
    gemini, _ = connect(tmp_path, httpx.Response(503))
    assert check(gemini.draft(FACTS), facts)[0].text == "Open: 4."
    assert gemini.model == "stand-in"


def test_only_the_local_demonstration_can_use_it(tmp_path: Path) -> None:
    demo: dict[str, Any] = dict(
        origin="http://127.0.0.1:8765",
        issuer="http://127.0.0.1:8080/realms/di-care-demo",
        client_id="di-care-local",
        local_demo=True,
        assist="stand_in",
        assignments="database",
        free_gemini={"key_file": tmp_path / "key.txt"},
    )
    assert Settings(**demo).free_gemini
    real = dict(origin="https://a.example", issuer="https://b.example")
    for change in ({"assist": "off"}, {**real, "local_demo": False, "assist": "off"}):
        with pytest.raises(ValidationError, match="only for the local demonstration"):
            Settings(**{**demo, **change})
    with pytest.raises(ValidationError):
        FreeGemini(key_file=tmp_path, model="gemini-1/../other")
