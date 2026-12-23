"""/payments: your bots' payments of the month into the my_finance sheet.

For each bot with payments in config (bot_stats.bots.<bot>.weekly.payments + paid_filter), the month's completed
payments are summed from its database (read-only; amounts are in tiyin, so / 100 = UZS; Simple Slides' referral
bonuses are not money and the paid_filter leaves them out). The month is counted in Tashkent time.

In my_finance each bot has ONE Income row a month, "<bot name> - payment" (as you keep it). That row's Sum is set to
the month's total (it is a total, so it is replaced, not added to); a missing row is added, dated the month's last
day, with the format and dropdown of the row above. /payments undo puts back what was there before."""
import calendar
import datetime as dt
import json
import re
from zoneinfo import ZoneInfo

SHEET = "my_finance"


def month_of(text, today=None):
    """'' -> this month; 'november', '11', '2026-11', 'last month' -> that month. -> (year, month)."""
    today = today or dt.date.today()
    t = (text or "").strip().lower()
    if not t or t in ("this month", "now"):
        return today.year, today.month
    if t in ("last month", "previous month", "o'tgan oy", "прошлый месяц"):
        d = today.replace(day=1) - dt.timedelta(days=1)
        return d.year, d.month
    m = re.fullmatch(r"(\d{4})-(\d{1,2})", t)
    if m:
        return int(m[1]), int(m[2])
    m = re.fullmatch(r"\d{1,2}", t)
    if m and 1 <= int(t) <= 12:
        y = today.year if int(t) <= today.month else today.year - 1
        return y, int(t)
    for i, name in enumerate(calendar.month_name):
        if i and (t.startswith(name.lower()[:3])):
            y = today.year if i <= today.month else today.year - 1
            return y, i
    return None


def bots(cfg):
    """[(key, name, payments table, paid filter)] of the bots whose payments are configured."""
    out = []
    for key, b in ((cfg.get("bot_stats") or {}).get("bots") or {}).items():
        w = b.get("weekly") or {}
        table = w.get("payments")
        if table and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", table):
            out.append((key, b.get("name") or key, table, w.get("paid_filter") or "true"))
    return out


def month_bounds_utc(year, month, tz="Asia/Tashkent"):
    """The month in local time, as naive UTC timestamps (the bots store created_at in UTC without a zone)."""
    z = ZoneInfo(tz)
    start = dt.datetime(year, month, 1, tzinfo=z)
    end = dt.datetime(year + (month == 12), month % 12 + 1, 1, tzinfo=z)
    to_utc = lambda d: d.astimezone(dt.timezone.utc).replace(tzinfo=None)
    return to_utc(start), to_utc(end)


def totals(agent, year, month, run=None):
    """-> [(bot name, number of payments, UZS)] for the month."""
    from linda.business import bot_stats
    svc = None if run else bot_stats.service(agent)
    run = run or svc._run
    tz = ((agent.cfg.get("bot_stats") or {}).get("timezone")) or "Asia/Tashkent"
    a, b = month_bounds_utc(year, month, tz)
    out = []
    for key, name, table, paid in bots(agent.cfg):
        sql = (f"select count(*) as n, coalesce(sum(amount), 0) / 100 as uzs from {table} where {paid} "
               f"and created_at >= '{a:%Y-%m-%d %H:%M:%S}' and created_at < '{b:%Y-%m-%d %H:%M:%S}'")
        cols, rows = run(key, sql)
        r = dict(zip(cols, rows[0]))
        out.append((name, int(r["n"] or 0), int(r["uzs"] or 0)))
    return out


def row_name(bot_name):
    return f"{bot_name} - payment"


