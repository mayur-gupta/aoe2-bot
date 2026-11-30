# aoe2-bot

Plays Age of Empires II by reading the screen and pressing keys and clicking. Two modes:

- `run`: simple rules for the opening economy (keeps villagers queued, builds houses before
  you're housed). Free and instant.
- `play`: Claude plays the whole game. Every turn it gets a screenshot and chooses actions from a
  fixed menu (select, gather, build, train, research, attack, move the view). Slower and paid
  per turn, but it adapts like a player. See [Claude plays](#claude-plays).

For single-player and vs-AI games only, not ranked multiplayer.

## Input: no hardware needed

`[input] backend` in `config.toml` picks how key presses and clicks are sent:

- `software` (default): a virtual keyboard and mouse made with Windows SendInput. Windows marks these
  events as injected; AoE2 DE accepts them in single-player.
- `pico`: a Raspberry Pi Pico acting as a real USB keyboard and mouse (`firmware/pico`).

## Setup

```powershell
python -m venv .venv
.venv\Scripts\pip install -r requirements.txt
winget install UB-Mannheim.TesseractOCR   # the OCR that reads the resource bar
```

In AoE2 DE:
- Run in **borderless window** (or windowed) on your **primary monitor**.
- Check Options > Hotkeys against `[hotkeys]` in `config.toml`.

## Run order

```powershell
.venv\Scripts\python -m aoe2bot test-input          # virtual keyboard/mouse reach Windows (no game needed)
.venv\Scripts\python -m aoe2bot calibrate           # in a match: drag boxes around the HUD numbers and TC
.venv\Scripts\python -m aoe2bot read-hud            # the numbers it reads should match the screen
.venv\Scripts\python -m aoe2bot test-input --game   # queues one villager; food should drop by 50
.venv\Scripts\python -m aoe2bot run --dry-run       # decides but sends nothing
.venv\Scripts\python -m aoe2bot run                 # plays
```

While running, **F12** pauses and resumes. The bot also stops sending input whenever the game isn't
the focused window. Ctrl+C in the terminal quits.

If `test-input` passes but `test-input --game` doesn't, check the hotkeys first. Also check that the
game isn't running as administrator: Windows silently drops input sent to it from a normal terminal.

## When numbers read wrong

`calibrate` reads its own screenshot back right away. A wrong value there means that box needs
redrawing, with a little space around the number. `read-hud` reports a number it can't trust as `?`
with a reason, never as a guess:

- **partly covered**: something was over the top bar when the screenshot was taken, such as a
  window, the terminal, or a tooltip under the mouse.
- **touches the box edge**: redraw that box a bit bigger.

`read-hud` saves the exact screenshot it used to `snapshots/hud/frame.png`. Re-read it with
`read-hud --image snapshots/hud/frame.png`.

## Claude plays

`play` sends a screenshot of the game to Claude each turn, along with the resources the OCR read,
the notes Claude left itself last turn, and what happened to its last actions. Claude answers with
up to 8 actions from a fixed menu, and the bot checks them and carries them out. It never sends
Claude's raw key presses: clicks must land on the map (or minimap), never on the top bar or panel.

Setup:

1. Create an API key in the Claude Console (platform.claude.com, under API keys) and set it in
   your own terminal: `setx ANTHROPIC_API_KEY "sk-ant-..."`, then open a new terminal.
2. `pip install -r requirements.txt` again (adds the `anthropic` package).
3. Check the hotkeys in `[claude.build]`, `[claude.train]` and `[claude.research]` in
   `config.toml` against Options > Hotkeys. Only the villager keys have been checked in a real
   game (`test-input --game`). The rest are guesses at the grid layout. A wrong one isn't
   dangerous, it just does nothing, and Claude notices that the resources didn't drop.
4. Optional: run `calibrate` again and mark the minimap when it asks. Without that, the bot assumes
   the minimap is the right fifth of the bottom panel.

Run order:

```powershell
.venv\Scripts\python -m aoe2bot ask --image snapshots\calibration_frame.png   # one paid turn on a saved screenshot
.venv\Scripts\python -m aoe2bot play --dry-run    # Claude decides every turn, nothing is sent (still paid)
.venv\Scripts\python -m aoe2bot play              # Claude plays
```

**Cost.** Every turn is one API request, and the bot prints its cost after each turn. A turn takes
several seconds, so a 20-minute game is roughly 150 turns. These are estimates (about 4,000 tokens
in and 700 out per turn); the printed figures are what counts:

| `[claude] model` | per turn | 20-minute game |
|---|---|---|
| `claude-opus-5-5` (default) | ~$0.03 | ~$4.50 |
| `claude-sonnet-5-5` | ~$0.015 | ~$2.25 |
| `claude-haiku-5-5` | ~$0.001 | ~$0.15 |

`play` stops when its running estimate reaches `max_dollars` (default $5), or the amount given with
`--budget`. Nothing is sent or billed while the game is paused (F12) or not focused.
`effort = "low"` keeps turns quick and cheap; `medium` or `high` think longer per turn.

**What to expect.** Claude acts every few seconds, not every fraction of a second, and its clicks
are less precise than a person's. It can manage an economy, age up and attack, which is enough
against the easier AIs, but don't expect it to beat a skilled player. Each run logs every turn
(what Claude saw, its notes, actions and outcomes) to `snapshots/play/<time>/turns.jsonl`. Add
`--save-frames` to keep the screenshots too.

## Tests

```powershell
.venv\Scripts\python -m pytest
```
