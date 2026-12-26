"""Entry point for every Telegram message: pointer pairing, typing status, routing, start_telegram."""
import contextlib
import re
import threading
import time
import os
from linda import tools
from linda.channels.telegram.telegram import esc

TX_ENTRY = re.compile(r"^\s*(?:[a-zа-я]{1,10}\s*[:,]\s*)?[+\-\u2212\u2013\u2014]\s*\d", re.I)

PAIR_WINDOW = 300                 # seconds: "I want to apply for this" waits this long for the thing it means
POINTER = re.compile(r"\b(this|that|it|these|bu|shu|buni|shuni|bunga|shunga|это|этот|эту|этого|на это)\b", re.I)


def _is_pointer(t):
    """A short message that points at something not sent yet: 'I wanna apply for this', 'save this', 'buni saqla'."""
    return (len(t) <= 80 and "\n" not in t and not t.startswith("/") and bool(POINTER.search(t))
            and bool(ACT.search(t)) and not DONE_PAST.search(t) and not t.rstrip().endswith("?")
            and not EMAILISH.search(t))


EMAILISH = re.compile(r"@|https?://|\d{3,}")
ACT = re.compile(r"\b(apply|register|sign up|enrol+|participate|save|keep|note|look at|check|read|"
                 r"topshir\w*|ariza|ro'?yxatdan|qatnash\w*|saqla\w*|ko'?rib|o'qib|"
                 r"подать|подам|запиш\w*|сохрани\w*|участв\w*|посмотри)\b", re.I)
DONE_PAST = re.compile(r"\b(did|done|finished|completed|applied|saved|qildim|topshirdim|сделал)\b", re.I)


COPIED_SENDER = re.compile(r"^\s*>?\s*(?:(?:[A-ZА-ЯЁ]\.?\s?){1,3}|[\w' ]{1,30}assistant[\w' -]{0,30})"
                           r"\s*(?:,\s*\[[^\]]{4,40}\])?\s*:\s*$", re.I)   # "M. A:", "> M. A, [24 Dec 2026 at 18:19]:"
MEDIA_MARK = re.compile(r"^\s*(?:🖼|📎|🎥|🎤|📷|🎞)\ufe0f?\s*")   # Telegram's mark for a photo / file in a copy


def _strip_copied_sender(t):
    """Text copied out of Telegram starts with the sender line ('M. A:', 'MrSimple's Assistant:'): drop those lines."""
    lines = t.splitlines()
    while lines and (COPIED_SENDER.match(lines[0]) or not lines[0].strip()):
        lines.pop(0)
    if lines:
        lines[0] = MEDIA_MARK.sub("", lines[0])
    return "\n".join(lines).strip() or t


STATUS = {"stats": "📊 Checking your bots' numbers…", "default": "⏳ Looking into it…", "file": "📎 Reading the file…"}
SLOW_S = 20
SLOW = "⏳ Still on it: the free AI models are slow right now. No need to send it again, I'll answer here."


@contextlib.contextmanager
def _typing(tg, status=None):
    """Telegram shows 'typing…' for 5 s only: repeat it every 4 s. If the answer takes longer than 2 s, also show a
    short status line, and delete it once the answer is out.
    The lock closes a race: when the answer finishes while the status line is still being sent, the id arrives
    after the cleanup ran, so the thread deletes it itself (it used to stay under the answer)."""
    from linda.channels.telegram.telegram import restore, snapshot
    stop, sid, lock, where = threading.Event(), {}, threading.Lock(), snapshot()
    def drop(mid):
        if mid and hasattr(tg, "delete_message"):
            try:
                tg.delete_message(mid)
            except Exception:
                pass
    def keep():
        with restore(where):                        # this thread sends where the message came from
            _keep()

    def _keep():
        n, t0, slow_said = 0, time.time(), False
        while not stop.is_set():
            try:
                tg.typing()
                if n == 0 and status and not stop.wait(2) and hasattr(tg, "send_status"):
                    mid = tg.send_status(status)
                    with lock:
                        late = stop.is_set()
                        if not late:
                            sid["id"] = mid
                    if late:
                        drop(mid)
            except Exception:
                pass
            n += 1
            stop.wait(4 if n > 1 else 2)
            if not slow_said and time.time() - t0 > SLOW_S:
                slow_said = True
                with lock:
                    mid = None if stop.is_set() else sid.get("id")
                if mid and hasattr(tg, "edit_message"):
                    try:
                        tg.edit_message(tg._dest()["chat_id"], mid, SLOW)
                    except Exception:
                        pass
    threading.Thread(target=keep, daemon=True).start()
    try:
        yield
    finally:
        with lock:
            stop.set()
            mid = sid.pop("id", None)
        drop(mid)


