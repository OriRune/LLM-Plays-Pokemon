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

- **Full help** (the default): the AI is told what the game knows (where it is, its team, what is on screen as
  text, a map of what it has explored) and can walk to a place by name.
- **Some help**: the text on screen, the basic facts and a notepad; it walks step by step.
- **On its own**: only the picture, like a person playing.

Small models need full help to get anywhere. In our own tests with full help, a 35B model running on one
graphics card crossed Mt. Moon and won the Cascade Badge (from a save past the first gym), and strong online
models went much further.

### Personality

On by default: the AI writes itself a character and comments on the game in its own voice. Turn it off on the
Play step for plain play.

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
