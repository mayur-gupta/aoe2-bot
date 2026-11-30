"""Claude plays: each turn, a screenshot goes to Claude, which picks the next actions.

A turn is one request with no conversation history. It holds the screenshot, the
resources read by OCR, the notes Claude left itself last turn, and what happened to its
last actions. So every turn costs about the same, however long the game runs. Claude
answers in JSON that a schema pins down (see decision_schema). Its actions come from the
fixed menu in menu.py, and commander.py carries them out.

Needs an API key in ANTHROPIC_API_KEY. Each turn is billed; ClaudeBrain.spent adds up an
estimate so `play` can stop at a budget.
"""
import base64
import json
from dataclasses import dataclass

import cv2
import numpy as np

from .hud import RESOURCES, HudState
from .menu import FIELDS, KINDS, Action, Menu

MAX_IMAGE_EDGE = 1568   # bigger screenshots get shrunk by the API, which would throw off the coordinates
JPEG_QUALITY = 85
MAX_TOKENS = 16000
MAX_NOTES = 1500        # characters of notes carried from one turn to the next
HISTORY_TURNS = 3       # earlier turns' actions shown alongside the last one

# Dollars per million tokens: (input, output, cache read). Cache writes cost 1.25x input.
PRICES = {
    "claude-fable-5-2": (8.00, 40.00, 0.20),
    "claude-fable-5-1": (10.00, 50.00, 1.00),
    "claude-opus-5-5": (4.00, 20.00, 0.20),
    "claude-opus-5": (5.00, 25.00, 0.50),
    "claude-sonnet-5-5": (2.00, 10.00, 0.10),
    "claude-sonnet-5": (2.00, 10.00, 0.20),
    "claude-haiku-5-5": (0.10, 0.50, 0.01),
}
UNKNOWN_PRICE = PRICES["claude-fable-5-1"]  # a model not listed is costed high, so the budget errs safe

# Models where the API can re-run a declined turn on another model (server-side fallback).
FALLBACK_MODELS = {"claude-fable-5-2", "claude-fable-5-1", "claude-opus-5-5", "claude-opus-5",
                   "claude-sonnet-5-5"}
FALLBACK_BETA = "server-side-fallback-2026-07-01"

NO_KEY_HELP = """Claude needs an API key. Create one in the Claude Console (platform.claude.com,
under API keys), then set it in the terminal you run the bot from:
    $env:ANTHROPIC_API_KEY = "sk-ant-..."          (this terminal only)
    setx ANTHROPIC_API_KEY "sk-ant-..."            (every new terminal)"""

SYSTEM_PROMPT = """\
You are playing Age of Empires II: Definitive Edition against the computer. A bot carries out \
your decisions with the keyboard and mouse. Each turn you get a screenshot, the resources read \
from the top bar, the notes you left yourself last turn, and what happened to your last \
actions. You reply with what you see, updated notes, and the actions to run now.

The game keeps running while you think, and a turn takes several seconds. Play like someone who \
can only act every few seconds: queue several units at once, keep the Town Center busy, give \
groups lasting orders (gathering, attacking), and use your notes to keep track of your build \
order, where things are on the map and what to do next.

The screen
- Positions are pixels in the screenshot: x from the left edge, y from the top.
- Top bar: food, wood, gold, stone, population/limit, the current age and the game clock.
- Bottom panel: the selection's buttons on the left and its details in the middle (a working \
Town Center shows something like "Creating 40% Villager"). The minimap is in the bottom-right \
corner.
- Everything between the two is the map.

Actions (unused fields are null)
{actions}

Names for build: {build}
Names for train: {train}
Names for research: {research}

How actions run
- In the order you give them, at most {max_actions} a turn. The bot stops at the first action it \
can't run and tells you why next turn.
- Map positions refer to this screenshot. After an action that moves the view, map positions \
no longer match what you saw, so the bot refuses them until the next turn: put map actions \
first. Minimap positions stay valid.
- select actions replace the selection. command_at, build and make_group use whatever is \
selected, which carries over from earlier turns.
- Nothing confirms an order worked. Check the next screenshot and the resource changes: \
train and research do nothing without the resources or the building, and build does nothing \
on blocked ground.

Playing well
- Keep the Town Center making villagers. Build a house when 3 or fewer population is free.
- Early villagers take sheep and berries near the Town Center, then wood next to a lumber camp; \
later gold, stone and farms. Build drop sites (lumber camp, mill, mining camp) next to resources.
- Research Loom, advance to the Feudal Age at about 20 villagers, and keep advancing while \
building an army. Scout to find the enemy, defend your villagers, and win by destroying the \
enemy's army and buildings.
"""


def action_help(menu: Menu) -> str:
    lines = []
    for name, kind in KINDS.items():
        fields = ", ".join(kind.needs + (("number",) if name == "train" else ()))
        view = " (moves the view)" if kind.moves_view else ""
        if name in ("train", "research"):
            view = " (moves the view to the building, unless you're told to select it first)"
        lines.append(f"- {name}" + (f" [{fields}]" if fields else "") + f": {kind.help}{view}")
    return "\n".join(lines)