_HANDLE_LOCK = threading.RLock()     # a joined long message is delivered from a timer thread


def on_telegram_text(agent, tg, text):
    from linda.skills import digest
    from linda.channels.telegram.telegram import restore, snapshot
    where = snapshot()

    def later(full):                                 # the joined message is handled from a timer thread
        with restore(where):
            return _handle_text(agent, tg, full)
    t = digest.join_parts(text.strip(), later)
    if t is None:
        print(f"[route] part of a long message ({len(text)} chars), waiting for the rest")
        return
    return _handle_text(agent, tg, t)


class _Waiting:
    """How many real messages wait for _HANDLE_LOCK (an eval run lets them go first)."""
    def __init__(self):
        self._n, self._lock = 0, threading.Lock()

    def add(self):
        with self._lock:
            self._n += 1

    def done(self):
        with self._lock:
            self._n = max(0, self._n - 1)

    def count(self):
        return self._n


REAL_WAITING = _Waiting()


def _handle_text(agent, tg, text):
    REAL_WAITING.add()
    try:
        _HANDLE_LOCK.acquire()
    finally:
        REAL_WAITING.done()
    try:
        return _handle_text_locked(agent, tg, text)
    finally:
        _HANDLE_LOCK.release()


def _handle_text_locked(agent, tg, text):
    from linda.channels.telegram import repeat
    text, earlier = repeat.check(agent, text.strip())
    if text is None:                                       # the same long message again: not done twice
        print(f"[route] the same long message as at {earlier}: not done again")
        tg.send(f"You sent this same message at {earlier}, so I didn't do it again. To redo it, send it with the "
                "word again on its first line.")
        return
    t = text.strip()
    quick = t.startswith("/") and t.split()[0].lower() in ("/start", "/help", "/tasks", "/notes", "/clients", "/birthdays")
    from linda.business import bot_stats
    status = None if quick else (STATUS["stats"] if bot_stats.wants_stats(agent, t) else STATUS["default"])
    with _typing(tg, status):
        return _on_telegram_text(agent, tg, text)


def _on_telegram_text(agent, tg, text):
    return route(agent, tg, text)


# ============================ the router ============================
# Every message goes through HANDLERS in priority order; the first that handles it wins. A handler gets a Msg and
# returns True when it handled the message. A few only rewrite the text (pairing "this" with what follows, an
# unsigned amount) and return False. One failing handler is logged and skipped, never stops the others.
# tests/router_test.py holds real messages and the handler that must catch each: run it after any change here.
HANDLERS = []


def handler(priority):
    def add(fn):
        HANDLERS.append((priority, fn.__name__, fn))
        HANDLERS.sort(key=lambda h: h[0])
        return fn
    return add