def update_sheet(agent, year, month, sums, sheet=None, dry=False):
    """Sets each bot's '<name> - payment' Income row of the month to its total (adds the row when missing).
    dry=True only compares: nothing is written. -> list of {"name", "row", "before", "after", "new"} for what changed
    (or would change); rows already right are left alone."""
    from linda.business.finance import Slot, Tx, a1
    fin = agent.finance
    sheet = sheet or fin._adapter(SHEET)
    vals = sheet.api.get(sheet.id, a1(sheet.tab, "A:D"))
    entries = [e for e in sheet._entries(vals) if e["type"] == "income" and (e["date"].year, e["date"].month) == (year, month)]
    changes = []
    last_day = dt.date(year, month, calendar.monthrange(year, month)[1])
    for name, n, uzs in sums:
        want = row_name(name)
        hit = next((e for e in entries if e["desc"].strip().lower() == want.lower()), None)
        if hit:
            before = int(hit["amount"] or 0)
            if before == uzs:
                continue
            if not dry:
                sheet.api.update(sheet.id, [{"range": a1(sheet.tab, f"C{hit['row']}"), "values": [[uzs]]}])
            changes.append({"name": want, "row": hit["row"], "before": before, "after": uzs, "new": False})
        elif uzs:
            last = sheet._last_row(sheet.api.get(sheet.id, a1(sheet.tab, "A:D")))
            slot = Slot(row=last + 1, copy_from=last if last > sheet.header_rows else None)
            if not dry:
                sheet.write(Tx(sheet=SHEET, type="income", amount=uzs, description=want, date=last_day), slot)
            changes.append({"name": want, "row": slot.row, "before": None, "after": uzs, "new": True})
    if changes and not dry:
        agent.store.set("payments:last", json.dumps({"changes": changes, "month": [year, month]}))
        try:
            fin.sync()                                    # the database mirror of the sheets follows
        except Exception as e:
            print("[payments] sync:", repr(e)[:120])
    return changes


def undo(agent, sheet=None):
    """Puts back the Sum cells (and clears the rows) the last /payments wrote. -> reply text."""
    from linda.business.finance import a1
    rec = json.loads(agent.store.get("payments:last") or "null")
    if not rec:
        return "Nothing from /payments to undo."
    sheet = sheet or agent.finance._adapter(SHEET)
    for c in rec["changes"]:
        rng = a1(sheet.tab, f"A{c['row']}:D{c['row']}") if c["new"] else a1(sheet.tab, f"C{c['row']}")
        cur = sheet.api.get(sheet.id, a1(sheet.tab, f"C{c['row']}:D{c['row']}"))
        row = (list(cur[0]) if cur else []) + ["", ""]
        if str(row[1]).strip().lower() != c["name"].lower() or int(float(row[0] or 0)) != c["after"]:
            return f"Row {c['row']} was changed since (by hand?): I left everything as it is."
        if c["new"]:
            sheet.api.clear(sheet.id, [rng])
        else:
            sheet.api.update(sheet.id, [{"range": rng, "values": [[c["before"]]]}])
    agent.store.set("payments:last", "null")
    try:
        agent.finance.sync()
    except Exception:
        pass
    return "↩️ Undone: the payment rows are back to what they were."


def job(agent, today=None):
    """Nightly (scheduler 'payments'): the current month quietly; on the 1st, the month that just ended, with one
    message. The databases are the truth: the sheet follows them, so nothing is forgotten. -> True when it ran."""
    import calendar as _cal
    if getattr(agent, "finance", None) is None:
        return True
    today = today or dt.date.today()
    months = [(today.year, today.month)]
    if today.day == 1:
        prev = today - dt.timedelta(days=1)
        months.insert(0, (prev.year, prev.month))
    for y, m in months:
        sums = totals(agent, y, m)
        changes = update_sheet(agent, y, m, sums)
        print(f"[payments] {y}-{m:02d}: {len(changes)} rows changed")
        closing = (y, m) != (today.year, today.month)
        tg = getattr(agent, "tg", None)
        if closing and tg is not None:                    # the month is over: one summary
            from linda.channels.telegram.telegram import esc, topic
            lines = [f"• <b>{esc(name)}</b>: {n} payments · {fmt(uzs)} UZS" for name, n, uzs in sums]
            if len(sums) > 1:
                lines.append(f"\n<b>All bots: {sum(n for _, n, _ in sums)} payments · "
                             f"{fmt(sum(u for _, _, u in sums))} UZS</b>")
            with topic(tg, "finance"):
                tg.send_styled(f"Bot payments · {_cal.month_name[m]} {y} (final)", [("", lines)], icon="💰",
                               footer="Written to my_finance. /payments undo takes it back")
    return True


def fmt(n):
    return f"{n:,}".replace(",", " ")
