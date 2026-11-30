"""Decisions: given what's on the HUD right now, what should we do?

Milestone 1 rules ("never idle, never housed"):
  * keep the Town Center queue topped up with villagers
  * start a house before the population cap is reached

The brain only decides; the Executor turns decisions into key presses and clicks.
That split keeps the rules easy to unit-test without a game running.
"""
from dataclasses import dataclass

from .hud import HudState

VILLAGER_FOOD = 50
HOUSE_WOOD = 25
MAX_POP = 200


@dataclass(frozen=True)
class QueueVillager:
    def __str__(self):
        return "queue villager"


@dataclass(frozen=True)
class BuildHouse:
    spot: int  # index of the first candidate spot to try

    def __str__(self):
        return f"build house (from spot {self.spot})"


class Brain:
    def __init__(self, economy: dict, game_speed: float):
        # Convert game seconds into real seconds, since the bot's clock is real time.
        self.train_time = economy["villager_train_time"] / game_speed
        self.queued_ahead = economy["villagers_queued_ahead"]
        self.house_margin = economy["house_margin"]
        self.house_timeout = economy["house_timeout"] / game_speed

        self.queue_done_at = 0.0          # estimate of when the TC queue runs dry
        self.house_ordered_at: float | None = None
        self.cap_when_ordered: int | None = None
        self.next_spot = 0

    def step(self, hud: HudState, now: float) -> list:
        actions = []
        known_pop = hud.pop is not None and hud.pop_cap is not None

        # Houses
        if known_pop:
            if self.house_ordered_at is not None:
                if hud.pop_cap > self.cap_when_ordered:
                    self.house_ordered_at = None   # the house finished
                elif now - self.house_ordered_at > self.house_timeout:
                    self.house_ordered_at = None   # it never got placed or built; try again
            free = hud.pop_cap - hud.pop
            if (self.house_ordered_at is None and hud.pop_cap < MAX_POP
                    and free <= self.house_margin
                    and (hud.wood is None or hud.wood >= HOUSE_WOOD)):
                actions.append(BuildHouse(self.next_spot))
                self.next_spot += 1
                self.house_ordered_at = now
                self.cap_when_ordered = hud.pop_cap

        # Villagers: top the queue up until more than `queued_ahead` villagers' worth of
        # training time is waiting, so the TC always has the next one ready.
        housed = known_pop and hud.pop >= hud.pop_cap
        food = hud.food
        while (not housed
               and max(self.queue_done_at - now, 0.0) <= self.train_time * self.queued_ahead
               and (food is None or food >= VILLAGER_FOOD)):
            actions.append(QueueVillager())
            self.queue_done_at = max(self.queue_done_at, now) + self.train_time
            if food is not None:
                food -= VILLAGER_FOOD

        return actions

    def rollback(self, action) -> None:
        """Forget an action that was decided but never carried out (e.g. the user paused)."""
        if isinstance(action, QueueVillager):
            self.queue_done_at -= self.train_time
        elif isinstance(action, BuildHouse):
            self.house_ordered_at = None
            self.next_spot = action.spot