class Msg:
    """One incoming message and what the handlers need about it."""
    def __init__(self, agent, tg, text):
        from linda.business.finance import amount_first
        from linda.channels.telegram.telegram import TOPICS, replied_to, written_in
        self.agent, self.tg = agent, tg
        self.t = amount_first(_strip_copied_sender(text.strip()))   # 'name company\n+395000' is an entry
        self.here, self.reply = written_in(tg), replied_to()
        self.where = "\n".join(x for x in (f"Written in the topic: {TOPICS[self.here][0]}" if self.here else "",
                                            f"Replying to Linda's message: {self.reply[:1500]}" if self.reply else "")
                                if x)
        self.handled_by = None

    @property
    def fin_pending(self):
        return getattr(self.agent, "_fin_pending", None)

    @property
    def fc(self):
        return getattr(self.agent, "finance_chat", None)

    @property
    def command(self):
        return self.t.startswith("/")

    def is_tx(self):
        from linda.business.finance import phone_like
        return bool(TX_ENTRY.match(self.t)) and not phone_like(self.t)   # '+395000 Ali' is money, '+998 90 ...' a phone

    def money(self):
        from linda.channels.telegram.telegram import topic
        return topic(self.tg, "finance")                  # finance answers go to the Finance topic


def route(agent, tg, text):
    m = Msg(agent, tg, text)
    for _, name, fn in HANDLERS:
        try:
            done = fn(m)
        except Exception as e:
            print(f"[route] {name} failed: {e!r}"[:220])
            from linda import health
            health.record(agent, f"route {name}", e)
            continue
        if done:
            m.handled_by = name
            print(f"[route] {name}: {m.t[:60]!r}")
            return m
    return m


@handler(5)
def lesson_signal(m):
    """'no, that's wrong' after Linda's answer is noted for tonight's lessons; the message itself goes on as usual."""
    from linda.skills import lessons
    if not m.command:
        lessons.on_message(m.agent, m.t, m.tg)
    return False


def job_ad(m):
    """A job / PhD ad, however it came: what he wants is read from the whole message before any other rule. A letter
    wish anywhere → handed on as /letter; 'save' → kept as a note; no clear wish → one-tap question (never a guess)."""
    from linda.skills.applications import intent
    if m.command or m.fin_pending or not intent.is_job_ad(m.t):
        return False
    w = intent.decide(m.t, agent=m.agent)
    ad = intent.ad_text(m.t)
    if w == "letter":
        m.t = "/letter " + ad                              # the letter flow: letter, package, email card
        return False
    if w == "save":
        return _save_ad(m.agent, m.tg, ad)
    import json
    import time
    rid = format(int(time.time() * 1000) % 0xFFFFFFFF, "x")
    m.agent.store.set(f"jobad:{rid}", json.dumps({"ad": ad, "at": time.time()}, ensure_ascii=False))
    first = next((l for l in ad.splitlines() if l.strip()), "")[:90]
    m.tg.send_buttons(f"💼 This looks like a job ad: <i>{esc(first)}</i>\nWhat should I do with it?",
                      [[("✍️ Letter + package", f"ja:l:{rid}"), ("💾 Save the ad", f"ja:s:{rid}"),
                        ("✖ Nothing", f"ja:n:{rid}")]], here=True)
    return True


def _save_ad(agent, tg, ad):
    from linda.memory import reference
    from linda.channels.telegram.news import muted
    with muted(agent, ad):
        reference.save_reference(agent, {"topic": "job ads", "text": ad}, ad)
    first = next((l for l in ad.splitlines() if l.strip()), "")[:90]
    tg.send_buttons(f"💾 Saved the ad in your notes (job ads): <i>{esc(first)}</i>", [], here=True)
    return True


def job_ad_button(agent, tg, data, chat_id, message_id):
    """ja:l / ja:s / ja:n on the 'this looks like a job ad' question."""
    import json
    try:
        _, act, rid = data.split(":", 2)
    except ValueError:
        return ""
    raw = agent.store.get(f"jobad:{rid}")
    if not raw:
        tg.edit_message(chat_id, message_id, "This ad was already handled.")
        return "Done before"
    ad = json.loads(raw)["ad"]
    agent.store.set(f"jobad:{rid}", "")
    if act == "l":
        tg.edit_message(chat_id, message_id, "✍️ Writing the letter and the package…")
        route(agent, tg, "/letter " + ad)
        return "Writing"
    if act == "s":
        tg.edit_message(chat_id, message_id, "💾 Saving the ad…")
        _save_ad(agent, tg, ad)
        return "Saved"
    tg.edit_message(chat_id, message_id, "OK, nothing done with this ad.")
    return "Nothing"


