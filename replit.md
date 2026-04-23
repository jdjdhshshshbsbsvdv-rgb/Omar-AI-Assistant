# Omar — Moroccan AI in your terminal

A Python CLI chat app powered by Gemini's web API (cookie auth, no API key).

## Run

The `Omar` workflow runs `python omar.py`. On first launch it asks for your Gemini cookies (`__Secure-1PSID` and `__Secure-1PSIDTS`) — copy them from `gemini.google.com` (DevTools → Application → Cookies). They are saved to `~/.omar/config.json`.

## Features

- **Personality** — Omar from Casablanca: warm, witty, mixes English with light Moroccan Darija and occasional French.
- **Memory** — persistent profile + freeform facts in `~/.omar/memory.json`. The conversation itself is also persisted via Gemini chat metadata in `~/.omar/chat.json`, so it survives restarts.
- **No hallucinations about the user** — the system primer instructs Omar to never invent user facts; it only states what's in saved memory or the current chat, and asks if it doesn't know.
- **Multimodal files** — attach images, audio, PDFs, text, etc. inline with `@path/to/file` or `/file <path>`.
- **Image generation** — `/image <prompt>` saves output to `~/.omar/images/`.
- **Models** — `/models` and `/model <name>` (default: `best` = Gemini Advanced Pro / 3.x).

## Commands

`/help /exit /reset /model /models /image /file /remember /forget /memory /cookies`

## Stack

- Python 3.11
- `gemini-webapi` — unofficial Gemini Web client (cookie auth)
- `rich` + `prompt-toolkit` — terminal UI
- Single file: `omar.py`
