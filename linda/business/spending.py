"""Spending alerts and /spending, from the my_finance sheet (one row per category per month).

Every evening (scheduler 'spending'): a category that is well above its usual (more than RATIO x its average of the
previous 3 months AND at least MIN_EXTRA UZS above it) or past a budget you set (finance.budgets in config.yaml,
{"taxi": 600000}) gets ONE alert that month. /spending [month] shows the month's top categories against the usual."""
import calendar
import datetime as dt
import re

RATIO, MIN_EXTRA, LOOKBACK = 1.5, 100_000, 3


def key(desc):
    """'Electiricity - for December overall' and '... for November overall' are the same category."""
    d = re.sub(r"\b(for )?(january|february|march|april|may|june|july|august|september|october|november|december)\b",
               "", desc.lower())
    d = re.sub(r"\boverall\b|\d+|[^\w\s]", " ", d)
    return re.sub(r"\s+", " ", d).strip()


def by_month(entries):
    """{(year, month): {category key: (amount, a description)}} of the expenses."""
    out = {}
    for e in entries:
        if e["type"] != "expense" or not e.get("amount"):
            continue
        m = out.setdefault((e["date"].year, e["date"].month), {})
        k = key(e["desc"])
        amount, desc = m.get(k, (0, e["desc"]))
        m[k] = (amount + int(e["amount"]), desc)
    return out


def _back(year, month, n):
    d = dt.date(year, month, 1)
    for _ in range(n):
        d = (d - dt.timedelta(days=1)).replace(day=1)
    return d.year, d.month


def usual(months, year, month):
    """{category: average over the LOOKBACK months before} (months without it count as 0)."""
    prev = [months[m] for m in (_back(year, month, i) for i in range(1, LOOKBACK + 1)) if m in months]
    if not prev:                                          # no history yet (only months the sheet has count)
        return {}
    keys = {k for m in prev for k in m}
    return {k: sum(m.get(k, (0,))[0] for m in prev) / len(prev) for k in keys}


def alerts(entries, year, month, budgets=None):
    """-> [(category key, description, this month, usual or None, budget or None)] that deserve an alert."""
    months = by_month(entries)
    now, avg, out = months.get((year, month), {}), usual(months, year, month), []
    budgets = {key(k): int(v) for k, v in (budgets or {}).items()}
    for k, (amount, desc) in now.items():
        u = avg.get(k)
        b = next((v for bk, v in budgets.items() if bk and bk in k), None)
        high = u is not None and u > 0 and amount > RATIO * u and amount - u >= MIN_EXTRA
        over = b is not None and amount > b
        if high or over:
            out.append((k, desc, amount, u if high else None, b if over else None))
    return sorted(out, key=lambda x: -x[2])


def overview(entries, year, month, top=8):
    """-> [(description, this month, usual)] of the month's biggest categories."""
    months = by_month(entries)
    avg = usual(months, year, month)
    now = sorted(months.get((year, month), {}).items(), key=lambda kv: -kv[1][0])[:top]
    return [(desc, amount, int(avg.get(k, 0))) for k, (amount, desc) in now]


def job(agent, today=None):
    """Evening: new alerts for this month, each category at most once a month."""
    import json
    today = today or dt.date.today()
    tg = getattr(agent, "tg", None)
    if tg is None or getattr(agent, "finance", None) is None:
        return True
    entries = agent.finance._adapter("my_finance").read_all()
    budgets = (agent.cfg.get("finance") or {}).get("budgets") or {}
    sent = json.loads(agent.store.get(f"spending:alerted:{today:%Y-%m}") or "[]")
    new = [a for a in alerts(entries, today.year, today.month, budgets) if a[0] not in sent]
    if not new:
        return True
    from linda.business.bot_payments import fmt
    from linda.channels.telegram.telegram import topic
    esc = lambda s: str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    lines = []
    for k, desc, amount, u, b in new:
        why = (f"usually {fmt(int(u))}, now {round(amount / u, 1)}×" if u else "") + \
              (f"{'; ' if u else ''}your budget is {fmt(b)}" if b else "")
        lines.append(f"• <b>{esc(desc)}</b>: {fmt(amount)} UZS <i>({why})</i>")
    with topic(tg, "finance"):
        tg.send_styled("Spending alert", [("", lines)], icon="⚠️",
                       intro=f"{calendar.month_name[today.month]} so far, above your usual:",
                       footer="Budgets: finance.budgets in config.yaml. /spending shows the whole month")
    agent.store.set(f"spending:alerted:{today:%Y-%m}", json.dumps(sent + [a[0] for a in new]))
    return True
