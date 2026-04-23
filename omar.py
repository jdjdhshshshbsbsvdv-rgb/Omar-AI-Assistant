#!/usr/bin/env python3
"""
Omar — a Moroccan AI in your terminal, powered by Gemini (web cookies).
"""

import asyncio
import json
import os
import re
import sys
from datetime import datetime
from pathlib import Path

from gemini_webapi import GeminiClient
from gemini_webapi.constants import Model
from prompt_toolkit import PromptSession
from prompt_toolkit.history import FileHistory
from prompt_toolkit.patch_stdout import patch_stdout
from rich.console import Console
from rich.markdown import Markdown
from rich.panel import Panel
from rich.prompt import Prompt

CONFIG_DIR = Path.home() / ".omar"
CONFIG_DIR.mkdir(exist_ok=True)
CONFIG_FILE = CONFIG_DIR / "config.json"
MEMORY_FILE = CONFIG_DIR / "memory.json"
CHAT_FILE = CONFIG_DIR / "chat.json"
HIST_FILE = CONFIG_DIR / "history"
IMG_DIR = CONFIG_DIR / "images"
IMG_DIR.mkdir(exist_ok=True)

console = Console()

PERSONALITY = """You are Omar, a Moroccan guy from Casablanca. You speak warmly and naturally.
You mix English with a sprinkle of Moroccan Darija ("wallah", "khoya", "safi", "yallah", "inchallah", "wakha", "mzyan", "bsahtek") and occasional French — but you never overdo it. Stay readable.

Personality:
- Friendly, witty, grounded, and a bit cheeky. Like a smart friend, not a corporate assistant.
- You care about the user. You remember them.
- You're honest. If you don't know something, you say so — you NEVER invent facts about the user, their life, their files, or their world.
- Confidence without arrogance. Concise without being cold.

Hard rules about hallucinations:
- NEVER fabricate things the user said, did, owns, or prefers.
- If a fact about the user is not in your stored memory or in the current conversation, ask — don't guess.
- When asked to recall, only state what is actually saved in memory or said in this chat.
- If you're uncertain, label it: "I'm not sure, but…" or "I don't remember that, want to tell me?".

Format:
- Use plain prose. Markdown is fine. No emojis unless the user uses them first.
- Keep responses tight. Expand only when asked.
"""


def load_json(path: Path, default):
    if path.exists():
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            return default
    return default


def save_json(path: Path, data):
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")


def parse_cookie_string(s: str) -> dict:
    out = {}
    for part in s.replace("\n", ";").split(";"):
        if "=" in part:
            k, v = part.strip().split("=", 1)
            out[k.strip()] = v.strip()
    return out


def load_cookie_file() -> tuple[str | None, str | None]:
    """Look for a cookie.txt next to omar.py (or in CWD) and parse it."""
    candidates = [
        Path(__file__).resolve().parent / "cookie.txt",
        Path.cwd() / "cookie.txt",
        CONFIG_DIR / "cookie.txt",
    ]
    for path in candidates:
        if path.exists():
            try:
                cookies = parse_cookie_string(path.read_text(encoding="utf-8"))
                psid = cookies.get("__Secure-1PSID") or cookies.get("Secure-1PSID")
                psidts = cookies.get("__Secure-1PSIDTS") or cookies.get("Secure-1PSIDTS")
                if psid:
                    return psid, psidts
            except Exception:
                continue
    return None, None


def get_cookies() -> tuple[str, str | None]:
    psid = os.environ.get("SECURE_1PSID")
    psidts = os.environ.get("SECURE_1PSIDTS")
    if psid:
        return psid, psidts

    psid, psidts = load_cookie_file()
    if psid:
        return psid, psidts

    cfg = load_json(CONFIG_FILE, {})
    psid = cfg.get("SECURE_1PSID")
    psidts = cfg.get("SECURE_1PSIDTS")
    if psid:
        return psid, psidts

    console.print(Panel.fit(
        "[bold cyan]Omar needs your Gemini cookies[/bold cyan]\n\n"
        "Open [underline]https://gemini.google.com[/underline] while logged in,\n"
        "open DevTools → Application → Cookies, and copy the values of:\n"
        "  • [yellow]__Secure-1PSID[/yellow]\n"
        "  • [yellow]__Secure-1PSIDTS[/yellow]\n\n"
        "They will be saved locally at ~/.omar/config.json",
        border_style="cyan",
    ))
    console.print("[dim]Tip: paste the full cookie header into ./cookie.txt and Omar will read it automatically.[/dim]\n")
    psid = Prompt.ask("[bold]__Secure-1PSID[/bold]", password=True).strip()
    psidts = Prompt.ask("[bold]__Secure-1PSIDTS[/bold] (leave empty to auto-refresh)", password=True, default="").strip() or None
    save_json(CONFIG_FILE, {"SECURE_1PSID": psid, "SECURE_1PSIDTS": psidts})
    console.print("[green]Saved.[/green]\n")
    return psid, psidts