def recipe_list(recipes: dict) -> str:
    def where(r):
        return r.building if r.select else f"{r.building}, which you select first"
    return ", ".join(f"{name} ({where(r)})" for name, r in recipes.items()) or "(none)"


def system_prompt(menu: Menu, max_actions: int) -> str:
    return SYSTEM_PROMPT.format(
        actions=action_help(menu), max_actions=max_actions,
        build=", ".join(menu.build) or "(none)",
        train=recipe_list(menu.train), research=recipe_list(menu.research))


def decision_schema(menu: Menu) -> dict:
    """The JSON shape Claude must answer in. Structured outputs need every object closed
    (additionalProperties false) with all its properties required, so optional fields are
    nullable instead."""
    def nullable(schema):
        return {"anyOf": [schema, {"type": "null"}]}

    integer = nullable({"type": "integer"})
    action = {
        "type": "object",
        "properties": {
            "do": {"type": "string", "enum": list(KINDS)},
            "name": nullable({"type": "string", "enum": menu.names()}),
            **{f: integer for f in FIELDS if f != "name"},
        },
        "required": ["do", *FIELDS],
        "additionalProperties": False,
    }
    return {
        "type": "object",
        "properties": {
            "observation": {"type": "string"},
            "notes": {"type": "string"},
            "actions": {"type": "array", "items": action},
        },
        "required": ["observation", "notes", "actions"],
        "additionalProperties": False,
    }


class TurnFailed(Exception):
    """This turn produced no usable decision; the game loop can try again."""

    def __init__(self, reason: str, retry_after: float = 2.0):
        super().__init__(reason)
        self.retry_after = retry_after


@dataclass
class Decision:
    observation: str
    notes: str
    actions: list[Action]
    image_size: tuple[int, int]  # the screenshot size Claude's positions refer to
    cost: float                  # estimated dollars for this turn


@dataclass
class Turn:
    number: int
    actions: list[Action]
    outcomes: list[str]


def encode_frame(frame: np.ndarray, width: int) -> tuple[str, tuple[int, int]]:
    """JPEG (base64) of the frame scaled to `width` at most, and its size."""
    h, w = frame.shape[:2]
    scale = min(1.0, width / w, MAX_IMAGE_EDGE / max(w, h))
    size = (round(w * scale), round(h * scale))
    small = cv2.resize(frame, size, interpolation=cv2.INTER_AREA) if scale < 1 else frame
    ok, jpeg = cv2.imencode(".jpg", small, [cv2.IMWRITE_JPEG_QUALITY, JPEG_QUALITY])
    if not ok:
        raise RuntimeError("couldn't encode the screenshot")
    return base64.standard_b64encode(jpeg.tobytes()).decode(), size


def cost_of(usage, model: str) -> float:
    inp, out, cache_read = PRICES.get(model, UNKNOWN_PRICE)
    return ((usage.input_tokens or 0) * inp
            + (usage.cache_creation_input_tokens or 0) * inp * 1.25
            + (usage.cache_read_input_tokens or 0) * cache_read
            + (usage.output_tokens or 0) * out) / 1_000_000


def minutes(seconds: float) -> str:
    return f"{int(seconds // 60)}m{int(seconds % 60):02d}s"


def resources_line(hud: HudState, last: HudState | None) -> str:
    parts = []
    for name in RESOURCES:
        if name not in hud.raw:
            continue
        value = getattr(hud, name)
        before = getattr(last, name) if last else None
        change = f" ({value - before:+d})" if value is not None and before is not None and value != before else ""
        parts.append(f"{name} {'?' if value is None else value}{change}")
    if "pop" in hud.raw:
        pop = "?" if hud.pop is None else f"{hud.pop}/{hud.pop_cap}"
        parts.append(f"population {pop}")
    line = ", ".join(parts) or "(not read)"
    if hud.problems:
        line += ". ? means the reader couldn't read it; check the screenshot"
    return line


def turn_text(turn: int, elapsed: float, image_size: tuple[int, int], hud: HudState,
              last_hud: HudState | None, notes: str, history: list[Turn]) -> str:
    w, h = image_size
    lines = [f"Turn {turn}, {minutes(elapsed)} since the bot started. The screenshot is {w}x{h} pixels.",
             f"Resources: {resources_line(hud, last_hud)}.",
             f"Your notes: {notes or '(none yet: this is your first turn)'}"]
    if history:
        last = history[-1]
        lines.append("What happened to your last actions:")
        lines += [f"  {i}. {a}: {o}" for i, (a, o) in enumerate(zip(last.actions, last.outcomes), 1)]
        if not last.actions:
            lines.append("  (you chose none)")
        earlier = history[-HISTORY_TURNS:-1]
        if earlier:
            lines.append("Earlier turns:")
            lines += [f"  turn {t.number}: " + ("; ".join(
                f"{a} ({o.split(':')[0]})" for a, o in zip(t.actions, t.outcomes)) or "nothing")
                for t in earlier]
    lines.append("Choose this turn's actions.")
    return "\n".join(lines)


