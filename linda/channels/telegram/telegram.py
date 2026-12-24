"""Telegram bot that only ever messages YOU (the chat id in .env). You forward what you like.

send()         plain text: use it for text you want to forward (greetings, wishes)
send_html()    HTML-formatted, falls back to plain text if Telegram rejects it
send_styled()  a "card": title, sections, footer. Sent as a widget only when telegram.widgets is true
send_pretty()  any text, wrapped in a titled quote block (news, weather, stats...)
listen()       long-polls your replies; only messages from your own chat id reach the callback

Group with topics (optional): post once in the group and once in each topic; Linda learns the ids
(data/telegram_topics.json). Then `with topic(tg, "finance"):` sends to the Finance topic. Without a topic, a reply
goes where you wrote, and anything else goes to the group's General topic (or the private chat without a group).
Only YOUR messages in the group are read; other members are ignored.
"""
import contextlib
import html as _html
import json
import os
import re
import threading
import time
import zlib

import requests

SILENT = {"disable_notification": "true"}   # the group copy of a message Linda starts: no second notification
BACKLOG_MAX_AGE = 12 * 3600      # messages sent while Linda was off: handled if younger than this
_where = threading.local()        # .topics: stack of topic names; .origin: (chat id, thread id) of the message handled

# topic key -> (name Linda gives it when it creates the topic, words a topic's name may contain, in any language)
TOPICS = {
    "reminders": ("⏰ Reminders", ("remind", "eslat", "напомин")),          # only the unexpected check-ins
    "tasks": ("✅ Tasks", ("task", "todo", "to-do", "vazifa", "задач")),
    "finance": ("💰 Finance", ("financ", "money", "moliya", "pul", "финанс", "деньг")),
    "phd": ("🎓 PhD & Jobs", ("phd", "norway", "academ", "doktor", "аспиран", "job")),
    "projects": ("🚀 Projects", ("project", "loyiha", "проект")),
    "clients": ("🤝 Clients", ("client", "mijoz", "клиент")),
    "ideas": ("💡 Ideas", ("idea", "g'oya", "goya", "иде")),
    "goals": ("🎯 Goals", ("goal", "maqsad", "цел")),
    "music": ("🎹 Piano/Guitar", ("piano", "guitar", "music", "musiqa", "пианин", "гитар", "музык")),
    "chess": ("♟️ Chess", ("chess", "shaxmat", "шахмат")),
    "notes": ("📝 Notes", ("note", "qayd", "замет")),            # notes, facts, journal: only what he saves as such
}
TOPIC_WORDS = {k: v[1] for k, v in TOPICS.items()}
ALIAS = {"practice": "music"}                                 # older names used in the code
DEFAULT_TOPIC = None                                          # nothing fits: the group's General

# what was saved -> topic. Kinds are filing types (idea, task...) or tool names (task_add, save_note...)
# Projects = the user's products. A task under another project (driving licence, IT course...) is a reminder.
PRODUCTS = ("linda", "jarvis", "simplequizzer", "simpleslides", "simplestudy", "simplelearn", "menvasen", "lingomatch",
            "simplepresentation")
MUSIC_WORDS = re.compile(r"piano|guitar|pianino|gitara|гитар|пианин|song|qo'?shiq|chord|akkord", re.I)
KIND_TOPIC = {"project_add": "projects", "song_status": "music", "song_add": "music", "project_ideas": "projects", "idea": "ideas", "goal": "goals", "task": "tasks", "task_add": "tasks", "task_done": "tasks",
              "done": "tasks", "progress": "projects", "log_progress": "projects", "practice_log": "music",
              "finance_entry": "finance", "client_add": "clients", "journal": "notes", "journal_add": "notes",
              "note": "notes", "remember": "notes", "profile": "notes", "save_reference": "notes"}
PHD_WORDS = re.compile(r"phd|norway|doktor|motivation letter", re.I)


def is_product(project):
    p = re.sub(r"[^a-z]", "", str(project or "").lower())
    return bool(p) and any(x in p for x in PRODUCTS)


