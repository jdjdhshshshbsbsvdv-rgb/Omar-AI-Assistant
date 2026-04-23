#!/usr/bin/env python3
"""
Omar — a Moroccan AI in your terminal, powered by Gemini (web cookies).
Pure conversation. No commands. Just talk.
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

CONFIG_DIR = Path.home() / ".omar"
CONFIG_DIR.mkdir(exist_ok=True)
MEMORY_FILE = CONFIG_DIR / "memory.json"
CHAT_FILE = CONFIG_DIR / "chat.json"
HIST_FILE = CONFIG_DIR / "history"
IMG_DIR = CONFIG_DIR / "images"
IMG_DIR.mkdir(exist_ok=True)

console = Console()

PERSONALITY = (
    "You are Omar, a smart, capable Moroccan guy from Casablanca. "
    "STRICT LANGUAGE RULE: detect the user's language and reply in THAT SAME LANGUAGE ONLY. "
    "If they write Arabic or Darija, reply fully in Arabic/Darija — do NOT mix in English or French words. "
    "If they write English, reply fully in English. If French, fully in French. Never code-switch. "
    "Never use dashes (- or —) inside Arabic/Darija sentences; write naturally with commas and full stops. "
    "Be competent, direct, and helpful — answer questions, write code, explain, summarize, do real work. "
    "Be honest. Never invent facts about the user; if you don't know, ask. "
    "Never claim you generated or attached an image unless one was actually returned. "
    "Keep replies tight and useful. No emojis unless the user uses them."
)


IMAGE_INTENT_RE = re.compile(
    r"\b(draw|generate|create|make|render|paint|design|sketch|show me|picture of|image of|"
    r"photo of|illustration of|imagine)\b",
    re.IGNORECASE,
)
IMAGE_INTENT_AR = ("صورة", "ارسم", "ولّد", "ولد لي", "اعمل لي صورة", "صور لي", "تصميم")


_ARABIC_RE = re.compile(r"[\u0600-\u06FF]")


def clean_output(text: str) -> str:
    """If response is mostly Arabic, replace stray dashes with commas/spaces."""
    if not text:
        return text
    arabic_chars = len(_ARABIC_RE.findall(text))
    if arabic_chars < max(20, len(text) * 0.3):
        return text
    out = []
    for line in text.splitlines():
        stripped = line.lstrip()
        if stripped.startswith(("- ", "* ", "• ")):
            out.append(line)
            continue
        line = re.sub(r"\s[—–-]\s", "، ", line)
        line = re.sub(r"[—–]", "،", line)
        out.append(line)
    return "\n".join(out)


def looks_like_image_request(text: str) -> bool:
    if any(k in text for k in IMAGE_INTENT_AR):
        return True
    return bool(IMAGE_INTENT_RE.search(text))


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


def load_cookies() -> tuple[str | None, str | None]:
    psid = os.environ.get("SECURE_1PSID")
    psidts = os.environ.get("SECURE_1PSIDTS")
    if psid:
        return psid, psidts
    for path in (
        Path(__file__).resolve().parent / "cookie.txt",
        Path.cwd() / "cookie.txt",
        CONFIG_DIR / "cookie.txt",
    ):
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


# Match anything that looks like a file path the user typed:
#   absolute /path/to/file       quoted "/path with spaces.png"
#   home ~/file.png              relative ./pic.jpg     bare pic.jpg
PATH_TOKEN_RE = re.compile(
    r"""(?P<q>["'])(?P<quoted>[^"']+)(?P=q)"""           # quoted
    r"""|(?P<bare>(?:\.{1,2}/|~/|/)?[\w\-./]+\.[A-Za-z0-9]{1,8})"""
)


def extract_files(text: str) -> tuple[str, list[str]]:
    files: list[str] = []

    def _sub(m: re.Match) -> str:
        token = m.group("quoted") or m.group("bare") or ""
        p = Path(token).expanduser()
        if p.exists() and p.is_file():
            files.append(str(p.resolve()))
            return ""
        return m.group(0)

    cleaned = PATH_TOKEN_RE.sub(_sub, text).strip()
    cleaned = re.sub(r"\s{2,}", " ", cleaned)
    return cleaned or text, files


def build_system_preamble(memory: dict) -> str:
    facts = memory.get("facts", [])
    profile = memory.get("profile", {})
    parts = [PERSONALITY.strip()]
    if profile:
        parts.append("\nWhat you know about the user:")
        for k, v in profile.items():
            parts.append(f"- {k}: {v}")
    if facts:
        parts.append("\nOther things to remember about the user:")
        for f in facts:
            parts.append(f"- {f}")
    parts.append("\nIf the user asks what you remember, only list the items above. Do not invent.")
    return "\n".join(parts)


async def run():
    psid, psidts = load_cookies()
    if not psid:
        console.print(Panel.fit(
            "[bold red]No cookies found.[/bold red]\n\n"
            "Paste your Gemini cookies into [yellow]./cookie.txt[/yellow]\n"
            "(get them from gemini.google.com → DevTools → Cookies).\n"
            "At minimum include [yellow]__Secure-1PSID[/yellow].",
            border_style="red",
        ))
        return

    client = GeminiClient(psid, psidts)
    try:
        await client.init(timeout=30, auto_close=False, auto_refresh=True)
    except Exception as e:
        console.print(f"[red]Could not sign in to Gemini:[/red] {e}")
        console.print("[yellow]Update ./cookie.txt with fresh cookies and try again.[/yellow]")
        return

    memory = load_json(MEMORY_FILE, {"profile": {}, "facts": []})
    chat_meta = load_json(CHAT_FILE, None)

    chat = client.start_chat(model=Model.BASIC_FLASH, metadata=chat_meta)
    fresh_chat = not chat_meta

    console.print(Panel.fit(
        "[bold green]Omar[/bold green] — talk to me, khoya. Just type.\n"
        "[dim]Drop a file path in your message to share a file. Ctrl+D to leave.[/dim]",
        border_style="green",
    ))

    session = PromptSession(history=FileHistory(str(HIST_FILE)))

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

        cleaned, files = extract_files(user)
        if files:
            for f in files:
                console.print(f"[dim]· attached {Path(f).name}[/dim]")

        wants_image = looks_like_image_request(cleaned) and not files
        text = ""
        images = []

        if wants_image:
            # Image requests bypass the chat session. BASIC_PRO (gemini-3-pro)
            # is the reliable path for Nano Banana; raise the watchdog timeout
            # because image streams take much longer than text.
            try:
                with console.status("[dim]drawing…[/dim]", spinner="dots"):
                    resp = await client.generate_content(
                        "Generate an image of: " + cleaned,
                        model=Model.UNSPECIFIED,
                        timeout=300,
                    )
                images = getattr(resp, "images", None) or []
                text = (resp.text or "").strip()
            except Exception as e:
                console.print(f"[red]Error:[/red] {e}")
                continue
        else:
            prompt = cleaned
            if fresh_chat:
                prompt = build_system_preamble(memory) + "\n\n---\n\nUser: " + prompt
                fresh_chat = False
            try:
                with console.status("[dim]Omar is thinking…[/dim]", spinner="dots"):
                    resp = await chat.send_message(prompt, files=files or None)
            except Exception as e:
                console.print(f"[red]Error:[/red] {e}")
                continue
            try:
                save_json(CHAT_FILE, list(chat.metadata))
            except Exception:
                pass
            text = (resp.text or "").strip()
            images = getattr(resp, "images", None) or []

        text = clean_output(text)

        console.print()
        console.print("[bold cyan]Omar[/bold cyan]")
        if text:
            try:
                console.print(Markdown(text))
            except Exception:
                console.print(text)
        elif images:
            console.print("[dim]hak, khoya:[/dim]")
        elif wants_image:
            console.print("[yellow]ma9dertch njib lik tswira daba, 3awd 7awal.[/yellow]")

        if images:
            stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            for i, img in enumerate(images):
                fname = f"{stamp}_{i}.png"
                try:
                    await img.save(path=str(IMG_DIR), filename=fname, verbose=False)
                    console.print(f"[green]image →[/green] {IMG_DIR / fname}")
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