@handler(10)
def pointer(m):
    """'I want to apply for this' + the thing it points at, sent next: one request."""
    pend = getattr(m.agent, "_pointer", None)
    last, m.agent._last_msg = getattr(m.agent, "_last_msg", 0), time.time()
    if pend and time.time() - pend[1] < PAIR_WINDOW and not m.command:
        m.agent._pointer = None
        m.t = f"{pend[0]}\n\n{m.t}"                       # what the user meant + the thing itself, as ONE request
        return False
    if _is_pointer(m.t) and not m.fin_pending and time.time() - last > 120:
        m.agent._pointer = (m.t, time.time())
        m.tg.send_styled(S[_lang(m.agent)]["hint_title"], icon="📎", intro="Okay, send it and I'll take care of it.")
        return True
    return False


@handler(12)
def project_file_reply(m):
    """'Uzbek Europe' as a reply to 'Which project is this file for?': the waiting file is saved there."""
    from linda.skills import project_files
    return project_files.reply(m.agent, m.tg, m.t, m.reply)


@handler(13)
def lesson_edit_reply(m):
    """The new rule, as a reply to 'Reply to this message with the new rule for ...'."""
    from linda.skills import lessons
    return lessons.edit_reply(m.agent, m.tg, m.t, m.reply)


@handler(20)
def finance_answer(m):
    """'yes' / 'add' / 'new' answers Linda's finance question."""
    if m.fc and m.fc.awaiting() and m.fc.matches(m.t):
        reply = m.fc.handle(m.t)
        if reply is not None:
            with m.money():
                m.tg.send_styled("Finance", icon="💰", intro=reply)
            return True
    return False


@handler(21)
def finance_answer_free(m):
    """'no it is for company finance': the LLM reads the answer to a finance question."""
    if m.fc and m.fc.awaiting() and not m.fc.matches(m.t):
        reply = m.fc.answer(m.t)
        if reply is not None:
            with m.money():
                m.tg.send_styled("Finance", icon="💰", intro=reply)
            return True
    return False


@handler(22)
def finance_followup(m):
    """'November' right after a finance question."""
    with m.money():
        return bool(fin_refine(m.agent, m.tg, m.t))


@handler(25)
def drop_pin_question(m):
    """Anything that is not a PIN drops a waiting PIN question (the message is then routed normally)."""
    if m.fin_pending and not _pin_like(m.t, _fin_pin(m.agent)):
        m.agent._fin_pending = None
    return False


@handler(30)
def undo(m):
    """'undo 3' / 'undo all' after a saved message."""
    from linda.skills import digest
    which = digest.undo_command(m.t)
    if which is None or not getattr(m.agent, "_digest", None):
        return False
    batch = getattr(m.agent, "_digest", None) or {}
    labels = [it.get("label", "") for it in batch.get("items") or []]
    m.tg.send_styled("Undo", icon="↩️", intro="\n".join(digest.undo(m.agent, which)))
    from linda.skills import lessons
    lessons.signal(m.agent, "undo", message=batch.get("text", ""), undone=labels,
                   which=str(which))
    return True