def item_topic(kind, args=None):
    """One saved item -> topic key. save_note goes by its file; a task of a product goes to Projects, a piano or
    guitar task to Piano/Guitar, a PhD one to PhD."""
    args = args or {}
    if kind == "save_note":
        return {"ideas": "ideas", "goals": "goals"}.get(str(args.get("file", "")).lower(), "notes")
    project = str(args.get("project") or "")
    words = str(args.get("title") or args.get("text") or "")
    if kind in ("task", "task_add", "log_progress", "progress"):
        if MUSIC_WORDS.search(words) or MUSIC_WORDS.search(project):
            return "music"
        if PHD_WORDS.search(project):
            return "phd"
        if is_product(project):
            return "projects"
        if kind in ("log_progress", "progress"):
            return "notes"
    if kind in ("task", "task_add", "note", "remember") and PHD_WORDS.search(str(args.get("title") or args.get("text") or "")):
        return "phd"
    return KIND_TOPIC.get(kind, "notes")


def items_topic(pairs):
    """[(kind, args)] -> the topic most of them belong to (ties: the first item's)."""
    keys = [item_topic(k, a) for k, a in pairs]
    return max(keys, key=lambda k: (keys.count(k), -keys.index(k))) if keys else None


@contextlib.contextmanager
def topic(tg, name):
    """Messages sent inside go to that topic of the group (when the group and the topic are known). Works on any
    tg-like object; None or an unknown topic changes nothing."""
    stack = getattr(_where, "topics", None)
    if stack is None:
        stack = _where.topics = []
    stack.append(name)
    try:
        yield
    finally:
        stack.pop()


@contextlib.contextmanager
def only(where):
    """'private': the private chat only (working messages, errors); 'group': the group topic only (search results).
    A message written in the group is still answered in the group."""
    old = getattr(_where, "only", None)
    _where.only = where
    try:
        yield
    finally:
        _where.only = old


def snapshot():
    """Where this thread is sending now; restore(snap) in another thread sends there too."""
    return (getattr(_where, "origin", None), list(getattr(_where, "topics", None) or []),
            getattr(_where, "question", None), _where.__dict__.setdefault("copied", set()), getattr(_where, "only", None))


@contextlib.contextmanager
def restore(snap):
    names = ("origin", "topics", "question", "copied", "only")
    old = tuple(getattr(_where, n, None) for n in names)
    _where.origin, _where.topics, _where.question, _where.copied, _where.only = (snap[0], list(snap[1]), snap[2],
                                                                                 snap[3], snap[4])
    try:
        yield
    finally:
        for n, v in zip(names, old):
            setattr(_where, n, v)


def written_in(tg):
    """Topic key of the topic the message being handled was written in (None: General or the private chat)."""
    o = getattr(_where, "origin", None)
    if not o or not o[1] or not hasattr(tg, "topic_id"):
        return None
    return next((k for k in TOPICS if tg.topic_id(k) == o[1]), None)


def replied_to():
    """Text of Linda's message the user is replying to, or ''."""
    return getattr(_where, "reply", "") or ""


def current_topic():
    return next((t for t in reversed(getattr(_where, "topics", None) or []) if t), None)

WIDGET_MAX_PACKED = 3800   # server limit is 4096 bytes after zlib level 9; keep a margin
WIDGET_MAX_RAW = 32768
TAG = re.compile(r"<[^>]+>")
STYLES = {"news": ("📰", "World news"), "weather": ("🌤", "Weather"), "stats": ("📊", "Progress"),
          "plan": ("🗓", "Plan"), "morning": ("☀️", "Good morning"), "tasks": ("✅", "Tasks")}


def esc(s):
    return _html.escape(str(s), quote=False)


def plain_of(html_text):
    return _html.unescape(TAG.sub("", html_text.replace("<br>", "\n"))).strip()


class Html(str):
    """Text that is already HTML (Linda's own wording with <b>/<code>): a card shows it as is. Plain str intros are
    escaped, because they often hold the AI's or the user's words."""


