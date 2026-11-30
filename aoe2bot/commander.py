"""Carrying out the actions Claude picked, as hotkeys and clicks.

Claude gives positions in the screenshot it saw. Before anything is pressed, each action
is checked: its fields are filled in, its names are in the menu, and its points land
where they should (map clicks on the map, never on the top bar or the bottom panel).

Actions run in order, and the turn stops at the first one that can't run. That keeps a
later order from going to the wrong units: if "select these villagers" is refused,
"build a house" must not run with whatever happens to be selected.
"""
from collections.abc import Callable

from .controls import Controller, Paused
from .menu import KINDS, MAX_GROUP, MAX_TRAIN, Action, Menu

EDGE = 0.01          # keep clicks this share of the window away from its edges: AoE2 scrolls when the pointer touches one
TOP_MARGIN = 0.01    # extra room below the resource numbers, for the rest of the top bar
MINIMAP_GUESS = 0.8  # with no calibrated minimap box, take the panel's right fifth


class Layout:
    """Where the map, top bar and minimap are, as fractions of the game area."""

    def __init__(self, calibration: dict):
        self.map_top = max(y + h for _, y, _, h in calibration["regions"].values()) + TOP_MARGIN
        self.map_bottom = calibration["panel"][1]
        self.minimap = calibration.get("minimap") or [
            MINIMAP_GUESS, self.map_bottom, 1 - MINIMAP_GUESS, 1 - self.map_bottom]

    def area(self, fx: float, fy: float) -> str:
        if not (0 <= fx <= 1 and 0 <= fy <= 1):
            return "outside the screenshot"
        mx, my, mw, mh = self.minimap
        if mx <= fx <= mx + mw and my <= fy <= my + mh:
            return "minimap"
        if fy < self.map_top:
            return "top bar"
        if fy >= self.map_bottom:
            return "bottom panel"
        if fx < EDGE or fx > 1 - EDGE:
            return "screen edge"
        return "map"


class Commander:
    def __init__(self, controls: Controller | None, hotkeys: dict, menu: Menu, layout: Layout,
                 client_rect: Callable[[], tuple[int, int, int, int]]):
        """controls=None is a dry run: actions are checked and described, nothing is sent.
        client_rect gives the game area on screen (left, top, width, height)."""
        self.c = controls
        self.hk = hotkeys
        self.menu = menu
        self.layout = layout
        self.client_rect = client_rect

    def run(self, actions: list[Action], image_size: tuple[int, int],
            limit: int | None = None) -> list[str]:
        """Run the actions in order. Returns one outcome per action."""
        outcomes = []
        view_moved = False
        for action in actions[:limit]:
            problem = self.problem(action, image_size, view_moved)
            if problem:
                outcomes.append(f"skipped: {problem}")
                break
            steps = self.steps(action, image_size)
            if self.c is None:
                outcomes.append("dry run: " + (", ".join(describe(s) for s in steps) or "nothing"))
            else:
                try:
                    for step in steps:
                        getattr(self.c, step[0])(*step[1:])
                except Paused as reason:
                    self.c.release_all()
                    outcomes.append(f"interrupted: {reason}")
                    break
                outcomes.append("done")
            view_moved = view_moved or self.menu.moves_view(action)
        if limit is not None and len(actions) > limit and len(outcomes) == limit:
            outcomes += [f"not run: over the limit of {limit} actions a turn"] * (len(actions) - limit)
        return outcomes + ["not run"] * (len(actions) - len(outcomes))

    def problem(self, action: Action, image_size: tuple[int, int], view_moved: bool) -> str | None:
        """Why this action can't run, or None."""
        kind = KINDS.get(action.do)
        if kind is None:
            return f"unknown action {action.do!r}"
        missing = [f for f in kind.needs if getattr(action, f) is None]
        if missing:
            return f"{action.do} needs {' and '.join(missing)}"

        table = {"build": self.menu.build, "train": self.menu.train,
                 "research": self.menu.research}.get(action.do)
        if table is not None and action.name not in table:
            return f"can't {action.do} {action.name!r}; the choices are {', '.join(sorted(table))}"
        if action.do in ("select_group", "make_group") and not 1 <= action.number <= MAX_GROUP:
            return f"control groups are 1-{MAX_GROUP}, not {action.number}"
        if action.do == "train" and action.number is not None and not 1 <= action.number <= MAX_TRAIN:
            return f"train queues 1-{MAX_TRAIN} units at a time, not {action.number}"

        width, height = image_size
        for x, y in self._points(action):
            area = self.layout.area(x / width, y / height)
            if area not in kind.areas:
                return f"({x}, {y}) is on the {area}, not the {' or '.join(kind.areas)}"
            if area == "map" and view_moved:
                return (f"an earlier action this turn moved the view, so ({x}, {y}) no longer "
                        f"points at what you saw. Put map actions before ones that move the view")
        return None

    def steps(self, action: Action, image_size: tuple[int, int]) -> list[tuple]:
        """The key presses and clicks for one checked action, as (controller method, *args)."""
        hk = self.hk
        do = action.do
        if do == "select_idle_villager":
            return [("tap", hk["idle_villager"])]
        if do == "select_town_center":
            return [("tap", hk["select_tc"])]
        if do == "select_group":
            return [("tap", str(action.number))]
        if do == "make_group":
            return [("tap", f"ctrl+{action.number}")]
        if do in ("train", "research"):
            recipe = (self.menu.train if do == "train" else self.menu.research)[action.name]
            presses = (action.number or 1) if do == "train" else 1
            return [("tap", recipe.select)] * bool(recipe.select) + [("tap", recipe.key)] * presses
        if do == "wait":
            return []

        points = [self._to_screen(x, y, image_size) for x, y in self._points(action)]
        if do == "select_at" or do == "look_at":
            return [("click", *points[0], "left")]
        if do == "command_at":
            return [("click", *points[0], "right")]
        if do == "select_box":
            return [("drag", *points[0], *points[1])]
        if do == "build":
            # A blocked spot leaves the blueprint on the pointer; Esc drops it either way.
            return ([("tap", k) for k in self.menu.build[action.name]]
                    + [("click", *points[0], "left"), ("tap", hk["cancel"])])
        raise ValueError(f"no steps for {do!r}")

    @staticmethod
    def _points(action: Action) -> list[tuple[int, int]]:
        points = []
        if action.x is not None and action.y is not None:
            points.append((action.x, action.y))
        if action.x2 is not None and action.y2 is not None and action.do == "select_box":
            points.append((action.x2, action.y2))
        return points if KINDS[action.do].areas else []

    def _to_screen(self, x: int, y: int, image_size: tuple[int, int]) -> tuple[int, int]:
        left, top, width, height = self.client_rect()
        return left + round(x / image_size[0] * width), top + round(y / image_size[1] * height)


def describe(step: tuple) -> str:
    method, *args = step
    if method == "tap":
        return f"press {args[0]}"
    if method == "click":
        return f"{args[2]}-click ({args[0]}, {args[1]})"
    return f"drag ({args[0]}, {args[1]}) to ({args[2]}, {args[3]})"