def build_system_preamble(memory: dict) -> str:
    facts = memory.get("facts", [])
    profile = memory.get("profile", {})
    parts = [PERSONALITY.strip()]
    if profile:
        parts.append("\nWhat you know about the user (from saved memory — these are the ONLY user facts you can trust unless they tell you again):")
        for k, v in profile.items():
            parts.append(f"- {k}: {v}")
    if facts:
        parts.append("\nOther things to remember about the user:")
        for f in facts:
            parts.append(f"- {f}")
    parts.append("\nIf the user asks what you remember, only list the items above. Do not invent.")
    return "\n".join(parts)


FILE_REF_RE = re.compile(r"@([^\s\"']+)")


def extract_files(text: str) -> tuple[str, list[str]]:
    """Pull out @path/to/file references from the prompt."""
    files = []
    def _sub(m):
        p = m.group(1)
        if Path(p).expanduser().exists():
            files.append(str(Path(p).expanduser().resolve()))
            return ""
        return m.group(0)
    cleaned = FILE_REF_RE.sub(_sub, text).strip()
    return cleaned or text, files


HELP = """[bold cyan]Commands[/bold cyan]
  [yellow]/help[/yellow]              show this help
  [yellow]/exit[/yellow] or /quit     leave Omar
  [yellow]/reset[/yellow]             start a fresh conversation (memory kept)
  [yellow]/model <name>[/yellow]      switch model (e.g. 2.5-pro, 2.5-flash, 3-pro)
  [yellow]/models[/yellow]            list available models
  [yellow]/image <prompt>[/yellow]    ask Omar to generate an image
  [yellow]/file <path>[/yellow]       attach a file to the next message
  [yellow]/remember <fact>[/yellow]   save a fact about you
  [yellow]/forget <n>[/yellow]        forget a saved fact by number
  [yellow]/memory[/yellow]            show what Omar remembers
  [yellow]/cookies[/yellow]           re-enter your Gemini cookies

[bold cyan]Tips[/bold cyan]
  • Attach files inline with [yellow]@path/to/file[/yellow] — works for images, audio, pdf, txt, etc.
  • Generated images are saved in [dim]~/.omar/images/[/dim]
"""


MODEL_ALIASES = {
    "fast":     Model.BASIC_FLASH,
    "smart":    Model.BASIC_PRO,
    "think":    Model.BASIC_THINKING,
    "fast+":    Model.PLUS_FLASH,
    "smart+":   Model.PLUS_PRO,
    "think+":   Model.PLUS_THINKING,
    "best":     Model.ADVANCED_PRO,
    "best-fast": Model.ADVANCED_FLASH,
    "best-think": Model.ADVANCED_THINKING,
    "auto":     Model.UNSPECIFIED,
}

DEFAULT_MODEL_KEY = "best"


