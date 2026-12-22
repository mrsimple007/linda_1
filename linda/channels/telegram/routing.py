"""Entry point for every Telegram message: pointer pairing, typing status, routing, start_telegram."""
import contextlib
import re
import threading
import time
import os
from linda import tools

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


COPIED_SENDER = re.compile(r"^\s*>?\s*(?:(?:[A-ZА-ЯЁ]\.?\s?){1,3}|[\w' ]{1,30}assistant)\s*:\s*$", re.I)


def _strip_copied_sender(t):
    """Text copied out of Telegram starts with the sender line ('M. A:', 'MrSimple's Assistant:'): drop those lines."""
    lines = t.splitlines()
    while lines and (COPIED_SENDER.match(lines[0]) or not lines[0].strip()):
        lines.pop(0)
    return "\n".join(lines).strip() or t


STATUS = {"stats": "📊 Checking your bots' numbers…", "default": "⏳ Looking into it…"}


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
        n = 0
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


def _handle_text(agent, tg, text):
    with _HANDLE_LOCK:
        return _handle_text_locked(agent, tg, text)


def _handle_text_locked(agent, tg, text):
    t = text.strip()
    quick = t.startswith("/") and t.split()[0].lower() in ("/start", "/help", "/tasks", "/notes", "/clients", "/birthdays")
    from linda.business import bot_stats
    status = None if quick else (STATUS["stats"] if bot_stats.wants_stats(agent, t) else STATUS["default"])
    with _typing(tg, status):
        return _on_telegram_text(agent, tg, text)


def _on_telegram_text(agent, tg, text):
    from linda.channels.telegram.telegram import topic
    fin = _FinanceTopic(agent, tg, topic)
    return _on_text(agent, tg, text, fin, topic)


class _FinanceTopic:
    """Finance replies go to the Finance topic: used around every finance branch below."""
    def __init__(self, agent, tg, topic):
        self.tg, self.topic = tg, topic

    def __enter__(self):
        self.cm = self.topic(self.tg, "finance")
        return self.cm.__enter__()

    def __exit__(self, *a):
        return self.cm.__exit__(*a)


