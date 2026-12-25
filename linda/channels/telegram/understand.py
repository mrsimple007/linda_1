"""ONE path for every free-text message (one line or a hundred):

  1. the reader (skills/digest.plan) files what the message holds: tasks, ideas, songs, money, project ideas...
     and lists its questions and its requests to act (a timer, a greeting, a report);
  2. those questions / requests go to the agent loop (brain), which can read everything and use every tool, told
     what is ALREADY saved so it never saves twice;
  3. one card answers it all, in the topic of what was saved, with one undo for the whole message.

A plain question or a greeting skips step 1 (no extra AI call). Before this, one-line messages went to the agent loop
and longer ones to the reader: two AIs with different tools, cards and topic rules, and the bugs came from the seam."""
import datetime
import re
import time

from linda import tools
from linda.channels.telegram.telegram import esc

# a one-line message that only asks or greets: straight to the agent loop
ASKS = re.compile(r"\?\s*$|^\s*(?:what|which|who|whom|whose|when|where|why|how|is|are|do|does|did|can|could|should|"
                  r"show|list|tell|give|find|qancha|qachon|qayerda|nima|kim|qaysi|nega|qanday|сколько|когда|где|"
                  r"что|кто|какие|какой|почему|как|покажи|скажи)\b", re.I)
GREETS = re.compile(r"^\s*(?:hi|hello|hey|salom|assalomu|privet|привет|здравствуй\w*|good (?:morning|night|evening)|"
                    r"thanks?|thank you|rahmat|спасибо|ok|okay|ок|xop|xo'p)\b[\s!.,)]*\w{0,12}[\s!.]*$", re.I)
TOPIC_FILES = ("music", "ideas", "projects", "goals", "reminders", "tasks", "notes")   # here even one line is filed
READ_ONLY_TOOLS = {"recall", "read_reference", "query_data", "finance_report", "client_info", "client_list",
                   "bot_stats", "song_suggest", "web_answer", "chat", "plan", "stats", "birthday_lookup"}


def direct(text, here=None):
    """A one-line question or greeting, not written in a filing topic: no reader call needed."""
    t = (text or "").strip()
    if "\n" in t or len(t) > 220 or here in TOPIC_FILES:
        return False
    if GREETS.match(t):
        return True
    one_sentence = len([x for x in re.split(r"(?<=[.!?])\s+", t) if x.strip()]) == 1   # "Renew X. How many?" files X
    return one_sentence and bool(ASKS.search(t))


def handle(agent, tg, text, where="", here=None, hints=""):
    """True when handled (an answer or a card was sent); False when no AI answered (the caller falls back)."""
    brain = getattr(agent, "brain", None)
    if brain is None or not getattr(brain, "providers", None):
        return False
    from linda.channels.telegram.common import llm_text
    from linda.skills import digest
    plan = None
    if not direct(text, here):
        plan = digest.plan(agent, text, lambda s, u: llm_text(agent, s, u, temp=0, task="reader", accept=_json_ok, json=True),
                           "\n".join(x for x in (where, hints) if x))
    if plan is None and not direct(text, here) and not hints.startswith("RETRY"):
        # every model was busy: do not half-do it through the agent loop; keep it and try again in a few minutes
        queue(agent, text, where, here, hints)
        from linda.channels.telegram.telegram import Html
        tg.send_styled("Linda", icon="⏳", intro=Html("The free AI models are busy right now. I'll do this in a few "
                                                      "minutes and answer here."))
        return True
    items = (plan or {}).get("items") or []
    asks = ((plan or {}).get("questions") or []) + ((plan or {}).get("act") or [])
    print(f"[understand] {'direct' if plan is None else f'{len(items)} items, {len(asks)} questions/requests'}: "
          f"{text[:60]!r}")
    if plan is not None:
        _week_due(plan, text, hints)
    held, before = [], [r[1] for r in agent.store.open_tasks()]
    brain.tool_log, agent.card_sent = [], False
    agent.done_files, agent.added_files, agent.done_week = {}, {}, {}
    from linda.channels.telegram.news import muted
    if items:
        with muted(agent, text):
            held = digest.save(agent, brain, text, items)
        if held:
            fc = getattr(agent, "finance_chat", None)
            if fc is not None:
                fc.pending = (held, fc.clock() + 600)        # one "yes" writes them all
        agent._digest = {"ts": time.time(), "items": items, "text": text}
    saved_log = list(brain.tool_log)
    # a tool that answered "error: ... call task_done / call me again with ..." wants a second look: that is the
    # agent loop's job (it reads the instruction and calls the right tool), so those items go there too
    retry = [it for it in items if not it.get("ok") and str(it.get("result", "")).startswith("error")]
    if retry:
        asks = asks + [f"Not saved yet: {it['label']}. The tool said: {str(it['result'])[:400]}" for it in retry]
        for it in retry:
            it["handed_on"] = True
    answer, ok = "", True
    if plan is None or asks or not items:                 # something to answer or do, or nothing to file: the brain
        answer, ok = _converse(agent, brain, text, items, asks, plan is None, hints)
        if not ok and not items:
            return False
    return _card(agent, tg, brain, text, items, held, before, saved_log, answer)