@handler(49)
def ai_first(m):
    """Every ordinary message: one AI call reads it with its context and decides what it is for (airoute.py). Exact
    rules ran before this; the old word rules after it run only when no AI answered."""
    from linda.channels.telegram import airoute
    if airoute.exempt(m):
        return False
    d = airoute.decide(m)
    if d is None:                                          # no AI: the rules, an ad still never a client
        return job_ad(m)
    route, target = d["route"], str(d.get("target") or "").strip()
    if route == "letter":
        from linda.skills.applications import intent
        if target and target != "pasted" and len(target) < 80:
            m.t = "/letter " + target
        elif intent.is_job_ad(m.t):
            m.t = "/letter " + intent.ad_text(m.t)
        else:
            m.t = "/letter"                                # the position of the message he replied to
        return False                                       # the letter command: letter, package, email card
    if route == "write":                                   # a short text: about me, a form answer, a short message
        from linda.skills import phd as letters             # phd re-exports the letter functions
        from linda.skills.applications import intent
        if target and target != "pasted" and len(target) < 120:
            what = target
        elif intent.is_job_ad(m.t):
            what = intent.ad_text(m.t)
        else:
            what = letters.target_from_reply(m.agent.cfg, m.reply) if m.reply else ""
        letters.send_short(m.agent, m.tg, m.t, what or "")
        return True
    if route == "applied" and not (target and re.search(r"\d", m.t)):
        return _ask(m, "Which position did you apply for? Write it like: applied 233 (or norway 3).")
    if route in ("interview_prep", "applied"):
        m.t = ("/prep " if route == "interview_prep" else "/applied ") + target
        return False
    if route == "deadlines":
        m.t = "/deadlines"
        return False
    if route == "week":
        m.t = "/week"
        return False
    if route in ("file", "chat"):                          # the usual path: plans and week windows, reader, tools
        _free_text(m.agent, m.tg, m.t)
        return True
    if route == "client":
        from linda.business import clients
        return bool(clients.telegram_text(m.agent, m.tg, m.t))
    say = d.get("say")
    return _ask(m, say if isinstance(say, str) and 3 < len(say) < 500 else
                "I'm not sure what you'd like me to do with this. Can you say it in a few words?")


def _ask(m, question):
    """Linda's question, remembered as a turn so his next message is read with it."""
    m.tg.send(question)
    try:
        from linda.memory import history
        history.log_turn(m.agent.cfg, m.t, "en", [], question, channel="telegram")
    except Exception as e:
        print("[ai-route] could not log the question:", repr(e)[:100])
    return True


@handler(35)
def document_fix(m):
    """'this is the bachelor diploma' as a reply to a 'Saved as' card, or a message naming a stored file: refiled."""
    from linda.skills.applications import documents
    if m.command:
        return False
    names = documents.find_names(m.agent.cfg, m.t)
    if not names and "Saved as" in (m.reply or ""):
        names = documents.find_names(m.agent.cfg, m.reply)
    if not names:
        return False
    from linda.channels.telegram.telegram import Html
    lines = []
    for name in names[:5]:
        kind, _ = documents.classify(m.agent, name, m.t)
        if kind == "other":
            continue
        path = documents.refile(m.agent.cfg, name, kind)
        if path:
            lines.append(f"{esc(name)} → <b>{documents.label(kind)}</b>")
    if not lines:
        return False
    m.tg.send_styled("Documents", icon="📎", intro=Html("Refiled:\n" + "\n".join(lines)), footer="/docs lists them")
    from linda.skills import lessons
    lessons.signal(m.agent, "fix", what="refiled a document Linda had filed", correction=m.t)
    return True


@handler(40)
def applications(m):
    """'applied', 'norway 2 - applied', 'norway 3 interview 20.12': the application sheets."""
    if m.fin_pending:
        return False
    from linda.skills import phd
    return bool(phd.telegram_text(m.agent, m.tg, m.t))


FINANCE_COMMANDS = {"summary", "balance", "finance", "undo"}   # handled by the finance chat (PIN, entries)


@handler(45)
def command_first(m):
    """/payments, /letter, /tasks...: straight to the command, before the money handlers (which read words like
    'payment' and would ask for the PIN). The finance commands go on to the finance handlers."""
    c = re.match(r"^/(\w+)(?:@\w+)?\s*(.*)$", m.t, re.S)
    if not c or c.group(1).lower() in FINANCE_COMMANDS:
        return False
    _command(m.agent, m.tg, c.group(1).lower(), c.group(2).strip())
    return True