def card(title, sections=(), footer="", icon="✨", intro=""):
    """sections: [(heading, [html lines])]. Lines are raw HTML (escape user text with esc()).
    title, intro, footer and headings are escaped here. Returns (html, plain)."""
    out = [f"<b>{icon} {esc(title)}</b>"]
    if intro:
        out.append(f"\n{intro if isinstance(intro, Html) else esc(intro)}")
    for heading, lines in sections:
        if not lines:
            continue
        body = "\n".join(lines) if isinstance(lines, (list, tuple)) else str(lines)
        head = f"<b>{esc(heading)}</b>\n" if heading else ""
        out.append(f"\n{head}<blockquote>{body}</blockquote>")
    if footer:
        out.append(f"\n<i>{esc(footer)}</i>")
    h = "\n".join(out)
    return h, plain_of(h)


def widget_doc(html_text):
    """Card HTML -> mini-widget document (only div/b/i/br and one tiny stylesheet)."""
    body = (html_text.replace("<blockquote>", "<div class=q>").replace("</blockquote>", "</div>")
            .replace("\n", "<br>"))
    return ("<!doctype html><meta charset=utf-8><style>"
            "body{margin:0;padding:12px;font:15px/1.45 system-ui,sans-serif}"
            ".q{margin:4px 0 10px;padding:8px 10px;border-radius:10px;background:rgba(127,127,127,.15)}"
            "</style>" + body)


def _chunks(text, limit=4000):
    """Split on blank lines so every HTML block (and its tags) stays whole."""
    out, cur = [], ""
    for p in text.split("\n\n"):
        if cur and len(cur) + len(p) + 2 > limit:
            out.append(cur)
            cur = p
        else:
            cur = f"{cur}\n\n{p}" if cur else p
    if cur:
        out.append(cur)
    return out


ICONS = (("birthday", "🎂"), ("news", "📰"), ("headline", "📰"), ("task", "✅"), ("plan", "🗓"),
         ("weather", "🌤"), ("practice", "🎹"), ("goal", "🎯"), ("song", "🎵"))
BULLET = re.compile(r"^\s*(?:[-*•–]|\d+[.)])\s+(.*)$")
DASH = re.compile(r"\s[–—]\s|\s-\s")


def beautify(text):
    """List-like plain text -> styled HTML card. Returns None for ordinary prose (greetings stay plain,
    so they forward cleanly)."""
    lines = text.strip().splitlines()
    if sum(1 for l in lines if BULLET.match(l)) < 3:
        return None
    title, out, quote = "Linda", [], []

    def flush():
        if quote:
            out.append("<blockquote>" + "\n".join(quote) + "</blockquote>")
            quote.clear()

    for i, l in enumerate(lines):
        m = BULLET.match(l)
        if m:
            parts = DASH.split(m.group(1), maxsplit=1)
            quote.append("• " + (f"<b>{esc(parts[0])}</b> — {esc(parts[1])}" if len(parts) == 2 else esc(m.group(1))))
        elif not l.strip():
            flush()
        elif i == 0 and len(l) < 90:
            title = l.strip().rstrip(":")
        else:
            flush()
            out.append(esc(l.strip()))
    flush()
    icon = next((ic for k, ic in ICONS if k in title.lower()), "📌")
    return f"<b>{icon} {esc(title)}</b>\n\n" + "\n\n".join(out)