def _on_text(agent, tg, text, money, topic):
    from linda.business.finance import amount_first, phone_like
    t = amount_first(_strip_copied_sender(text.strip()))   # 'name company\n+395000' is an entry
    pend = getattr(agent, "_pointer", None)
    last, agent._last_msg = getattr(agent, "_last_msg", 0), time.time()
    if pend and time.time() - pend[1] < PAIR_WINDOW and not t.startswith("/"):
        agent._pointer = None
        t = f"{pend[0]}\n\n{t}"                              # what the user meant + the thing itself, as ONE request
        print(f"[route] paired with the previous message: {pend[0][:40]!r}")
    elif (_is_pointer(t) and not getattr(agent, "_fin_pending", None)
          and time.time() - last > 120):    # "this" right after a message means that one
        agent._pointer = (t, time.time())
        print(f"[route] pointer message, waiting for what it refers to: {t[:40]!r}")
        return tg.send_styled(S[_lang(agent)]["hint_title"], icon="📎",
                              intro="Okay, send it and I'll take care of it.")
    fc = getattr(agent, "finance_chat", None)
    if fc and fc.awaiting() and fc.matches(t):          # "yes" / "add" / "new" answers a finance question
        reply = fc.handle(t)
        if reply is not None:
            print(f"[route] finance_chat answer: {t[:20]!r}")
            with money:
                return tg.send_styled("Finance", icon="💰", intro=reply)
    if fc and fc.awaiting() and not fc.matches(t):      # "no it is for company finance": the LLM reads the answer
        reply = fc.answer(t)
        if reply is not None:
            print(f"[route] finance_chat answer (llm): {t[:40]!r}")
            with money:
                return tg.send_styled("Finance", icon="💰", intro=reply)
    with money:
        refined = fin_refine(agent, tg, t)               # "November" right after a finance question
    if refined:
        print(f"[route] finance follow-up: {t[:40]!r}")
        return
    pend = getattr(agent, "_fin_pending", None)
    if pend and not _pin_like(t, _fin_pin(agent)):
        agent._fin_pending = None                            # not a PIN: the PIN question is dropped, route normally
    from linda.skills import digest
    which = digest.undo_command(t)
    if which is not None and getattr(agent, "_digest", None):    # "undo 3" / "undo all" after a long message
        print(f"[route] digest undo {which}")
        return tg.send_styled("Undo", icon="↩️", intro="\n".join(digest.undo(agent, which)))
    if not getattr(agent, "_fin_pending", None):
        try:
            from linda.skills import phd
            if phd.telegram_text(agent, tg, t):              # "I applied" after a /norway letter: mark the sheet row
                return
        except Exception as e:
            print("[phd]", repr(e)[:200])
    from linda.channels.telegram.telegram import TOPICS as _TOPICS, replied_to, written_in
    here, reply = written_in(tg), replied_to()
    where = "\n".join(x for x in (f"Written in the topic: {_TOPICS[here][0]}" if here else "",
                                   f"Replying to Linda's message: {reply[:1500]}" if reply else "") if x)
    # in Piano/Guitar, Ideas, Projects, Goals and Reminders even one line is read by the AI, with the topic as a hint
    by_topic = here in ("music", "ideas", "projects", "goals", "reminders", "tasks", "notes") and not t.startswith("/")
    if not getattr(agent, "_fin_pending", None) and (by_topic or digest.is_long(t)) and not TX_ENTRY.match(t):
        from linda.business import clients
        from linda.channels.telegram import understand
        if not clients.looks_like_client(t) and understand.handle(agent, tg, t, where, here):   # client cards: own path
            print(f"[route] {'topic ' + here if by_topic else 'long message'} -> digest ({len(t)} chars)")
            return
    fin = getattr(agent, "finance", None)
    if fin and not getattr(agent, "_fin_pending", None) and not TX_ENTRY.match(t) and not t.startswith("/"):
        entry = fin.as_entry(t)                          # "83000 taxi" (no sign): the LLM says if it is money
        if entry != t:
            print(f"[route] unsigned entry -> {entry[:60]!r}")
            t = entry
    is_tx = bool(TX_ENTRY.match(t)) and not phone_like(t)   # '+395000 Ali' is money, '+998 90 ...' a phone
    if not getattr(agent, "_fin_pending", None) and not is_tx and not t.startswith("/"):
        try:
            from linda.skills import chess_coach
            if chess_coach.telegram_text(agent, tg, t):      # a puzzle answer ("Nf3", "hint") or a Lichess game link
                print(f"[route] chess coach: {t[:40]!r}")
                return
        except Exception as e:
            print("[chess coach]", repr(e)[:200])
    if not getattr(agent, "_fin_pending", None) and not is_tx:   # a PIN reply must reach the finance gate first
        try:
            from linda.business import clients
            if clients.telegram_text(agent, tg, t):          # before finance: "+998 ..." is not an amount
                return
            from linda.business import bot_stats
            if bot_stats.telegram_text(agent, tg, t):        # before finance: "payments in Quizzer" needs no PIN
                return
        except Exception as e:
            print("[clients]", repr(e)[:200])
    with money:
        gated = finance_gate(agent, tg, t)
    if gated:
        print(f"[route] finance gate: {t[:60]!r}")
        return
    if fc:
        with money:
            reply = fc.handle(t)
            if reply is not None:
                print(f"[route] finance_chat (entry/undo/summary): {t[:60]!r}")
                return tg.send_styled("Finance", icon="💰", intro=reply)
    m = re.match(r"^/(\w+)(?:@\w+)?\s*(.*)$", t, re.S)
    if m:
        print(f"[route] command /{m.group(1)}")
        cmd, rest = m.group(1).lower(), m.group(2).strip()
        return _command(agent, tg, cmd, rest)
    print(f"[route] free text -> brain: {t[:60]!r}")
    return _free_text(agent, tg, t)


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
    tg.listen(lambda text: on_telegram_text(agent, tg, text), on_file=lambda name, fid: on_telegram_file(agent, tg, name, fid))


def on_telegram_file(agent, tg, name, file_id):
    """Files sent to the bot. Only .pgn (chess games) for now; anything else goes on as before (its caption)."""
    if not name.lower().endswith(".pgn"):
        return False
    from linda.skills import chess_coach
    with _typing(tg):
        return chess_coach.telegram_file(agent, tg, name, tg.download(file_id))


# names from the sibling modules (imported last, so mutual use works)
from linda.channels.telegram.common import COMMANDS, S, _lang, llm_text  # noqa: E402
from linda.channels.telegram.commands import _command  # noqa: E402
from linda.channels.telegram.chat import _free_text  # noqa: E402
from linda.channels.telegram.finance_gate import _fin_pin, _pin_like, fin_refine, finance_gate  # noqa: E402