@handler(48)
def project_plan(m):
    """A plan typed in Projects (several lines, plan words or dates): kept whole in the project, like a file."""
    from linda.skills import project_files
    if m.fin_pending or m.command or not project_files.typed_plan(m.t, m.here):
        return False
    return bool(project_files.handle_text(m.agent, m.tg, m.t))


@handler(50)
def read_and_file(m):
    """A long message, or anything written in a filing topic (Ideas, Piano/Guitar, Tasks...): the one message path."""
    from linda.business import clients
    from linda.channels.telegram import understand
    from linda.skills import digest
    by_topic = m.here in understand.TOPIC_FILES and not m.command
    if m.fin_pending or not (by_topic or digest.is_long(m.t)) or TX_ENTRY.match(m.t) or clients.looks_like_client(m.t):
        return False
    return bool(understand.handle(m.agent, m.tg, m.t, m.where, m.here))


@handler(42)
def unsigned_amount(m):
    """'83000 taxi' (no sign): the LLM says if it is money, and the text becomes '-83000 taxi'."""
    fin = getattr(m.agent, "finance", None)
    if fin and not m.fin_pending and not TX_ENTRY.match(m.t) and not m.command:
        entry = fin.as_entry(m.t)
        if entry != m.t:
            print(f"[route] unsigned entry -> {entry[:60]!r}")
            m.t = entry
    return False


@handler(41)
def chess(m):
    """A puzzle answer ('Nf3', 'hint') or a Lichess game link."""
    if m.fin_pending or m.is_tx() or m.command:
        return False
    from linda.skills import chess_coach
    return bool(chess_coach.telegram_text(m.agent, m.tg, m.t))


@handler(43)
def clients_text(m):
    """Agency clients (before finance: '+998 ...' is a phone, not an amount)."""
    if m.fin_pending or m.is_tx():
        return False
    from linda.business import clients
    return bool(clients.telegram_text(m.agent, m.tg, m.t))


@handler(81)
def bot_stats(m):
    """Questions about your bots ('payments in Quizzer' needs no PIN)."""
    if m.fin_pending or m.is_tx():
        return False
    from linda.business import bot_stats as stats
    return bool(stats.telegram_text(m.agent, m.tg, m.t))


@handler(44)
def finance_questions(m):
    """Finance questions and the PIN."""
    with m.money():
        return bool(finance_gate(m.agent, m.tg, m.t))


@handler(95)
def finance_entries(m):
    """'+50000 salary', 'undo', '/summary'."""
    if not m.fc:
        return False
    with m.money():
        reply = m.fc.handle(m.t)
        if reply is None:
            return False
        m.tg.send_styled("Finance", icon="💰", intro=reply)
    return True


@handler(100)
def command(m):
    """/tasks, /norway find, /letter..."""
    c = re.match(r"^/(\w+)(?:@\w+)?\s*(.*)$", m.t, re.S)
    if not c:
        return False
    _command(m.agent, m.tg, c.group(1).lower(), c.group(2).strip())
    return True


@handler(200)
def free_text(m):
    """Everything else: the one message path (via chat._free_text: smart home and news first)."""
    _free_text(m.agent, m.tg, m.t)
    return True


def start_telegram(agent, tg):
    if os.getenv("LINDA_TELEGRAM_STANDALONE") == "1" and not getattr(agent, "is_bot", False):
        print("[telegram] слушает отдельный бот, сервер не слушает")
        return

    # 1) finance: entries, undo, /summary (must not depend on the SQL helper)
    try:
        from linda.business.finance import FinanceService
        from linda.business.finance_chat import FinanceChat
        agent.finance = FinanceService.from_config(
            chooser=lambda system, user: llm_text(agent, system, user, temp=0))
        agent.finance_chat = FinanceChat(agent.finance)
    except Exception as e:
        print("[finance] disabled:", repr(e)[:150])

    # 2) general read-only SQL questions (finance, tasks, practice, ...)
    try:
        from linda.business.finance_ask import DataAsk, DOMAINS
        fin = getattr(agent, "finance", None)
        db_path = fin.db_path if fin else str(tools.ROOT / agent.cfg.get("db_path", "linda.db"))
        agent.data_ask = DataAsk(
            db_path,
            llm=lambda system, user: llm_text(agent, system, user, temp=0),
            domains=DOMAINS,
            llm_answer=bool(fin.cfg.get("llm_answer", True)) if fin else True)
    except Exception as e:
        print("[data ask] disabled:", repr(e)[:150])

    tg.set_commands(COMMANDS)
    tg.listen(lambda text: on_telegram_text(agent, tg, text), on_file=lambda name, fid, caption="": on_telegram_file(agent, tg, name, fid, caption),
              on_voice=lambda fid, secs: on_telegram_voice(agent, tg, fid, secs),
              on_button=lambda data, chat, mid: on_telegram_button(agent, tg, data, chat, mid))


