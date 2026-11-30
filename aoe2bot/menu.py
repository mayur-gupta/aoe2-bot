"""The fixed menu of actions Claude chooses from when it plays.

Claude never sends raw key presses or clicks: it picks actions from this menu, and
commander.py turns each one into hotkeys and clicks. The game-specific names (which
units it can train, which buildings it can build) come from [claude.*] in config.toml,
together with the hotkeys that make them happen.
"""
from dataclasses import dataclass

from . import keys

FIELDS = ("name", "x", "y", "x2", "y2", "number")
MAX_TRAIN = 5    # units queued by one train action
MAX_GROUP = 9    # control groups are 1-9


@dataclass(frozen=True)
class Action:
    do: str
    name: str | None = None
    x: int | None = None
    y: int | None = None
    x2: int | None = None
    y2: int | None = None
    number: int | None = None

    def __str__(self) -> str:
        parts = [self.do]
        if self.name:
            parts.append(self.name)
        if self.x is not None and self.y is not None:
            parts.append(f"at ({self.x}, {self.y})")
        if self.x2 is not None and self.y2 is not None:
            parts.append(f"to ({self.x2}, {self.y2})")
        if self.number is not None:
            parts.append(f"x{self.number}" if self.do == "train" else str(self.number))
        return " ".join(parts)


@dataclass(frozen=True)
class Kind:
    needs: tuple[str, ...]           # fields that must be filled in
    help: str                        # what it does, as Claude is told
    areas: tuple[str, ...] = ()      # where its point(s) may be: "map" and/or "minimap"
    moves_view: bool = False


KINDS = {
    "select_idle_villager": Kind(
        (), "select the next idle villager", moves_view=True),
    "select_town_center": Kind(
        (), "select your Town Center", moves_view=True),
    "select_at": Kind(
        ("x", "y"), "left-click to select the unit or building at the point", ("map",)),
    "select_box": Kind(
        ("x", "y", "x2", "y2"), "drag a box from (x, y) to (x2, y2) to select your units in it",
        ("map",)),
    "select_group": Kind(
        ("number",), "select control group `number` (1-9)"),
    "make_group": Kind(
        ("number",), "save the current selection as control group `number` (1-9)"),
    "command_at": Kind(
        ("x", "y"),
        "right-click with the current selection. Villagers gather the resource there, build "
        "or repair the building there, or drop off at the drop site; military units attack "
        "the target or move there; a selected building sets its gather point there. Also "
        "works on the minimap, to send units to that part of the map",
        ("map", "minimap")),
    "build": Kind(
        ("name", "x", "y"),
        "with villagers selected, place building `name` centred on the point; they go and "
        "build it. Afterwards the bot presses Esc, which may clear the selection",
        ("map",)),
    "train": Kind(
        ("name",), "queue `number` (1-5, default 1) units of `name` at their building"),
    "research": Kind(
        ("name",), "research technology or age `name` at its building"),
    "look_at": Kind(
        ("x", "y"), "click the minimap at the point to move the view there", ("minimap",),
        moves_view=True),
    "wait": Kind(
        (), "do nothing this turn"),
}


@dataclass(frozen=True)
class Recipe:
    """How to make a unit or technology: select its building, then press its button."""
    select: str     # hotkey that selects the building (and moves the view to it); "" = use the selection
    key: str        # the unit's or technology's hotkey once the building is selected
    building: str   # shown to Claude, e.g. "Town Center"


@dataclass(frozen=True)
class Menu:
    train: dict[str, Recipe]
    research: dict[str, Recipe]
    build: dict[str, list[str]]   # building -> keys that open the build menu and pick it

    @classmethod
    def from_config(cls, claude_cfg: dict) -> "Menu":
        def recipes(table: str) -> dict[str, Recipe]:
            out = {}
            for name, entry in claude_cfg.get(table, {}).items():
                try:
                    out[name] = Recipe(entry["select"], entry["key"], entry["building"])
                except (KeyError, TypeError):
                    raise SystemExit(f"[claude.{table}] {name} in config.toml needs select, key "
                                     f"and building, e.g. {{ select = \"h\", key = \"q\", "
                                     f"building = \"Town Center\" }}") from None
            return out

        menu = cls(recipes("train"), recipes("research"),
                   {name: list(seq) for name, seq in claude_cfg.get("build", {}).items()})
        # Fail now on a typo in config.toml, not halfway through a game.
        hotkeys = [k for r in (*menu.train.values(), *menu.research.values())
                   for k in (r.select, r.key) if k]
        hotkeys += [k for seq in menu.build.values() for k in seq]
        for hotkey in hotkeys:
            try:
                keys.parse_chord(hotkey)
            except ValueError as e:
                raise SystemExit(f"[claude] in config.toml: {e}") from None
        return menu

    def names(self) -> list[str]:
        return sorted({*self.train, *self.research, *self.build})

    def moves_view(self, action: Action) -> bool:
        if action.do == "train":
            return bool(self.train[action.name].select)
        if action.do == "research":
            return bool(self.research[action.name].select)
        return KINDS[action.do].moves_view