def read_decision(response, image_size: tuple[int, int], cost: float) -> Decision:
    if response.stop_reason == "refusal":
        details = getattr(response, "stop_details", None)
        category = getattr(details, "category", None) or "no reason given"
        raise TurnFailed(f"Claude declined this turn ({category})", 0)
    if response.stop_reason == "max_tokens":
        raise TurnFailed("Claude's reply was cut off (max_tokens)", 0)
    blocks = list(response.content)
    # If the API re-ran a declined turn on a fallback model, the answer follows the fallback block.
    start = max((i + 1 for i, b in enumerate(blocks) if b.type == "fallback"), default=0)
    text = next((b.text for b in blocks[start:] if b.type == "text"), None)
    if text is None:
        raise TurnFailed(f"Claude's reply had no text (stop reason {response.stop_reason})", 0)
    try:
        data = json.loads(text)
        actions = [Action(**{k: item.get(k) for k in ("do", *FIELDS)}) for item in data["actions"]]
        return Decision(str(data["observation"]), str(data["notes"]), actions, image_size, cost)
    except (json.JSONDecodeError, KeyError, TypeError, AttributeError) as e:
        raise TurnFailed(f"couldn't read Claude's reply ({e}): {text[:200]!r}", 0) from None


def make_client():
    import anthropic
    client = anthropic.Anthropic(timeout=90.0, max_retries=2)
    # The SDK finds a key, token or `ant auth login` profile on its own; with none of them,
    # stop here with setup help instead of failing on the first turn.
    if client.api_key is None and client.auth_token is None and client.credentials is None:
        raise SystemExit(NO_KEY_HELP)
    return client


class ClaudeBrain:
    def __init__(self, cfg: dict, menu: Menu, client=None):
        self.model = cfg["model"]
        self.effort = cfg["effort"]
        self.image_width = cfg["image_width"]
        self.max_actions = cfg["max_actions"]
        if not 320 <= self.image_width <= MAX_IMAGE_EDGE:
            raise SystemExit(f"[claude] image_width must be 320-{MAX_IMAGE_EDGE}")
        if self.model not in PRICES:
            print(f"  (no price list for {self.model}; costing it like the dearest model "
                  f"so the budget stays safe)")
        self.fallback = cfg.get("refusal_fallback", True) and self.model in FALLBACK_MODELS
        self.system = system_prompt(menu, self.max_actions)
        self.schema = decision_schema(menu)
        self.client = client if client is not None else make_client()

        self.turn = 0
        self.notes = ""
        self.history: list[Turn] = []
        self.last_hud: HudState | None = None
        self.spent = 0.0

    def decide(self, frame: np.ndarray, hud: HudState, elapsed: float) -> Decision:
        self.turn += 1
        image, size = encode_frame(frame, self.image_width)
        text = turn_text(self.turn, elapsed, size, hud, self.last_hud, self.notes, self.history)
        response = self._request([
            {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": image}},
            {"type": "text", "text": text},
        ])
        cost = cost_of(response.usage, response.model if response.model in PRICES else self.model)
        self.spent += cost
        return read_decision(response, size, cost)

    def record(self, decision: Decision, outcomes: list[str], hud: HudState) -> None:
        """Remember what happened, for the next turn's request."""
        self.notes = decision.notes.strip()[:MAX_NOTES]
        self.history = (self.history + [Turn(self.turn, decision.actions, outcomes)])[-HISTORY_TURNS:]
        self.last_hud = hud

    def _request(self, content: list[dict]):
        import anthropic
        params = dict(
            model=self.model,
            max_tokens=MAX_TOKENS,
            # The system prompt is the same every turn; caching it makes repeats cheaper
            # once it's long enough for the model's cache minimum.
            system=[{"type": "text", "text": self.system, "cache_control": {"type": "ephemeral"}}],
            messages=[{"role": "user", "content": content}],
            output_config={"effort": self.effort,
                           "format": {"type": "json_schema", "schema": self.schema}},
        )
        try:
            if self.fallback:
                return self.client.beta.messages.create(
                    betas=[FALLBACK_BETA], fallbacks="default", **params)
            return self.client.messages.create(**params)
        except (anthropic.AuthenticationError, anthropic.CredentialsError):
            raise SystemExit(NO_KEY_HELP) from None
        except anthropic.PermissionDeniedError as e:
            raise SystemExit(f"The API key can't use {self.model}: {e.message}") from None
        except anthropic.NotFoundError:
            raise SystemExit(f"Model {self.model!r} wasn't found; check [claude] model in "
                             f"config.toml") from None
        except anthropic.BadRequestError as e:
            raise SystemExit(f"Claude rejected the request: {e.message}") from None
        except anthropic.RateLimitError as e:
            retry = e.response.headers.get("retry-after")
            raise TurnFailed("rate limited", float(retry) if retry else 15.0) from None
        except anthropic.APIStatusError as e:
            raise TurnFailed(f"API error {e.status_code}: {e.message}", 5.0) from None
        except anthropic.APIConnectionError:
            raise TurnFailed("couldn't reach the API (network or timeout)", 5.0) from None