def on_telegram_button(agent, tg, data, chat_id, message_id):
    """A button you pressed (only yours reach here). -> the short notice Telegram shows."""
    if data.startswith("rc:"):                              # a receipt: save / cancel
        from linda.business import receipts
        return receipts.button(agent, tg, data, chat_id, message_id)
    if data.startswith("ar:"):                              # which sheet row was the sent application
        from linda.skills import phd
        return phd.applied_button(agent, tg, data, chat_id, message_id)
    if data.startswith("lw:"):                              # a letter waiting on a requirement: write / skip
        from linda.skills import phd
        return phd.letter_button(agent, tg, data, chat_id, message_id)
    if data.startswith("ja:"):                              # a job ad: letter / save / nothing
        return job_ad_button(agent, tg, data, chat_id, message_id)
    if data.startswith("fr:"):                              # a friend follow-up: done / tomorrow
        from linda.skills import friend
        return friend.button(agent, tg, data, chat_id, message_id)
    if data.startswith("sc:"):                              # the self-check: yes / skip / undo fixes
        from linda.skills import selfcheck
        return selfcheck.button(agent, tg, data, chat_id, message_id)
    if data.startswith("ab:"):                              # About me: undo the last rebuild
        from linda.skills import about
        return about.button(agent, tg, data, chat_id, message_id)
    if data.startswith("ev:"):                              # the test set: run / compare / apply
        from linda.skills import evals
        return evals.button(agent, tg, data, chat_id, message_id)
    if data.startswith("ls:"):                              # a lesson: undo / edit
        from linda.skills import lessons
        return lessons.button(agent, tg, data, chat_id, message_id)
    if data.startswith("pf:"):                              # a project file: which project / tasks / undo
        from linda.skills import project_files
        return project_files.button(agent, tg, data, chat_id, message_id)
    if data.startswith("nz:"):                              # a check-in: done / later / letter / applied
        from linda.skills import proactive
        return proactive.nudge_button(agent, tg, data, chat_id, message_id)
    if data.startswith("em:"):                              # application email: approve / draft / decline
        from linda.skills import phd
        return phd.email_button(agent, tg, data, chat_id, message_id)
    return ""


VOICE_MAX_S = 600                       # longer notes: say so instead of tying up the Mac


def on_telegram_voice(agent, tg, file_id, secs=0):
    """A voice note: transcribed on this Mac (local Whisper, nothing leaves it), shown as one line, then handled
    exactly like the same words typed."""
    if secs and secs > VOICE_MAX_S:
        return tg.send(f"🎙 That voice note is {secs // 60} min long; I take up to {VOICE_MAX_S // 60} min. "
                       "Send it in parts, please.")
    with _typing(tg):
        text = transcribe_voice(agent, tg.download(file_id))
    if not text:
        return tg.send("🎙 I couldn't hear any words in that voice note.")
    tg.send(f"🎙 {text}")
    return on_telegram_text(agent, tg, text)