RETRY_EVERY_S, RETRY_FOR_S = 180, 3600


def _json_ok(txt):
    """The reader's answer parses: otherwise the next model is asked (and the broken one is never cached)."""
    from linda.business.finance import json_obj
    return json_obj(txt) is not None


def queue(agent, text, where, here, hints):
    """Keeps a message the AI could not read now (with where it was written), for retry()."""
    import json
    from linda.channels.telegram.telegram import _where
    q = json.loads(agent.store.get("understand:queue") or "[]")
    o = getattr(_where, "origin", None)
    q.append({"text": text, "where": where, "here": here, "hints": hints, "origin": list(o) if o else None,
              "at": time.time(), "tries": 0})
    agent.store.set("understand:queue", json.dumps(q[-20:]))
    print(f"[understand] queued for a retry: {text[:60]!r}")


def retry(agent, tg, now=None):
    """Scheduler: the queued messages, once the AI answers again (every RETRY_EVERY_S, for RETRY_FOR_S)."""
    import json
    from linda.channels.telegram.telegram import _where, restore
    now = now or time.time()
    q = json.loads(agent.store.get("understand:queue") or "[]")
    if not q or now - float(agent.store.get("understand:last_retry") or 0) < RETRY_EVERY_S:
        return 0
    agent.store.set("understand:last_retry", str(now))
    keep, done = [], 0
    for item in q:
        snap = (tuple(item["origin"]) if item.get("origin") else None, [], None, set(), None)
        with restore(snap):
            from linda.channels.telegram.common import llm_text
            from linda.skills import digest
            plan = digest.plan(agent, item["text"], lambda s, u: llm_text(agent, s, u, temp=0, task="reader", accept=_json_ok, json=True),
                               item.get("where", ""))
            if plan is None:                              # still busy
                if now - item["at"] < RETRY_FOR_S:
                    keep.append(item)
                else:
                    from linda.channels.telegram.telegram import Html
                    tg.send_styled("Linda", icon="⚠️", intro=Html("I couldn't read this message for an hour (the "
                                   "free AI models were busy). Please send it again:\n<i>"
                                   + esc(item["text"][:300]) + "</i>"))
                continue
            handle(agent, tg, item["text"], item.get("where", ""), item.get("here"), "RETRY " + item.get("hints", ""))
            done += 1
    agent.store.set("understand:queue", json.dumps(keep))
    _ = _where
    return done


def _week_due(plan, text, hints):
    """A weekly plan: its undated tasks are due this Sunday. Today's plans (after 'what are your plans?'): today."""
    from linda.skills import digest
    week = digest.week_end() if plan.get("week_plan") else digest.week_deadline(text)
    today = str(datetime.date.today())
    for it in plan["items"]:
        due = str(it["args"].get("due") or "")[:10]
        if it["tool"] != "task_add":
            continue
        if week and (not due or due <= today):
            it["args"]["due"] = str(week)                 # models like to put "today" on undated items
        elif "PLANS_TODAY" in hints and not due:
            it["args"]["due"] = today


def _converse(agent, brain, text, items, asks, whole, hints):
    """The agent loop for what the reader did not file. -> (answer text, ok)."""
    hints = hints.replace("RETRY", "").strip()
    from linda.channels.telegram.chat import TG_RULES
    from linda.channels.telegram.news import muted
    from linda.memory import reference
    if whole:                                             # a question or a greeting: the message itself
        prompt, read_only = text, bool(reference.MEM_ASK.search(text)) or bool(ASKS.search(text))
    else:
        saved = "\n".join(f"- {it['label']}" for it in items if it.get("ok")) or "(nothing)"
        todo = "\n".join(f"- {a}" for a in asks) or "(nothing: just reply in one short friendly line)"
        prompt = (f"ALREADY SAVED from this message (never save these again):\n{saved}\n\nANSWER OR DO ONLY THIS:\n"
                  f"{todo}\n\nTHE MESSAGE:\n{text[:6000]}")
        read_only = not (_acts(asks, text) or any(a.startswith("Not saved yet:") for a in asks))   # questions: read only
    try:
        with muted(agent, text) as mute:
            if getattr(agent, "pending_actions", None) and agent.handle_confirmation(text):
                ok = True
            else:
                import threading
                brain.cancel = threading.Event()
                brain.extra_rules = TG_RULES + (" " + hints.replace("PLANS_TODAY", "").strip() if hints else "")
                brain.read_only = read_only
                try:
                    ok = brain._agent_loop(prompt)
                finally:
                    brain.extra_rules, brain.read_only = "", False
        answer = " ".join(mute.lines).strip()
    except Exception as e:
        print("[understand brain]", repr(e)[:200])
        from linda import health
        health.record(agent, "chat AI", e)
        return "", False
    return answer, ok


