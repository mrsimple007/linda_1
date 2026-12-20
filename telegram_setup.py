#!/usr/bin/env python3
"""Find your Telegram chat id and write TELEGRAM_CHAT_ID into .env.

    1. @BotFather -> /newbot -> put TELEGRAM_BOT_TOKEN=... into .env
    2. open your bot in Telegram and press Start (or send it any message)
    3. python telegram_setup.py            (add --force to replace a chat id that is already set)

Linda answers only this chat id. Stop the running bot first (python telegram_bot.py uninstall, or Ctrl-C):
while it polls, Telegram refuses a second reader with error 409.
"""
import os
import pathlib
import re
import sys

import requests
from dotenv import load_dotenv

ROOT = pathlib.Path(__file__).resolve().parent
ENV = ROOT / ".env"


def find_chat(token, api):
    r = requests.get(f"{api}/bot{token}/getUpdates", params={"timeout": 0}, timeout=20)
    if r.status_code == 401:
        sys.exit("Telegram says the token is wrong (401). Copy it again from @BotFather.")
    if r.status_code == 409:
        sys.exit("The bot is already running somewhere and reading its messages (409).\n"
                 "Stop it first: python telegram_bot.py uninstall (or Ctrl-C), then run this again.")
    r.raise_for_status()
    chats = {}
    for u in r.json().get("result", []):
        msg = u.get("message") or u.get("edited_message") or {}
        chat = msg.get("chat") or {}
        if chat.get("type") == "private":
            chats[chat["id"]] = " ".join(filter(None, [chat.get("first_name"), chat.get("last_name")])) \
                or chat.get("username") or "?"
    return chats


def write_env(chat_id):
    text = ENV.read_text(encoding="utf-8") if ENV.exists() else ""
    line = f"TELEGRAM_CHAT_ID={chat_id}"
    if re.search(r"^TELEGRAM_CHAT_ID=.*$", text, re.M):
        text = re.sub(r"^TELEGRAM_CHAT_ID=.*$", line, text, flags=re.M)
    else:
        text = text.rstrip("\n") + ("\n" if text else "") + line + "\n"
    ENV.write_text(text, encoding="utf-8")


def main():
    load_dotenv(ENV)
    token = os.getenv("TELEGRAM_BOT_TOKEN", "")
    if not token or "token_from" in token:
        sys.exit("Put TELEGRAM_BOT_TOKEN=... (from @BotFather -> /newbot) into .env first.")
    current = os.getenv("TELEGRAM_CHAT_ID", "")
    if current and "filled_by" not in current and "--force" not in sys.argv:
        sys.exit(f"TELEGRAM_CHAT_ID is already set ({current}). Use --force to replace it.")

    chats = find_chat(token, os.getenv("TELEGRAM_API", "https://api.telegram.org"))
    if not chats:
        sys.exit("No private message found. Open your bot in Telegram, press Start or send 'hi', then run this again.")
    if len(chats) > 1:
        print("Several people wrote to the bot:")
        ids = list(chats)
        for i, cid in enumerate(ids, 1):
            print(f"  {i}. {chats[cid]}  ({cid})")
        pick = input("Which one is you? number: ").strip()
        if not pick.isdigit() or not 1 <= int(pick) <= len(ids):
            sys.exit("Nothing written.")
        chat_id = ids[int(pick) - 1]
    else:
        chat_id = next(iter(chats))
    write_env(chat_id)
    print(f"Saved TELEGRAM_CHAT_ID={chat_id} ({chats[chat_id]}) to {ENV.name}.\n"
          "Start the bot: python telegram_bot.py   (or: python telegram_bot.py install)")


if __name__ == "__main__":
    main()
