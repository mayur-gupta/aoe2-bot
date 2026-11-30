from aoe2bot.brain import Brain, BuildHouse, QueueVillager
from aoe2bot.hud import HudState

ECONOMY = {"villager_train_time": 25, "villagers_queued_ahead": 1,
           "house_margin": 2, "house_timeout": 45}


def make_brain():
    return Brain(ECONOMY, game_speed=1.0)  # 1.0 so times read as game seconds


def hud(food=500, wood=500, pop=10, cap=20):
    return HudState(food=food, wood=wood, pop=pop, pop_cap=cap)


def test_keeps_one_villager_queued_ahead():
    brain = make_brain()
    assert brain.step(hud(), now=0) == [QueueVillager(), QueueVillager()]  # one training, one waiting
    assert brain.step(hud(), now=10) == []
    assert brain.step(hud(), now=24) == []
    assert brain.step(hud(), now=25) == [QueueVillager()]


def test_refills_the_queue_after_running_dry():
    brain = make_brain()
    brain.step(hud(), now=0)
    assert brain.step(hud(), now=500) == [QueueVillager(), QueueVillager()]


def test_no_villagers_without_food_or_when_housed():
    brain = make_brain()
    assert QueueVillager() not in brain.step(hud(food=49), now=0)
    assert QueueVillager() not in brain.step(hud(pop=20, cap=20), now=0)


def test_only_queues_what_it_can_afford():
    assert make_brain().step(hud(food=60), now=0) == [QueueVillager()]


def test_unreadable_food_still_queues():
    assert QueueVillager() in make_brain().step(hud(food=None), now=0)


def test_builds_a_house_when_close_to_the_cap():
    brain = make_brain()
    assert BuildHouse(0) not in brain.step(hud(pop=17, cap=20), now=0)
    assert BuildHouse(0) in brain.step(hud(pop=18, cap=20), now=1)


def test_no_house_without_wood_or_at_max_pop():
    assert not any(isinstance(a, BuildHouse) for a in make_brain().step(hud(wood=24, pop=19), now=0))
    assert not any(isinstance(a, BuildHouse) for a in make_brain().step(hud(pop=199, cap=200), now=0))


def test_waits_for_the_house_then_retries_after_timeout():
    brain = make_brain()
    assert BuildHouse(0) in brain.step(hud(pop=19, cap=20), now=0)
    assert not any(isinstance(a, BuildHouse) for a in brain.step(hud(pop=19, cap=20), now=30))
    assert BuildHouse(1) in brain.step(hud(pop=19, cap=20), now=46)


def test_finished_house_clears_the_order():
    brain = make_brain()
    brain.step(hud(pop=19, cap=20), now=0)
    assert not any(isinstance(a, BuildHouse) for a in brain.step(hud(pop=19, cap=25), now=20))
    assert BuildHouse(1) in brain.step(hud(pop=23, cap=25), now=21)


def test_unknown_population_never_builds_houses():
    brain = make_brain()
    actions = brain.step(HudState(food=500, wood=500), now=0)
    assert not any(isinstance(a, BuildHouse) for a in actions)


def test_rollback_undoes_a_skipped_action():
    brain = make_brain()
    actions = brain.step(hud(pop=19, cap=20), now=0)
    for action in actions:
        brain.rollback(action)
    assert brain.step(hud(pop=19, cap=20), now=1) == actions