ACT_WORDS = re.compile(r"\b(set|start|send|write|make|add|create|remind|turn|play|stop|greet|congratulat|"
                       r"qo'?sh|yoz|yubor|eslat|tabrik|o'?chir|yoq|напиши|отправ|добав|постав|включ|выключ)", re.I)


def _acts(asks, text):
    """Some request asks Linda to DO something (so the agent loop may use its writing tools)."""
    return any(ACT_WORDS.search(a) for a in asks)


def _card(agent, tg, brain, text, items, held, before, saved_log, answer):
    from linda.channels.telegram.chat import _remember_turn, _tool_lines
    from linda.channels.telegram.filing import GREET_WORDS, done_files
    from linda.channels.telegram.telegram import items_topic, topic
    from linda.memory import reference
    lines = []
    for i, it in enumerate(items, 1):
        from linda.skills.digest import ICONS
        icon = ICONS.get(it["tool"], "•")
        if it.get("ok"):
            where = reference.where_saved(agent, it["tool"], it["args"]) \
                if it["tool"] not in ("finance_entry", "project_ideas", "project_add", "song_status") else ""
            tail = f" <i>({esc(where)})</i>" if where else ""
            if it["tool"] in ("finance_entry", "project_ideas", "project_add"):
                tail = f" <i>({esc(str(it['result']))})</i>"
            lines.append(f"{i}. {icon} {esc(it['label'])}{tail}")
        elif it.get("handed_on"):                         # passed to the agent loop: its result shows below
            lines.append(f"{i}. ↪️ {esc(it['label'])}")
        else:
            reason = re.split(r"(?<=[.!?])\s", str(it.get("result", "")).replace("error:", "").strip())[0][:100]
            lines.append(f"{i}. ⚠️ {esc(it['label'])}: not saved ({esc(reason)})")
    # what the agent loop changed on top (closed or added tasks, notes, practice...), read back, not as claimed
    after = [r[1] for r in agent.store.open_tasks()]
    filed = {tools._norm(it["args"].get("title") or "") for it in items if it.get("ok")}
    b, a = {tools._norm(x) for x in before}, {tools._norm(x) for x in after}
    extra = [f"☑️ <b>Closed</b>: {esc(x)}" + done_files(agent, x) for x in before if tools._norm(x) not in a]
    extra += [f"➕ <b>Task added</b>: {esc(x)}" + done_files(agent, x, "added_files")
              for x in after if tools._norm(x) not in b and tools._norm(x) not in filed]
    loop_log = brain.tool_log[len(saved_log):] if len(brain.tool_log) >= len(saved_log) else brain.tool_log
    brain.tool_log = loop_log
    extra += _tool_lines(brain, agent)
    brain.tool_log = saved_log + loop_log
    pairs = [(it["tool"], it["args"]) for it in items if it.get("ok")]
    pairs += [(n, a if isinstance(a, dict) else {}) for n, a, _ in loop_log if n not in READ_ONLY_TOOLS]
    if not answer and not lines and not extra:
        answer = "Nothing to save in that." if items == [] else ""
    reply = answer or ("Saved." if lines else "Done.")
    try:
        brain.history = (brain.history + [("user", text), ("model", reply)])[-2 * brain.cfg["brain"]["history_turns"]:]
        _remember_turn(agent, brain, text, reply, lines + extra)
    except Exception as e:
        print("[understand history]", repr(e)[:150])
    if getattr(agent, "card_sent", False) and not lines and not extra:
        return True                                       # a tool already sent its own card (bot stats, clients)
    with topic(tg, items_topic(pairs)):                   # practice -> Piano/Guitar, task -> Tasks...; else General
        if GREET_WORDS.search(text) and not lines and not extra:
            tg.send(reply)                                # a greeting or a wish: plain text, easy to forward
            return True
        sections = []
        if lines:
            n_ok = sum(1 for it in items if it.get("ok"))
            sections.append((f"Saved {n_ok} of {len(items)}" if n_ok or not extra else "Read your message", lines))
        if extra:
            sections.append(("", [x for i, c in enumerate(extra) for x in (([""] if i else []) + [c])]))
        footer = ""
        if lines:
            footer = "Reply undo 3 (or undo 2 5, undo all) to take items back."
        if held:
            footer = f"Company entries ({len(held)}) wait: reply yes to write them, no to drop them.\n" + footer
        tg.send_styled("Linda", sections, icon="🧾" if lines else "💬", footer=footer,
                       intro=answer if (answer and (not lines or len(answer) > 3)) else "")
    return True