def transcribe_voice(agent, data):
    """OGG/Opus bytes -> text, with the local Whisper model (loaded once)."""
    import subprocess
    import numpy as np
    pcm = subprocess.run(["ffmpeg", "-loglevel", "error", "-i", "pipe:0", "-f", "s16le", "-ac", "1", "-ar", "16000",
                          "pipe:1"], input=data, capture_output=True, timeout=120).stdout
    audio = np.frombuffer(pcm, dtype=np.int16).astype(np.float32) / 32768.0
    if len(audio) < 8000:                                   # under half a second
        return ""
    stt = getattr(agent, "_voice_stt", None)
    if stt is None:
        from linda.voice.stt import STT
        stt = agent._voice_stt = STT({**agent.cfg.get("stt", {}), "language_mode": "fast"})
    text, _ = stt.transcribe(audio, getattr(agent, "lang", None))
    return text.strip()


DOC_WORDS = re.compile(r"\b(doc|document|application|apply|ariza|hujjat|документ)", re.I)


def on_telegram_file(agent, tg, name, file_id, caption=""):
    """Files sent to the bot: .pgn -> the chess coach; any PDF / Word / image sent privately or in PhD & Jobs (or with
    words like 'document') -> your application documents: the AI reads the name, the caption and the first page and
    files it (CV, master's transcript...). Never silently dropped there; wrong kind -> reply with what it is."""
    if name.lower().endswith(".pgn"):
        from linda.skills import chess_coach
        with _typing(tg):
            return chess_coach.telegram_file(agent, tg, name, tg.download(file_id))
    from linda.business import client_docs, clients
    if client_docs.command(caption or ""):               # '<client> tarjima' on a scan: a German draft
        with _typing(tg, STATUS["file"]):
            if client_docs.telegram_file(agent, clients.service(agent), tg, name, file_id, caption):
                return True
    from linda.skills import project_files
    if project_files.wants(tg, name, caption):            # Projects topic, or "...project..." in the caption
        with _typing(tg, STATUS["file"]):
            return project_files.handle(agent, tg, name, file_id, caption)
    from linda.skills.applications import documents
    from linda.channels.telegram.telegram import Html, _where, written_in
    if not documents.is_document(name):
        return False
    origin = getattr(_where, "origin", None)
    private = bool(origin) and str(origin[0]) == str(getattr(tg, "chat_id", ""))
    if not (private or written_in(tg) == "phd" or DOC_WORDS.search(caption or "")):
        return False                                        # a file in another topic: as before
    data = tg.download(file_id)
    if name.startswith("photo-") and documents.kind_of(name, caption) == "other":   # a receipt? (not a passport...)
        from linda.business import receipts
        with _typing(tg):
            r = receipts.read(data, caption)
        if r and r.get("is_receipt"):
            print(f"[receipt] {r.get('amount')} {r.get('currency')} {r.get('shop')!r}")
            receipts.offer(agent, tg, r)
            return True
    with _typing(tg):
        kind, sure = documents.classify(agent, name, caption, data)
    print(f"[documents] {name} ({caption[:40]!r}) -> {kind}{'' if sure else ' (not sure)'}")
    if name.startswith("photo-") and kind == "other" and not DOC_WORDS.search(caption or ""):
        return False                                        # an ordinary photo: its caption goes on as text
    kind, path = documents.save(agent.cfg, name, data, kind=kind)
    shown = path.name.split("__", 1)[1]
    ask = "" if sure and kind != "other" else ("\nI'm not sure about this one: reply to this message with what it is "
                                               "(e.g. \"bachelor diploma\").")
    tg.send_styled("Documents", icon="📎", intro=Html(f"Saved as <b>{documents.label(kind)}</b>: {esc(shown)}{ask}"),
                   footer="Wrong? Reply to this message with what it is. /docs lists them")
    return True


# names from the sibling modules (imported last, so mutual use works)
from linda.channels.telegram.common import COMMANDS, S, _lang, llm_text  # noqa: E402
from linda.channels.telegram.commands import _command  # noqa: E402
from linda.channels.telegram.chat import _free_text  # noqa: E402
from linda.channels.telegram.finance_gate import _fin_pin, _pin_like, fin_refine, finance_gate  # noqa: E402
