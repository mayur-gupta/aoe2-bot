import base64
import json
from types import SimpleNamespace

import cv2
import numpy as np
import pytest

from aoe2bot.config import load_config
from aoe2bot.hud import HudState
from aoe2bot.menu import KINDS, Action, Menu
from aoe2bot.vision import (FALLBACK_BETA, ClaudeBrain, TurnFailed, cost_of, decision_schema,
                            encode_frame, read_decision)

CFG = load_config()
MENU = Menu.from_config(CFG["claude"])
FRAME = np.zeros((1054, 1777, 3), np.uint8)


def usage(inp=4000, out=800, write=0, read=0):
    return SimpleNamespace(input_tokens=inp, output_tokens=out,
                           cache_creation_input_tokens=write, cache_read_input_tokens=read)


def reply(data=None, stop="end_turn", blocks=None, model="claude-opus-5-5"):
    if blocks is None:
        blocks = [SimpleNamespace(type="thinking", thinking=""),
                  SimpleNamespace(type="text", text=json.dumps(data))]
    return SimpleNamespace(content=blocks, stop_reason=stop, stop_details=None,
                           usage=usage(), model=model)


DECISION = {
    "observation": "Town Center idle, 3 villagers idle near it.",
    "notes": "Sheep north of TC. Next: house, then lumber camp.",
    "actions": [
        {"do": "train", "name": "villager", "x": None, "y": None, "x2": None, "y2": None,
         "number": 2},
        {"do": "command_at", "name": None, "x": 640, "y": 300, "x2": None, "y2": None,
         "number": None},
    ],
}


class FakeMessages:
    def __init__(self, response):
        self.response = response
        self.calls = []

    def create(self, **kwargs):
        self.calls.append(kwargs)
        return self.response


class FakeClient:
    def __init__(self, response):
        self.messages = FakeMessages(response)
        self.beta = SimpleNamespace(messages=FakeMessages(response))


def walk(schema):
    yield schema
    for value in schema.values():
        if isinstance(value, dict):
            yield from walk(value)
        elif isinstance(value, list):
            for item in value:
                if isinstance(item, dict):
                    yield from walk(item)


def test_schema_is_strict_everywhere():
    # Structured outputs reject an object that isn't closed or has optional properties.
    objects = [s for s in walk(decision_schema(MENU)) if s.get("type") == "object"]
    assert len(objects) == 2
    for obj in objects:
        assert obj["additionalProperties"] is False
        assert set(obj["required"]) == set(obj["properties"])


def test_schema_offers_every_action_and_name():
    action = decision_schema(MENU)["properties"]["actions"]["items"]["properties"]
    assert action["do"]["enum"] == list(KINDS)
    names = action["name"]["anyOf"][0]["enum"]
    assert {"house", "villager", "feudal_age"} <= set(names)


def test_screenshot_is_scaled_to_the_configured_width():
    data, size = encode_frame(FRAME, 1280)
    assert size == (1280, 759)
    img = cv2.imdecode(np.frombuffer(base64.b64decode(data), np.uint8), cv2.IMREAD_COLOR)
    assert img.shape[:2] == (759, 1280)


def test_cost_uses_the_models_prices():
    # Opus 5.5: $4 in, $20 out, $0.20 cache reads, cache writes 1.25x input.
    assert cost_of(usage(1_000_000, 0), "claude-opus-5-5") == pytest.approx(4.0)
    assert cost_of(usage(0, 1_000_000), "claude-opus-5-5") == pytest.approx(20.0)
    assert cost_of(usage(0, 0, write=1_000_000), "claude-opus-5-5") == pytest.approx(5.0)
    assert cost_of(usage(0, 0, read=1_000_000), "claude-opus-5-5") == pytest.approx(0.2)
    # An unknown model is costed like the dearest, so the budget errs safe.
    assert cost_of(usage(1_000_000, 0), "mystery") >= 8.0


def test_reads_the_decision():
    d = read_decision(reply(DECISION), (1280, 759), 0.03)
    assert d.notes.startswith("Sheep")
    assert d.actions == [Action("train", name="villager", number=2),
                         Action("command_at", x=640, y=300)]


def test_answer_after_a_fallback_is_the_one_used():
    blocks = [SimpleNamespace(type="text", text='{"obs'),  # cut off when the first model declined
              SimpleNamespace(type="fallback"),
              SimpleNamespace(type="text", text=json.dumps(DECISION))]
    assert len(read_decision(reply(blocks=blocks), (1280, 759), 0).actions) == 2


@pytest.mark.parametrize("response, reason", [
    (reply(DECISION, stop="refusal"), "declined"),
    (reply(DECISION, stop="max_tokens"), "cut off"),
    (reply(blocks=[SimpleNamespace(type="text", text="not json")]), "couldn't read"),
    (reply(blocks=[]), "no text"),
])
def test_unusable_replies_fail_the_turn(response, reason):
    with pytest.raises(TurnFailed, match=reason):
        read_decision(response, (1280, 759), 0)


def test_request_carries_screenshot_schema_and_effort():
    client = FakeClient(reply(DECISION))
    brain = ClaudeBrain(CFG["claude"], MENU, client=client)
    hud = HudState(food=200, wood=200, gold=100, stone=200, pop=4, pop_cap=5,
                   raw={"food": "200", "wood": "200", "pop": "4/5"})
    brain.decide(FRAME, hud, elapsed=0)

    calls = client.beta.messages.calls if brain.fallback else client.messages.calls
    assert len(calls) == 1
    req = calls[0]
    assert req["model"] == CFG["claude"]["model"]
    assert req["output_config"]["effort"] == CFG["claude"]["effort"]
    assert req["output_config"]["format"]["type"] == "json_schema"
    assert req["system"][0]["cache_control"] == {"type": "ephemeral"}
    image, text = req["messages"][0]["content"]
    assert image["source"]["media_type"] == "image/jpeg"
    assert "1280x759" in text["text"] and "food 200" in text["text"]
    if brain.fallback:
        assert req["betas"] == [FALLBACK_BETA] and req["fallbacks"] == "default"
    assert brain.spent > 0


def test_next_turn_sees_notes_outcomes_and_resource_changes():
    client = FakeClient(reply(DECISION))
    brain = ClaudeBrain({**CFG["claude"], "refusal_fallback": False}, MENU, client=client)
    first = HudState(food=200, raw={"food": "200"})
    decision = brain.decide(FRAME, first, elapsed=0)
    brain.record(decision, ["done", "skipped: (640, 300) is on the top bar, not the map"], first)

    brain.decide(FRAME, HudState(food=100, raw={"food": "100"}), elapsed=75)
    text = client.messages.calls[-1]["messages"][0]["content"][1]["text"]
    assert "Turn 2, 1m15s" in text
    assert "food 100 (-100)" in text
    assert "Sheep north of TC" in text
    assert "1. train villager x2: done" in text
    assert "2. command_at at (640, 300): skipped" in text
