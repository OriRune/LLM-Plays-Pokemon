# LLM Plays Pokemon

Let an AI model play Pokémon FireRed on your own copy of the game, and watch it think.

The AI sees the screen, reads what the game shows, and chooses buttons to press, turn by turn. You watch in
your browser: the game, what the AI is thinking, its goals and its team. You can pause it, give it a hint,
take over the controls, or save and stop at any time and continue later, with the same AI or another one.

It works with an AI model running on your own computer (free and private) or a model online through your own
OpenRouter account (you pay for what it uses, with a spending limit you set).

> **This is an early release for Linux.** Windows and macOS are planned.

## What you need

- **Linux** with Python 3.12 or newer.
- **Your own copy of Pokémon FireRed** (US, version 1.0) as a `.gba` file. Nothing of the game is included here,
  and none will be: you must own the game. The app checks your file and makes its starting points from it.
- **An AI model**, one of:
  - a model program on your computer that speaks the usual OpenAI-style interface, such as
    [llama.cpp](https://github.com/ggml-org/llama.cpp)'s `llama-server`, [Ollama](https://ollama.com) or
    [LM Studio](https://lmstudio.ai). A model that can see pictures works best. A graphics card with about 12 GB of
    memory runs a useful model;
  - or an [OpenRouter](https://openrouter.ai) account and key.
- Some tools to build the game emulator ([mGBA](https://mgba.io)) once: on Ubuntu or Debian,

  ```
  sudo apt install git gcc make cmake python3-venv python3-dev
  ```

## Install

```
git clone https://github.com/OriRune/LLM-Plays-Pokemon-public.git
cd LLM-Plays-Pokemon-public
python3 -m venv .venv
.venv/bin/pip install -e .
tools/build_mgba.sh
```

`build_mgba.sh` downloads mGBA 0.10.5 from its official source and builds it with its Python bindings into
`build/` (about a minute). See `tools/setup_mgba.md` for what it does.

## Play

```
.venv/bin/python -m harness app
```

This opens the start page in your browser. It takes you through three steps:

1. **Your game**: choose your FireRed file.
2. **Your AI**: pick a model the app found on your computer, or enter an OpenRouter key. The app plays ten
   practice turns first, so you know whether the model can play and roughly how fast.
3. **Play**: how much help the AI gets, whether it has a personality, and (online) how much it may spend.

A model on your computer shows on the **Your AI** step only while its program's server is running:

- **llama.cpp**: `llama-server` offers just the one model you start it with, so start it first, with its
  picture file if the model can see pictures, and room for a whole turn:

  ```
  llama-server -m your-model.gguf --mmproj mmproj-your-model.gguf -c 32768 --port 8080
  ```

  The app looks on ports 8080 and 8081; for any other port, type its address under "My program is not listed".
- **LM Studio**: load a model with its context length set to 32768, then switch on the local server in the
  Developer tab (port 1234).
- **Ollama**: runs by itself once installed; every model you have downloaded shows. Models marked as running in
  the cloud are not on your computer.

Your games, settings and key are kept in `~/.local/share/llm-plays`. **My games** lists every game you have
played; continue any of them from its last save.

### How much help

- **Full help** (the default, recommended): what our long games use, and the most fun to watch. On top of what
  Some help gives, the AI gets a map of what it has seen, its own goals and a memory of what it learned, a pointer
  to the nearest place it has not looked at, and it can walk to a spot or a place by name and choose menu entries
  by name.
- **Some help**: the basics, to compare with full help. On top of the picture, the AI gets the words on screen,
  where it is, its team and its bag, what its last presses did, a notice when it seems to go in circles, and a
  notepad it writes itself.
- **On its own**: an experiment. The AI gets the game picture and nothing else (and a list of the buttons it
  pressed in its last few turns).

Help never tells the AI where to go or what the story wants: it only shows true things the game knows, and with
full help it does some of the walking when the AI asks. The experiment behind the project is how small a model can
be at each level of help.

What our tests show: Claude Haiku 5.5, a strong online model, played one game at each level (Nov 30, 2026). With
full help it won the first badge at turn 454 of 500; with some help it got its first Pokémon at turn 98 and had the
first rival battle at turn 105, then nothing more in 200 turns; on its own it never left the bedroom in 200 turns.
That is the only game we have run on its own. One game says little: the same model with the same help can do much
better or worse (in another test, Qwen3.6 35B online got its first Pokémon at turn 27, 42 or 176, depending only
on chance). Models on your own computer have done much less than large ones with the same help; with full help,
several (Gemma 4 12B, Qwen3.6 35B, Qwen 4 35B) reached Viridian City or further, and the largest have played long
games well past the first badge.

The **Play** step links to a page that says all this ("What the help does, and what our tests show"). While a
game is going, the Watch page's menu (≡) has a **Console** showing everything the AI was given each turn.

### Personality

On by default: the AI writes itself a character and comments on the game in its own voice. The Play step asks how
much it talks:

- **Off**: plays quietly, no personality.
- **Low**: speaks up at the big moments: a battle won or lost, a place it comes to for the first time, a badge, a new
  Pokémon on the team.
- **High** (the default): Low's moments, and also when a battle begins, when it talks to someone for the first time,
  finds an item, catches a Pokémon, or one of its team faints.
- **Always**: talks through nearly every move; only plain walking over ground it has walked before goes by without a
  word.

It is asked for a comment at those moments, never forced, so it can still stay quiet. In a settings file this is
`[character] monologue` (`low`, `high` or `always`; `moments`, the default there, is how the harness behaved before the
setting); Off is `character = false` under `[help]`.

## For the curious

Everything is logged: every prompt, every answer, every button press. `python -m harness ui runs` serves the
same viewer with a console of every turn; `python -m harness --help` lists the rest (running a game from a
settings file, comparing runs, replaying a game exactly).

## Licence

MIT, see `LICENSE`. `NOTICE` lists what this project builds on: the
[pret](https://github.com/pret/pokefirered) decompilation of FireRed (addresses and names of the game's data,
which is how the harness reads the game), mGBA, and the fonts.

Pokémon is a trademark of Nintendo, Creatures Inc. and GAME FREAK inc. This project is not affiliated with or
endorsed by them.