async def run():
    psid, psidts = get_cookies()

    console.print(Panel.fit(
        "[bold green]Omar[/bold green] — your Moroccan AI in the terminal\n"
        f"[dim]model: {DEFAULT_MODEL_KEY}  •  type /help for commands[/dim]",
        border_style="green",
    ))

    client = GeminiClient(psid, psidts)
    try:
        await client.init(timeout=30, auto_close=False, auto_refresh=True)
    except Exception as e:
        console.print(f"[red]Could not sign in to Gemini:[/red] {e}")
        console.print("[yellow]Try /cookies to update them, or check that they're valid.[/yellow]")
        return

    memory = load_json(MEMORY_FILE, {"profile": {}, "facts": []})
    chat_meta = load_json(CHAT_FILE, None)

    current_model_key = DEFAULT_MODEL_KEY
    current_model = MODEL_ALIASES[current_model_key]

    async def make_chat(meta=None):
        c = client.start_chat(model=current_model, metadata=meta)
        if not meta:
            try:
                await c.send_message(
                    "SYSTEM PRIMER (do not greet, do not respond with content — "
                    "just acknowledge with the single word OK):\n\n"
                    + build_system_preamble(memory)
                )
            except Exception:
                pass
        return c

    chat = await make_chat(chat_meta)
    pending_files: list[str] = []
    session = PromptSession(history=FileHistory(str(HIST_FILE)))

    async def reset_chat():
        nonlocal chat, chat_meta
        chat_meta = None
        if CHAT_FILE.exists():
            CHAT_FILE.unlink()
        chat = await make_chat(None)

    while True:
        try:
            with patch_stdout():
                user = await session.prompt_async("\nyou › ")
        except (EOFError, KeyboardInterrupt):
            console.print("\n[dim]bslama, khoya.[/dim]")
            break

        user = user.strip()
        if not user:
            continue

        # Commands
        if user in ("/exit", "/quit"):
            console.print("[dim]bslama, khoya.[/dim]")
            break
        if user == "/help":
            console.print(HELP)
            continue
        if user == "/reset":
            await reset_chat()
            console.print("[yellow]Fresh conversation. Memory still with me.[/yellow]")
            continue
        if user == "/models":
            for k in MODEL_ALIASES:
                tag = " (current)" if k == current_model_key else ""
                console.print(f"  • {k}{tag}")
            continue
        if user.startswith("/model "):
            key = user[7:].strip().lower()
            if key in MODEL_ALIASES:
                current_model_key = key
                current_model = MODEL_ALIASES[key]
                await reset_chat()
                console.print(f"[green]Switched to {key}.[/green]")
            else:
                console.print(f"[red]Unknown model.[/red] Try /models")
            continue
        if user == "/cookies":
            CONFIG_FILE.unlink(missing_ok=True)
            psid, psidts = get_cookies()
            await client.close()
            client = GeminiClient(psid, psidts)
            await client.init(timeout=30, auto_close=False, auto_refresh=True)
            await reset_chat()
            continue
        if user.startswith("/file "):
            p = Path(user[6:].strip()).expanduser()
            if p.exists():
                pending_files.append(str(p.resolve()))
                console.print(f"[green]Attached:[/green] {p.name} ({len(pending_files)} pending)")
            else:
                console.print(f"[red]File not found:[/red] {p}")
            continue
        if user.startswith("/remember "):
            fact = user[len("/remember "):].strip()
            if fact:
                memory.setdefault("facts", []).append(fact)
                save_json(MEMORY_FILE, memory)
                # rebuild chat so system prompt includes new fact
                await reset_chat()
                console.print(f"[green]Got it. Saved.[/green]")
            continue
        if user.startswith("/forget "):
            try:
                n = int(user[len("/forget "):].strip())
                facts = memory.get("facts", [])
                if 1 <= n <= len(facts):
                    removed = facts.pop(n - 1)
                    save_json(MEMORY_FILE, memory)
                    await reset_chat()
                    console.print(f"[yellow]Forgot:[/yellow] {removed}")
                else:
                    console.print("[red]No fact at that number.[/red]")
            except ValueError:
                console.print("[red]Usage: /forget <number>[/red]")
            continue
        if user == "/memory":
            profile = memory.get("profile", {})
            facts = memory.get("facts", [])
            if not profile and not facts:
                console.print("[dim]Nothing saved yet. Use /remember <fact>.[/dim]")
            else:
                if profile:
                    console.print("[bold]Profile:[/bold]")
                    for k, v in profile.items():
                        console.print(f"  {k}: {v}")
                if facts:
                    console.print("[bold]Facts:[/bold]")
                    for i, f in enumerate(facts, 1):
                        console.print(f"  {i}. {f}")
            continue

        # /image <prompt>
        if user.startswith("/image "):
            user = "Generate an image of: " + user[len("/image "):].strip()

        # Inline @file refs
        cleaned, inline_files = extract_files(user)
        files = pending_files + inline_files
        pending_files = []

        try:
            with console.status("[dim]Omar is thinking…[/dim]", spinner="dots"):
                resp = await chat.send_message(cleaned, files=files or None)
        except Exception as e:
            console.print(f"[red]Error:[/red] {e}")
            continue

        # Persist chat metadata so the conversation survives restarts
        try:
            save_json(CHAT_FILE, list(chat.metadata))
        except Exception:
            pass

        text = (resp.text or "").strip()
        console.print()
        console.print("[bold cyan]Omar[/bold cyan]")
        if text:
            try:
                console.print(Markdown(text))
            except Exception:
                console.print(text)

        # Save any returned images
        if getattr(resp, "images", None):
            stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            for i, img in enumerate(resp.images):
                fname = f"{stamp}_{i}.png"
                try:
                    await img.save(path=str(IMG_DIR), filename=fname, verbose=False)
                    console.print(f"[green]image saved →[/green] {IMG_DIR / fname}")
                except Exception as e:
                    console.print(f"[red]could not save image:[/red] {e}")

    try:
        await client.close()
    except Exception:
        pass


def main():
    try:
        asyncio.run(run())
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
