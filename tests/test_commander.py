import pytest

from aoe2bot.commander import Commander, Layout
from aoe2bot.config import load_config
from aoe2bot.controls import Paused
from aoe2bot.menu import Action, Menu

CALIBRATION = {
    "regions": {"food": [0.0, 0.0, 0.05, 0.03], "pop": [0.3, 0.0, 0.05, 0.03]},
    "tc": [0.45, 0.42, 0.1, 0.12],
    "panel": [0.0, 0.8, 1.0, 0.2],
}
IMAGE = (1000, 500)            # the screenshot size Claude saw
CLIENT = (100, 50, 2000, 1000)  # where the game sits on screen: twice the screenshot size
CFG = load_config()
MENU = Menu.from_config(CFG["claude"])


class FakeController:
    def __init__(self, pause_after: int | None = None):
        self.calls = []
        self.pause_after = pause_after

    def _record(self, *call):
        if self.pause_after is not None and len(self.calls) >= self.pause_after:
            raise Paused("paused with F12")
        self.calls.append(call)

    def tap(self, hotkey):
        self._record("tap", hotkey)

    def click(self, x, y, button="left"):
        self._record("click", x, y, button)

    def drag(self, x1, y1, x2, y2, button="left"):
        self._record("drag", x1, y1, x2, y2)

    def release_all(self):
        self.calls.append(("release_all",))


def commander(controls=None):
    return Commander(controls, CFG["hotkeys"], MENU, Layout(CALIBRATION), lambda: CLIENT)


def test_positions_map_from_the_screenshot_to_the_screen():
    c = FakeController()
    outcomes = commander(c).run([Action("command_at", x=500, y=250)], IMAGE)
    assert outcomes == ["done"]
    assert c.calls == [("click", 100 + 1000, 50 + 500, "right")]


def test_build_opens_the_menu_places_and_cancels():
    c = FakeController()
    commander(c).run([Action("build", name="house", x=400, y=200)], IMAGE)
    keys = [call[1] for call in c.calls if call[0] == "tap"]
    assert keys == [*CFG["claude"]["build"]["house"], CFG["hotkeys"]["cancel"]]
    assert ("click", 100 + 800, 50 + 400, "left") in c.calls


def test_train_selects_the_building_then_presses_the_key_per_unit():
    c = FakeController()
    commander(c).run([Action("train", name="villager", number=3)], IMAGE)
    recipe = MENU.train["villager"]
    assert c.calls == [("tap", recipe.select)] + [("tap", recipe.key)] * 3


def test_map_positions_are_refused_after_the_view_moves():
    c = FakeController()
    outcomes = commander(c).run([
        Action("command_at", x=500, y=250),               # fine: before the view moves
        Action("train", name="villager", number=1),       # H moves the view to the TC
        Action("look_at", x=950, y=470),                  # the minimap doesn't move: fine
        Action("select_at", x=500, y=250),                # refused: the view moved
        Action("command_at", x=600, y=250),               # never reached
    ], IMAGE)
    assert outcomes[:3] == ["done", "done", "done"]
    assert outcomes[3].startswith("skipped:") and "moved the view" in outcomes[3]
    assert outcomes[4] == "not run"
    assert not any(call == ("click", 100 + 1000, 50 + 500, "left") for call in c.calls)


@pytest.mark.parametrize("action, reason", [
    (Action("command_at", x=500, y=5), "top bar"),
    (Action("select_at", x=500, y=450), "bottom panel"),
    (Action("look_at", x=500, y=250), "not the minimap"),
    (Action("select_at", x=2, y=250), "screen edge"),
    (Action("build", name="castle", x=500, y=250), "can't build 'castle'"),
    (Action("build", name="house"), "needs x and y"),
    (Action("select_group", number=12), "1-9"),
    (Action("train", name="villager", number=40), "1-5"),
])
def test_bad_actions_are_refused_and_stop_the_turn(action, reason):
    c = FakeController()
    outcomes = commander(c).run([action, Action("train", name="villager")], IMAGE)
    assert outcomes[0].startswith("skipped:") and reason in outcomes[0]
    assert outcomes[1] == "not run"
    assert c.calls == []


def test_select_box_drags_between_the_corners():
    c = FakeController()
    commander(c).run([Action("select_box", x=100, y=100, x2=300, y2=200)], IMAGE)
    assert c.calls == [("drag", 300, 250, 700, 450)]


def test_groups_use_number_keys():
    c = FakeController()
    commander(c).run([Action("make_group", number=2), Action("select_group", number=2)], IMAGE)
    assert c.calls == [("tap", "ctrl+2"), ("tap", "2")]


def test_a_pause_interrupts_the_rest_of_the_turn():
    c = FakeController(pause_after=1)
    outcomes = commander(c).run([Action("make_group", number=1), Action("select_group", number=1),
                                 Action("wait")], IMAGE)
    assert outcomes[0] == "done"
    assert outcomes[1].startswith("interrupted")
    assert outcomes[2] == "not run"
    assert c.calls[-1] == ("release_all",)


def test_actions_over_the_limit_are_not_run():
    c = FakeController()
    outcomes = commander(c).run([Action("wait")] * 3, IMAGE, limit=2)
    assert outcomes[:2] == ["done", "done"]
    assert "over the limit" in outcomes[2]


def test_dry_run_describes_without_sending():
    outcomes = commander(None).run([Action("command_at", x=500, y=250)], IMAGE)
    assert outcomes == ["dry run: right-click (1100, 550)"]


def test_calibrated_minimap_box_wins_over_the_guess():
    layout = Layout({**CALIBRATION, "minimap": [0.1, 0.85, 0.1, 0.1]})
    assert layout.area(0.15, 0.9) == "minimap"
    assert layout.area(0.9, 0.9) == "bottom panel"
    assert Layout(CALIBRATION).area(0.9, 0.9) == "minimap"
