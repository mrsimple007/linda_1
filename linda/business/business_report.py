"""/business [month] and the 1st of each month: how the bots did as a business.

Revenue = each bot's completed payments (bot_payments.totals, from the databases). Costs = the my_finance expense
rows whose description matches business.expense_words (Telegram ads and stars, Railway, Claude...; config.yaml can
change the list). Profit = revenue - costs, with the month before for comparison."""
import calendar
import datetime as dt
import re

WORDS = ["telegram ads", "telegram gram", " gram", "telegram stars", "stars telegram", "railway", "claude",
         "openai", "chatgpt", "gemini", "server", "hosting", "domain", "supabase", "bot reklama",
         "telegram premium", "simple learn", "simple slides", "simple quizzer", "simplequizzer"]


def words(cfg):
    return [w.lower() for w in ((cfg.get("business") or {}).get("expense_words") or WORDS)]


def costs(agent, year, month, entries=None):
    """-> [(description, amount)] of the month's business expenses in my_finance."""
    if entries is None:
        entries = agent.finance._adapter("my_finance").read_all()
    ws = words(agent.cfg)
    out = []
    for e in entries:
        if e["type"] == "expense" and (e["date"].year, e["date"].month) == (year, month):
            low = f" {e['desc'].lower()}"
            if any(w in low for w in ws) and not re.search(r"\bpersonal\b", low):
                out.append((e["desc"], int(e["amount"] or 0)))
    return out


def month(agent, year, mon, entries=None, sums=None):
    from linda.business import bot_payments
    sums = sums if sums is not None else bot_payments.totals(agent, year, mon)
    c = costs(agent, year, mon, entries)
    revenue, spent = sum(u for _, _, u in sums), sum(a for _, a in c)
    return {"sums": sums, "costs": c, "revenue": revenue, "spent": spent, "profit": revenue - spent}


def prev_month(year, mon):
    d = dt.date(year, mon, 1) - dt.timedelta(days=1)
    return d.year, d.month


def card(agent, year, mon, entries=None, now=None, before=None):
    """-> (title, sections, footer) of the month's report (+ the month before for comparison)."""
    from linda.business.bot_payments import fmt
    esc = lambda s: str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    now = now or month(agent, year, mon, entries)
    before = before or month(agent, *prev_month(year, mon), entries)
    pct = lambda a, b: "" if not b else f" ({'+' if a >= b else ''}{round((a - b) * 100 / abs(b))}% vs {calendar.month_abbr[prev_month(year, mon)[1]]})"
    rev = [f"• <b>{esc(n)}</b>: {fmt(u)} UZS · {c} payments" for n, c, u in now["sums"]]
    rev.append(f"<b>Total: {fmt(now['revenue'])} UZS</b>{pct(now['revenue'], before['revenue'])}")
    cost = [f"• {esc(d)}: {fmt(a)}" for d, a in sorted(now["costs"], key=lambda x: -x[1])] or ["• none recorded"]
    cost.append(f"<b>Total: {fmt(now['spent'])} UZS</b>")
    mark = "🟢" if now["profit"] >= 0 else "🔴"
    res = [f"{mark} <b>Profit: {fmt(now['profit'])} UZS</b>{pct(now['profit'], before['profit'])}"]
    if now["revenue"]:
        res.append(f"Costs are {round(now['spent'] * 100 / now['revenue'])}% of revenue")
    title = f"Bots as a business · {calendar.month_name[mon]} {year}"
    return title, [("💵 Revenue", rev), ("💸 Costs (my_finance)", cost), ("📈 Result", res)], \
        "Costs = expenses whose name has Telegram ads, Railway, Claude... (business.expense_words in config.yaml)"


def job(agent, today=None):
    """Daily at 09:00; on the 1st, the month that ended (Finance topic and private chat)."""
    today = today or dt.date.today()
    tg = getattr(agent, "tg", None)
    if today.day != 1 or tg is None or getattr(agent, "finance", None) is None:
        return True
    from linda.channels.telegram.telegram import topic
    y, m = prev_month(today.year, today.month)
    title, sections, foot = card(agent, y, m)
    with topic(tg, "finance"):
        tg.send_styled(title, sections, icon="📊", footer=foot)
    return True