class Telegram:
    def __init__(self, token, chat_id, widgets=False, api="https://api.telegram.org", topics_file=None, group=None):
        self.token, self.chat_id = token, chat_id
        self.widgets, self.api = widgets, api.rstrip("/")
        self._offset = 0
        self.last_message_id = None      # id of the user's message currently being handled
        self.topics_file = topics_file   # learned group id and topic ids: {"group": id, "names": {name: thread}}
        self.fixed = group or {}         # config telegram.group_id / telegram.topics: these win over learned ones
        self.learned = {"group": None, "names": {}}
        if topics_file and os.path.exists(topics_file):
            try:
                with open(topics_file, encoding="utf-8") as f:
                    self.learned.update(json.load(f))
            except Exception as e:
                print("[telegram] topics file unreadable:", repr(e)[:100])

    @classmethod
    def from_env(cls, cfg=None):
        token, chat = os.getenv("TELEGRAM_BOT_TOKEN"), os.getenv("TELEGRAM_CHAT_ID")
        if not (token and chat):
            return None
        if cfg is None:
            try:
                from linda.config import load
                cfg = load(quiet=True)
            except Exception:
                cfg = {}
        t = (cfg or {}).get("telegram") or {}
        data = (cfg or {}).get("data_dir")
        return cls(token, chat, bool(t.get("widgets")), os.getenv("TELEGRAM_API", "https://api.telegram.org"),
                   topics_file=os.path.join(data, "telegram_topics.json") if data else None,
                   group={"group": os.getenv("TELEGRAM_GROUP_ID") or t.get("group_id"), "topics": t.get("topics") or {}})

    def _url(self, method):
        if method.startswith("send") and method != "sendChatAction":
            self.last_sent = time.time()                   # lessons: a "no" after this answers Linda's newest message
        return f"{self.api}/bot{self.token}/{method}"

    # ---- where a message goes (private chat, or a topic of the group) ----
    @property
    def group_id(self):
        return self.fixed.get("group") or self.learned.get("group")

    def topic_id(self, key):
        """Thread id for 'finance' / 'phd' / 'reminders'...: from config, else a learned topic whose name matches."""
        key = ALIAS.get(key, key)
        if not key:
            return None
        fixed = (self.fixed.get("topics") or {}).get(key)
        if fixed:
            return int(fixed)
        names = self.learned.get("names") or {}
        words = TOPIC_WORDS.get(key, (key,))
        for name, tid in names.items():
            if any(w in name.lower() for w in words):
                return int(tid)
        return None

    def _dest(self):
        """chat_id (+ message_thread_id) for the next message: the topic asked for, else where the user wrote,
        else the group's General topic, else the private chat."""
        g = self.group_id
        o = getattr(_where, "origin", None)
        if o and str(o[0]) == str(self.chat_id):                         # written privately: answered privately
            return {"chat_id": self.chat_id}
        if o:                                                            # written in the group: answered right there
            return {"chat_id": o[0], **({"message_thread_id": o[1]} if o[1] else {})}
        if g and current_topic() == "general":                           # the group's General, on purpose
            return {"chat_id": g}
        tid = self.topic_id(current_topic()) if g else None
        if tid:
            return {"chat_id": g, "message_thread_id": tid}
        o = getattr(_where, "origin", None)
        if o:
            return {"chat_id": o[0], **({"message_thread_id": o[1]} if o[1] else {})}
        tid = self.topic_id(DEFAULT_TOPIC) if g else None                   # nothing else fits: General
        return {"chat_id": g, "message_thread_id": tid} if tid else {"chat_id": g or self.chat_id}

    def _dests(self):
        """Every place the next message goes. Written in the private chat, or sent by Linda on her own (reminders,
        check-ins, the morning message): the private chat AND the matching topic of the group (Notes when none
        fits). Written in the group: only there."""
        o, g = getattr(_where, "origin", None), self.group_id
        if not g or (o and str(o[0]) != str(self.chat_id)):
            return [self._dest()]
        mode = getattr(_where, "only", None)
        if mode == "private":
            return [{"chat_id": self.chat_id}]
        t = current_topic()
        if t == "general":
            return [{"chat_id": g}] if mode == "group" else [{"chat_id": self.chat_id}, {"chat_id": g, **SILENT}]
        tid = self.topic_id(t) or self.topic_id(DEFAULT_TOPIC)
        group = {"chat_id": g, **({"message_thread_id": tid} if tid else {})}
        return [group] if mode == "group" else [{"chat_id": self.chat_id}, {**group, **SILENT}]   # one sound, not two

    def _copy_question(self, d):
        """Before the first answer in a topic, your private message itself is forwarded there (once per topic), so
        the topic reads question, answer, and shows it is yours. PIN-like messages (digits only) never go there."""
        q = getattr(_where, "question", None)
        if not q or str(d.get("chat_id")) == str(self.chat_id):
            return
        mid, text = q
        if re.fullmatch(r"\s*\d{3,8}\s*", text or ""):
            return
        done = _where.__dict__.setdefault("copied", set())
        key = (d.get("chat_id"), d.get("message_thread_id"), mid)
        if key in done:
            return
        done.add(key)
        try:
            requests.post(self._url("forwardMessage"), data={**d, "from_chat_id": self.chat_id, "message_id": mid,
                                                          "disable_notification": "true"}, timeout=15)
        except Exception as e:
            print("[telegram] copy to the group failed:", repr(e)[:100])

    def create_topics(self):
        """Creates the topics from TOPICS that the group does not have yet (the bot must be an admin allowed to
        manage topics). -> (created names, problems)."""
        if not self.group_id:
            return [], ["I don't know your group yet: write any message in it first"]
        try:
            chat = requests.get(self._url("getChat"), params={"chat_id": self.group_id}, timeout=15).json()["result"]
            if not chat.get("is_forum"):
                return [], ["Topics are off in this group: Group settings → Topics → on, then try again"]
        except Exception as e:
            print("[telegram] getChat failed:", repr(e)[:100])
        made, problems = [], []
        for key, (name, _) in TOPICS.items():
            if self.topic_id(key):
                continue
            try:
                r = requests.post(self._url("createForumTopic"), data={"chat_id": self.group_id, "name": name},
                                  timeout=15).json()
            except Exception as e:
                problems.append(f"{name}: {repr(e)[:80]}")
                continue
            if not r.get("ok"):
                problems.append(f"{name}: {r.get('description', 'failed')}")
                if "not enough rights" in str(r.get("description", "")).lower() or "forum" in str(r.get("description", "")).lower():
                    problems[-1] += " (give me the admin right 'Manage topics')"
                    break                                                   # same answer for every topic
                continue
            self.learned.setdefault("names", {})[name] = r["result"]["message_thread_id"]
            made.append(name)
        if made:
            self._save_learned()
        return made, problems

    def _save_learned(self):
        if not self.topics_file:
            return
        try:
            os.makedirs(os.path.dirname(self.topics_file), exist_ok=True)
            tmp = self.topics_file + ".part"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(self.learned, f, ensure_ascii=False, indent=1)
            os.replace(tmp, self.topics_file)
        except Exception as e:
            print("[telegram] could not save topics:", repr(e)[:100])

    def learn(self, m):
        """From the owner's message in a group: the group id, and the topic's name -> thread id."""
        chat = m.get("chat") or {}
        changed = False
        if not self.group_id or str(chat.get("id")) == str(self.learned.get("group")):
            if self.learned.get("group") != chat.get("id") and not self.fixed.get("group"):
                self.learned["group"] = chat.get("id")
                changed = True
                print(f"[telegram] group learned: {chat.get('title')!r} ({chat.get('id')})")
        service = m.get("forum_topic_created") or m.get("forum_topic_edited")      # a topic made or renamed
        created = service or (m.get("reply_to_message") or {}).get("forum_topic_created") or {}
        thread = m.get("message_thread_id") if (m.get("is_topic_message") or service) else None
        name = created.get("name")
        if thread and name and (self.learned["names"].get(name) != thread):
            self.learned["names"] = {k: v for k, v in self.learned["names"].items() if v != thread}   # renamed
            self.learned["names"][name] = thread
            changed = True
            print(f"[telegram] topic learned: {name!r} -> {thread}")
        if changed:
            self._save_learned()

    # ---- plain ----------------------------------------------------------
    def send(self, text):
        """Lists are sent as a styled card automatically; prose (greetings, wishes) stays plain."""
        h = beautify(text) if text and text.strip() else None
        if h:
            return self.send_html(h, text)
        return self._send_plain(text)

    def _send_plain(self, text, dests=None):
        if not text or not text.strip():
            print("[telegram] refused: empty text")
            return False
        for d in dests or self._dests():
            self._copy_question(d)
            for i in range(0, len(text), 4000):
                r = requests.post(self._url("sendMessage"), data={**d, "text": text[i:i + 4000]}, timeout=20)
                r.raise_for_status()
        print(f"[telegram] sent {len(text)} chars")
        return True

    def send_file(self, path, caption=""):
        for d in self._dests():
            self._copy_question(d)
            with open(path, "rb") as f:
                r = requests.post(self._url("sendDocument"), data={**d, "caption": caption[:1024]},
                                  files={"document": f}, timeout=60)
            r.raise_for_status()

    def send_photo(self, photo, caption=""):
        """photo: an https URL (Telegram fetches it) or a local path. Caption in HTML. -> True if sent."""
        ok = True
        for d in self._dests():
            self._copy_question(d)
            data = {**d, "caption": caption[:1024], "parse_mode": "HTML"}
            if str(photo).startswith(("http://", "https://")):
                r = requests.post(self._url("sendPhoto"), data={**data, "photo": photo}, timeout=30)
            else:
                with open(photo, "rb") as f:
                    r = requests.post(self._url("sendPhoto"), data=data, files={"photo": f}, timeout=60)
            if not r.ok:
                print("[telegram] photo failed:", r.status_code, r.text[:150])
                ok = False
        return ok

    def download(self, file_id):
        """A file you sent to the bot -> bytes (Bot API limit: 20 MB)."""
        r = requests.get(self._url("getFile"), params={"file_id": file_id}, timeout=20)
        r.raise_for_status()
        path = r.json()["result"]["file_path"]
        f = requests.get(f"{self.api}/file/bot{self.token}/{path}", timeout=60)
        f.raise_for_status()
        return f.content

    # ---- styled ---------------------------------------------------------
    def send_html(self, body, plain=None):
        if not body or not body.strip():
            print("[telegram] refused: empty text")
            return False
        ok = True
        for d in self._dests():
            self._copy_question(d)
            try:
                for part in _chunks(body):
                    r = requests.post(self._url("sendMessage"), data={
                        **d, "text": part, "parse_mode": "HTML",
                        "link_preview_options": json.dumps({"is_disabled": True})}, timeout=20)
                    r.raise_for_status()
            except Exception as e:
                print("[telegram] html failed, sending plain:", repr(e)[:120])
                ok = self._send_plain(plain or plain_of(body), [d]) and ok
        print(f"[telegram] sent html, {len(body)} chars")
        return ok

    def send_status(self, text):
        """A short 'working on it' line; returns its message id so it can be deleted when the answer is out."""
        try:
            r = requests.post(self._url("sendMessage"), data={**self._dest(), "text": text,
                                                             "disable_notification": "true"}, timeout=10)
            return (r.json().get("result") or {}).get("message_id")
        except Exception as e:
            print("[telegram] status failed:", repr(e)[:100])
            return None

    def send_widget(self, html_text, caption=""):
        doc = widget_doc(html_text)
        packed = len(zlib.compress(doc.encode("utf-8"), 9))
        if len(doc.encode("utf-8")) > WIDGET_MAX_RAW or packed > WIDGET_MAX_PACKED:
            raise ValueError(f"widget too large ({packed} B packed)")
        # VERIFY the parameter names against the Bot API 10.4 beta (scripts/conformance/test-bot.ts in widget-sandbox)
        r = requests.post(self._url("sendWidget"), json={
            **self._dest(), "html": doc, "width": 0, "height": 0, "caption": caption[:1024]}, timeout=20)
        data = r.json()
        if not data.get("ok"):
            raise RuntimeError(data.get("description", "sendWidget failed"))
        return True

    def send_styled(self, title, sections=(), footer="", icon="✨", intro=""):
        h, plain = card(title, sections, footer, icon, intro)
        # a widget's caption is the fallback on clients that cannot render it, so it must hold the whole text
        if self.widgets and len(plain) <= 1000:
            try:
                return self.send_widget(h, caption=plain)
            except Exception as e:
                print("[telegram] widget failed, sending html:", repr(e)[:120])
        return self.send_html(h, plain)

    def send_pretty(self, text, kind=None):
        """Any text in a titled quote block. Long text goes out plain."""
        text = (text or "").strip()
        if not text:
            return False
        if len(text) > 3500:
            return self._send_plain(text)
        icon, title = STYLES.get(kind, ("💬", "Linda"))
        return self.send_html(f"<b>{icon} {esc(title)}</b>\n\n<blockquote>{esc(text)}</blockquote>", text)

    # ---- bot menu / typing indicator --------------------------------------
    def set_commands(self, commands):
        """commands: [(name, description)] -> the "/" menu in the chat."""
        try:
            r = requests.post(self._url("setMyCommands"), json={
                "commands": [{"command": c, "description": d} for c, d in commands]}, timeout=15)
            r.raise_for_status()
        except Exception as e:
            print("[telegram] setMyCommands failed:", repr(e)[:100])

    def typing(self):
        try:
            requests.post(self._url("sendChatAction"), data={**self._dest(), "action": "typing"}, timeout=5)
        except Exception:
            pass

    # ---- deleting (used to remove PINs from the chat) -----------------------
    def delete_message(self, message_id, chat_id=None):
        chat_id = chat_id or (getattr(_where, "origin", None) or (None,))[0] or self.chat_id
        try:
            requests.post(self._url("deleteMessage"),
                          data={"chat_id": chat_id, "message_id": message_id}, timeout=10)
        except Exception as e:
            print("[telegram] delete failed:", repr(e)[:100])

    def delete_later(self, message_id, delay=5):
        """Delete one of the user's messages after `delay` seconds."""
        if message_id:
            chat = (getattr(_where, "origin", None) or (self.chat_id,))[0]       # the timer thread has no origin
            t = threading.Timer(delay, self.delete_message, args=(message_id, chat))
            t.daemon = True
            t.start()

    # ---- incoming -------------------------------------------------------
    # ---- buttons -----------------------------------------------------------
    def send_buttons(self, html_text, buttons, chat_id=None, here=False, plain=False, silent=False):
        """A message with inline buttons, in the private chat (here=True: where the user wrote, a group topic too).
        buttons: [[(label, data), ...], ...] (data <= 64 bytes). -> message id or None."""
        kb = {"inline_keyboard": [[{"text": t, "callback_data": d} for t, d in row] for row in buttons]}
        dest = self._dest() if here and not chat_id else {"chat_id": chat_id or self.chat_id}
        extra = {} if plain and not buttons else {"reply_markup": json.dumps(kb)}   # plain: no keyboard at all
        if silent:
            extra.update(SILENT)
        try:
            r = requests.post(self._url("sendMessage"), data={
                **dest, **extra, "text": html_text[:4000], "parse_mode": "HTML",
                "link_preview_options": json.dumps({"is_disabled": True})},
                timeout=20).json()
            return (r.get("result") or {}).get("message_id")
        except Exception as e:
            print("[telegram] buttons failed:", repr(e)[:120])
            return None

    def edit_message(self, chat_id, message_id, html_text, buttons=None):
        """Replaces a message's text and removes its buttons (after Approve / Decline), or puts new ones."""
        extra = {"reply_markup": json.dumps({"inline_keyboard": [[{"text": t, "callback_data": d} for t, d in row]
                                                                 for row in buttons]})} if buttons else {}
        try:
            requests.post(self._url("editMessageText"), data={
                "chat_id": chat_id, "message_id": message_id, "text": html_text[:4000], "parse_mode": "HTML",
                "link_preview_options": json.dumps({"is_disabled": True}), **extra}, timeout=20)
        except Exception as e:
            print("[telegram] edit failed:", repr(e)[:120])

    def answer_button(self, callback_id, text=""):
        try:
            requests.post(self._url("answerCallbackQuery"), data={"callback_query_id": callback_id, "text": text[:190]},
                          timeout=10)
        except Exception:
            pass

    def listen(self, on_text, on_file=None, on_voice=None, on_button=None):
        """Long-poll in a daemon thread. Only messages from your own chat id get through: text (or a file's caption)
        to on_text(text); a document to on_file(name, file_id) first, if given (True = handled, caption ignored)."""
        state = os.path.join(os.path.dirname(self.topics_file), "telegram_offset.json") if self.topics_file else None

        def skip_backlog():
            try:
                r = requests.get(self._url("getUpdates"), params={"offset": -1, "timeout": 0}, timeout=15).json()
                res = r.get("result") or []
                if res:
                    self._offset = res[-1]["update_id"] + 1
            except Exception as e:
                print("[telegram] backlog check failed:", repr(e)[:100])

        def start():
            """Messages sent while Linda was off are handled now: start after the last one handled (saved after
            each message). Only the very first start, with nothing saved yet, skips what is waiting."""
            try:
                with open(state, encoding="utf-8") as f:
                    self._offset = int(json.load(f)["next"])
                print(f"[telegram] picking up messages sent while I was off (from update {self._offset})")
            except Exception:
                skip_backlog()
                save()

        def done(update_id):
            self._offset = update_id + 1
            save()

        def save():
            if state:
                try:
                    with open(state + ".part", "w", encoding="utf-8") as f:
                        json.dump({"next": self._offset}, f)
                    os.replace(state + ".part", state)
                except Exception as e:
                    print("[telegram] could not save the offset:", repr(e)[:100])

        def loop():
            start()
            old = 0
            while True:
                try:
                    r = requests.get(self._url("getUpdates"), params={
                        "offset": self._offset, "timeout": 25, "allowed_updates": json.dumps(["message", "callback_query"])},
                        timeout=40).json()
                    for u in r.get("result") or []:
                        done(u["update_id"])                    # saved first: a message that crashes is not retried
                        cb = u.get("callback_query")
                        if cb:                                  # a button press: only yours counts
                            if str((cb.get("from") or {}).get("id")) == str(self.chat_id) and on_button:
                                msg = cb.get("message") or {}
                                try:
                                    reply = on_button(cb.get("data") or "", (msg.get("chat") or {}).get("id"),
                                                      msg.get("message_id"))
                                    self.answer_button(cb.get("id"), reply or "")
                                except Exception as e:
                                    print("[telegram] button handler failed:", repr(e)[:150])
                                    self.answer_button(cb.get("id"), "That didn't work, see /status")
                            continue
                        m = u.get("message") or {}
                        if m.get("date") and time.time() - m["date"] > BACKLOG_MAX_AGE:
                            old += 1                            # too old to act on now (a "+50000" from 2 days ago)
                            continue
                        chat = m.get("chat") or {}
                        if str(chat.get("id")) == str(self.chat_id):
                            _where.origin = (self.chat_id, None)    # private chat: replies here + the group topic
                        elif chat.get("type") in ("group", "supergroup") and \
                                str((m.get("from") or {}).get("id")) == str(self.chat_id):
                            self.learn(m)                           # only YOUR messages in a group count
                            if str(chat.get("id")) != str(self.group_id):
                                continue                            # another group you are in: ignored
                            _where.origin = (chat.get("id"), m.get("message_thread_id") if m.get("is_topic_message")
                                             else None)
                        else:
                            continue
                        _where.copied = set()
                        _where.question = (m.get("message_id"), m.get("text") or m.get("caption") or "") \
                            if str(chat.get("id")) == str(self.chat_id) else None
                        r = m.get("reply_to_message") or {}
                        _where.reply = (r.get("text") or r.get("caption") or "") if (r.get("from") or {}).get(
                            "is_bot") else ""                     # replying to one of Linda's messages
                        voice = m.get("voice") or m.get("audio") or {}
                        if voice and on_voice:                  # a voice note: transcribed, then like typed text
                            self.last_message_id = m.get("message_id")
                            try:
                                on_voice(voice.get("file_id"), voice.get("duration") or 0)
                            except Exception as e:
                                print("[telegram] voice handler failed:", repr(e)[:150])
                            continue
                        doc = m.get("document") or {}
                        if not doc and m.get("photo"):          # a photo (a passport, a scan): like a file
                            big = m["photo"][-1]                # Telegram lists the sizes, the largest last
                            doc = {"file_id": big.get("file_id"),
                                   "file_name": f"photo-{time.strftime('%Y%m%d-%H%M%S')}.jpg"}
                        if doc and on_file:
                            try:
                                if on_file(doc.get("file_name") or "", doc.get("file_id"), m.get("caption") or ""):
                                    continue
                            except Exception as e:
                                print("[telegram] file handler failed:", repr(e)[:150])
                        text = (m.get("text") or m.get("caption") or "").strip()   # caption: text sent with a file
                        if text:
                            self.last_message_id = m.get("message_id")
                            try:
                                on_text(text)
                            except Exception as e:
                                print("[telegram] handler failed:", repr(e)[:150])
                    if old:
                        print(f"[telegram] skipped {old} messages older than {BACKLOG_MAX_AGE // 3600} h")
                        try:
                            self._send_plain(f"I was off for a while: {old} message(s) older than "
                                             f"{BACKLOG_MAX_AGE // 3600} hours were not handled. Send them again if "
                                             "they still matter.", [{"chat_id": self.chat_id}])
                        except Exception:
                            pass
                        old = 0
                except Exception as e:
                    print("[telegram] poll error:", repr(e)[:100])
                    time.sleep(5)

        threading.Thread(target=loop, daemon=True).start()