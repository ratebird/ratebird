"""Daily Ratebird alert emails, sent one subscriber at a time through Buttondown.

Reads each confirmed subscriber's signup answers (Buttondown metadata, set by the
alerts form on the site), compares them with today's data.json, internet.json and
isp_zips.json, and sends:

  * welcome      the first run after someone confirms
  * update       then one email every 7 days ("weekly", default) or 30 days ("monthly"),
                 even when nothing changed: electric/gas offers that beat their rate
                 (at least MIN_SAVE cheaper), cheaper internet plans at their speed,
                 new providers in their ZIP, and contract/promo reminders that fall
                 before the next update

Everything for one subscriber goes in ONE email. When we last emailed them and which
reminders went out is kept in their own metadata (keys starting rb_). Buttondown's free plan has no automations or segments, so this job
does the work and uses the API's "send this email to this subscriber" call.

Modes (ALERTS_MODE): off, dry-run (default: count only, send nothing),
test (send only to the Buttondown subscriber IDs in ALERTS_TEST_IDS, every
section shown, state not saved), live. Logs never print addresses or answers: the repo is public.

    python scripts/alerts.py                 # needs BUTTONDOWN_API_KEY
    python scripts/alerts.py --preview out/  # sample emails from fake subscribers, no API
"""
import datetime as dt
import html
import json
import os
import pathlib
import sys
import time
import re
import urllib.error
import urllib.parse
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parent.parent
API = "https://api.buttondown.com/v1"
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import site_url  # noqa: E402
SITE = site_url.base()
USAGE = {"electric": 900, "gas": 70}        # typical Ohio home, same as the site
UNIT = {"electric": "kWh", "gas": "ccf"}
MIN_TERM = 6             # fixed offers shorter than this are left out, like the site's "lowest fixed" box
MIN_SAVE = 0.03          # an offer must be at least 3% below the rate we compare to
MIN_DAYS = 7             # "weekly" update: one email every 7 days
MONTHLY_DAYS = 30        # "monthly" summary: one email every 30 days
NET_MIN_SAVE = 5         # internet plan must be at least $5/month cheaper
CONTRACT_DAYS = 42       # contract reminder: 6 weeks before the end month
PROMO_DAYS = 30          # promo reminder: about a month before
DISCLOSURE = ("Ratebird is independent. No supplier or provider in this email pays us, "
              "and we never share your email with them.")
FOOTER = ("Energy prices come from PUCO's Apples to Apples chart; internet prices are providers' advertised "
          "prices. Savings are estimates (energy: supply only), not guarantees. Always check the price, "
          "contract length and fees on the company's own site before you sign up.")


# ---------------------------------------------------------------- data

def load():
    d = json.loads((ROOT / "data.json").read_text())
    net = json.loads((ROOT / "internet.json").read_text())
    isp = json.loads((ROOT / "isp_zips.json").read_text())
    zips = json.loads((ROOT / "zips.json").read_text())
    return d, net, isp, zips


def short(name):
    return name.split(" (")[0]


OLD_NAMES = {"centerpoint energy ohio": "National Fuel (formerly CenterPoint)", "aep ohio": "Ohio Power (AEP Ohio)"}  # AEP Ohio = Ohio Power Company on bills since Oct 2026
  # CenterPoint Ohio became National Fuel on 2026-10-01


def find_utility(d, cat, name, zip_, zips):
    us = [u for u in d["utilities"] if u["cat"] == cat]
    name = OLD_NAMES.get((name or "").lower(), name)
    if name:
        for u in us:
            if short(u["name"]).lower() == name.lower() or u["name"].lower() == name.lower():
                return u
    z = zips.get(zip_ or "")
    if z and z.get("e" if cat == "electric" else "g"):
        first = z["e" if cat == "electric" else "g"][0]
        for u in us:
            if u["name"] == first:
                return u
    return None


def parse_rate(cat, u, raw):
    """The rate the person typed, in $ per kWh or ccf; None means use the standard price."""
    try:
        r = float(str(raw).replace("$", "").replace(",", "").strip())
    except ValueError:
        return None
    if r <= 0:
        return None
    if cat == "electric" and r > 1:        # typed cents, like 13.9
        r /= 100
    if cat == "gas" and "Enbridge" in u["name"] and r > 1.5:   # typed per Mcf
        r /= 10
    return r


def eff(o, cat):
    return o["p"] + (o.get("fee") or 0) / USAGE[cat]


def energy_offers(u, cat, otype, compare):
    want = {"fixed": {"Fixed"}, "variable": {"Variable"}}.get(otype, {"Fixed", "Variable"})
    out = [o for o in u["offers"] if o["t"] in want and not o.get("intro") and not o.get("bundle")
           and not (o["t"] == "Fixed" and (o.get("term") or 0) < MIN_TERM)
           and eff(o, cat) <= compare * (1 - MIN_SAVE)]
    out.sort(key=lambda o: (eff(o, cat), -o.get("term", 0)))
    seen, best = set(), []          # one offer per supplier, so the list isn't one company three times
    for o in out:
        k = " ".join(o["s"].split()).lower()
        if k not in seen:
            seen.add(k)
            best.append(o)
    return best


def zip_providers(net, isp, zip_):
    """Providers the FCC lists in a ZIP, merged by brand like the Internet tab."""
    zd = isp["zips"].get(zip_ or "")
    if not zd:
        return {}
    seen = {}
    for brand, tech, down, share in zd["p"]:
        b = brand.lower()
        pr = next((p for p in net["providers"] if any(m in b for m in p["match"])), None)
        key = pr["name"] if pr else brand
        kind = "5G home" if pr and pr["kind"] == "5G home" and tech == "Fixed wireless" else tech
        r = seen.setdefault(key, {"name": key, "pr": pr, "kinds": set(), "share": 0})
        r["kinds"].add(kind)
        r["share"] = max(r["share"], share)
    return seen


def net_plans(prov, speed, pay):
    out = []
    for r in prov.values():
        if not r["pr"]:
            continue
        for p in r["pr"]["plans"]:
            if p.get("kind") and p["kind"] not in r["kinds"]:
                continue
            if p["down"] >= (speed or 0) and pay and p["price"] <= pay - NET_MIN_SAVE:
                out.append({**p, "prov": r["name"], "url": r["pr"]["url"]})
    return sorted(out, key=lambda p: (p["price"], -p["down"]))


def pname(p):
    n = p["name"]
    return n if n.lower().startswith(p["prov"].split()[0].lower()) else f'{p["prov"]} {n}'


def month_start(ym):
    try:
        y, m = map(int, ym.split("-")[:2])
        return dt.date(y, m, 1)
    except (ValueError, AttributeError):
        return None


# ---------------------------------------------------------------- email text

def money(x, cents=False):
    return f"${x:,.2f}" if cents else f"${round(x):,}"


def per(cat, x):
    return f"${x:.4f}/{UNIT[cat]}" if cat == "electric" else f"${x:.3f}/{UNIT[cat]}"


# Email HTML. Inline styles and tables only, so it looks right in Gmail, Outlook and phones.
BLUE, SLATE, RED, INK, MUT, LINE, PANEL = "#2B76BD", "#2C3A47", "#E63946", "#1a1a1a", "#5e5e5e", "#e3e6ea", "#f4f6f8"
FONT = "font-family:-apple-system,Segoe UI,Roboto,Helvetica,Arial,sans-serif"
# The branded header image; the push test points this at the branch copy before it is on the site.
HEADER_IMG = os.environ.get("EMAIL_HEADER_IMG") or SITE + "email-header-v2.png"
e = html.escape


def button(label, url, color=BLUE):
    # "Bulletproof" button: colour on the cell (bgcolor too), white text set on both the link and an inner
    # span, because Gmail and Buttondown's template restyle plain links (the label came out blue on blue).
    return (f'<table role="presentation" border="0" cellpadding="0" cellspacing="0" style="margin:16px 0 4px"><tr>'
            f'<td align="center" bgcolor="{color}" style="background-color:{color};border-radius:8px;mso-padding-alt:12px 22px">'
            f'<a href="{e(url)}" target="_blank" style="display:inline-block;padding:12px 22px;{FONT};font-size:16px;'
            f'font-weight:700;line-height:20px;color:#ffffff !important;text-decoration:none;border-radius:8px;'
            f'background-color:{color}"><span style="color:#ffffff;text-decoration:none">{e(label)}</span></a>'
            f'</td></tr></table>')


def big(label, value, sub=""):
    # divs, not p: the newsletter template sets its own paragraph sizes and shrank the headline
    return (f'<div style="margin:0;{FONT};font-size:13px;font-weight:700;letter-spacing:.04em;text-transform:uppercase;color:{MUT}">{e(label)}</div>'
            f'<div style="margin:2px 0 0;{FONT};font-size:34px;line-height:40px;font-weight:800;color:{RED}">{e(value)}</div>'
            + (f'<div style="margin:2px 0 0;{FONT};font-size:14px;color:{MUT}">{e(sub)}</div>' if sub else ""))


def compare_table(rows):
    """rows: (label, value, highlight). Two columns, stacks fine on phones."""
    tr = "".join(
        f'<tr><td style="padding:9px 12px;border-top:1px solid {LINE};{FONT};font-size:14px;color:{MUT}">{e(a)}</td>'
        f'<td style="padding:9px 12px;border-top:1px solid {LINE};{FONT};font-size:15px;text-align:right;'
        f'font-weight:{800 if h else 600};color:{BLUE if h else INK}">{e(b)}</td></tr>' for a, b, h in rows)
    return (f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="margin:14px 0 0;'
            f'border:1px solid {LINE};border-radius:10px;border-collapse:separate;background:#ffffff">{tr}</table>')


def offer_table(top, rows):
    """Stacked comparison like the site: what you pay on top, then each offer with a Switch link."""
    tr = (f'<tr><td style="padding:10px 12px;{FONT};font-size:14px;color:{MUT}">{e(top[0])}</td>'
          f'<td style="padding:10px 12px;{FONT};font-size:15px;font-weight:700;text-align:right;color:{INK};white-space:nowrap">{e(top[1])}</td></tr>')
    for i, (name, detail, price, save, url) in enumerate(rows):
        bg = "#eaf3fc" if i == 0 else "#ffffff"
        badge = (f'<span style="display:inline-block;margin:0 0 3px;padding:1px 7px;border-radius:999px;background:{BLUE};'
                 f'color:#fff;font-size:11px;font-weight:700;text-transform:uppercase;letter-spacing:.04em">Best</span><br>') if i == 0 else ""
        sw = f'<br><a href="{e(url)}" style="color:{BLUE};font-weight:700;text-decoration:none">Switch &rarr;</a>' if url else ""
        tr += (f'<tr style="background:{bg}"><td style="padding:10px 12px;border-top:1px solid {LINE};{FONT};font-size:14px;line-height:1.35;color:{INK}">'
               f'{badge}<b>{e(name)}</b><br><span style="font-size:12px;color:{MUT}">{e(detail)}</span></td>'
               f'<td style="padding:10px 12px;border-top:1px solid {LINE};{FONT};font-size:15px;line-height:1.35;text-align:right;vertical-align:top;white-space:nowrap">'
               f'<b style="color:{BLUE}">{e(price)}</b><br><span style="font-size:12px;color:{RED};font-weight:700">{e(save)}</span>{sw}</td></tr>')
    return (f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="margin:14px 0 0;'
            f'border:1px solid {LINE};border-radius:10px;border-collapse:separate;overflow:hidden;background:#ffffff">{tr}</table>')


def bullets(items):
    li = "".join(f'<li style="margin:0 0 8px">{x}</li>' for x in items)
    return f'<ul style="margin:12px 0 0;padding-left:20px;{FONT};font-size:14px;line-height:1.45;color:{INK}">{li}</ul>'


def card(title, inner, tag=""):
    t = (f'<p style="margin:0 0 6px;{FONT};font-size:12px;font-weight:700;letter-spacing:.05em;text-transform:uppercase;color:{BLUE}">{e(tag)}</p>'
         if tag else "")
    return (f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="margin:0 0 18px;'
            f'background:{PANEL};border-radius:14px"><tr><td style="padding:20px 20px 18px">{t}'
            f'<h2 style="margin:0 0 12px;{FONT};font-size:20px;line-height:1.25;color:{SLATE}">{e(title)}</h2>{inner}</td></tr></table>')


def small_link(label, url):
    return f'<p style="margin:10px 0 0;{FONT};font-size:14px"><a href="{e(url)}" style="color:{BLUE};font-weight:600">{e(label)} &rarr;</a></p>'


def para(t):
    return f'<p style="margin:0 0 10px;{FONT};font-size:15px;line-height:1.5;color:{INK}">{t}</p>'


def money(x, cents=False):
    return f"${x:,.2f}" if cents else f"${round(x):,}"


def per(cat, x):
    return f"${x:.4f}/{UNIT[cat]}" if cat == "electric" else f"${x:.3f}/{UNIT[cat]}"


def terms(o):
    return ", ".join([f'{o["term"]} months' if o.get("term") else "month to month",
                      f'{money(o["etf"])} cancel fee' if o.get("etf") else "no cancel fee",
                      f'{money(o["fee"], True)} monthly fee' if o.get("fee") else "no monthly fee"])


def short_term(o):
    return o["t"] == "Fixed" and 1 <= (o.get("term") or 0) < 12


def saving(o, cat, cmp_):
    """(amount, 'a year' | 'over the N-month term'): short fixed contracts can only save for their term."""
    m = (cmp_ - eff(o, cat)) * USAGE[cat]
    return (m * o["term"], f'over the {o["term"]}-month term') if short_term(o) else (m * 12, "a year")


def sname(o):
    return " ".join(o["s"].split())


def std_ended(u, today):
    """The end date when this standard price has ended and PUCO hasn't posted the new one, else None.
    Search lead 2027-01-02: never compare offers with an ended price. Same period rule as build_local.change_info."""
    t = re.sub(r"\s+", " ", u.get("defText", ""))
    m = (re.match(r"([A-Z][a-z]+ \d{1,2}, ?\d{4}) through ([A-Z][a-z]+ \d{1,2}, ?\d{4})", u.get("defPeriod") or "")
         or re.search(r"period(?: of)? ([A-Z][a-z]+ \d{1,2}, ?\d{4}) (?:through|to|-) ([A-Z][a-z]+ \d{1,2}, ?\d{4})", t))
    if not m:
        return None
    try:
        end = dt.datetime.strptime(m.group(2).replace(", ", ",").replace(",", ", "), "%B %d, %Y").date()
    except ValueError:
        return None
    return end if end < today else None


def energy_section(cat, u, rate, otype, offers, why, period="weekly", ended=None):
    word = "electric" if cat == "electric" else "gas"
    cmp_ = rate or u["def"]
    util = short(u["name"])
    page = SITE + ("gas.html" if cat == "gas" else "") + "?" + urllib.parse.urlencode({"u": u["name"]})
    kind = {"fixed": "fixed-price ", "variable": "variable-price "}.get(otype, "")
    tag = {"digest": f"your {period} {word} check", "contract": "contract reminder", "welcome": f"your {word} snapshot"}[why]
    if why == "contract":
        title = f"Your {word} contract ends soon"
    elif offers:
        title = f"{'An' if word == 'electric' else 'A'} {word} offer beats {'your rate' if rate else 'the standard price'}"
    else:
        title = f"Your {word} rate today"
    inner = ""
    if why == "contract":
        inner += para("When a contract ends, many roll onto a monthly variable price that can be much higher. "
                      "Check your supplier's renewal letter, then compare.")
    if offers:
        b = offers[0]
        amt, span = saving(b, cat, cmp_)
        inner += big("Save about", f"{money(amt)} {span}" if span == "a year" else money(amt),
                     ("" if span == "a year" else span + ", ") + f"at {USAGE[cat]:,} {UNIT[cat]} a month, supply only")
        top = ("Your rate", per(cat, rate)) if rate else (f"{util} standard price", per(cat, u["def"]))
        rows = [(sname(o), f'{o["t"]} · {terms(o)}', per(cat, o["p"]),
                 (lambda a, sp: f'-{money(a)}/yr' if sp == "a year" else f'-{money(a)} over {o["term"]} mo')(*saving(o, cat, cmp_)),
                 o.get("url")) for o in offers[:3]]
        inner += offer_table(top, rows)
        n = len(offers)
        inner += button("See the full comparison", page)
        inner += (f'<p style="margin:8px 0 0;{FONT};font-size:12px;color:{MUT}">Prices can change. Before you switch, check your current rate on your bill, '
                  "and confirm the price, contract length and fees on the supplier's website.</p>")
        inner += f'<p style="margin:6px 0 0;{FONT};font-size:12px;color:{MUT}">{n} supplier{"s" if n != 1 else ""} beat {"your rate" if rate else "the standard price"} today. The site opens with {e(util)} picked.</p>'
    elif ended and not rate:
        inner += para(f"{e(util)}'s standard price of {per(cat, u['def'])} ended {ended:%B} {ended.day}, {ended.year}, and the new one is not posted yet, "
                      "so we can't say yet whether an offer beats it. Your next update will compare offers with the new price once it is posted. "
                      "If you know the supply rate on your bill, you can compare with it on the site now.")
        inner += small_link(f"See every {word} offer", page)
    else:
        vs = f"your rate of {per(cat, rate)}" if rate else f"{util}'s standard price of {per(cat, u['def'])}"
        inner += para(f"No {kind}offer on {e(util)} beats {e(vs)} by {round(MIN_SAVE*100)}% or more today. "
                      f"We check every day, and your next {period} update will show the latest.")
        inner += small_link(f"See every {word} offer", page)
    return card(title, inner, tag)


def net_section(kind, zip_, pay, speed, plans=None, new=None, period="weekly"):
    q = SITE + "internet.html?" + urllib.parse.urlencode({"zip": zip_})
    fine = ("Advertised prices often rise after the first year. Taxes, fees and equipment are extra. "
            "Check that the provider serves your exact address.")
    if kind in ("digest", "welcome") and plans:
        b = plans[0]
        inner = big("Save about", f"{money(pay - b['price'])} a month",
                    f"{money((pay - b['price']) * 12)} a year at the advertised price")
        top = ("You pay now", f"{money(pay)}/mo" + (f" · {speed:,} Mbps" if speed else ""))
        rows = [(pname(p), f'{p["down"]:,} Mbps' + (f' · {p["note"]}' if p.get("note") else ""), f'{money(p["price"])}/mo',
                 f'-{money(pay - p["price"])}/mo', p["url"]) for p in plans[:3]]
        inner += offer_table(top, rows) + button("See the full comparison", q)
        inner += f'<p style="margin:10px 0 0;{FONT};font-size:12px;color:{MUT}">{e(fine)}</p>'
        return card(f"A cheaper internet plan at your speed", inner,
                    f"your {period} internet check · {zip_}" if kind == "digest" else f"your internet snapshot · {zip_}")
    if kind in ("digest", "welcome"):
        return card(f"Internet in {zip_}", para(f"No plan beats what you pay at your speed today. Your next {period} "
                    "update will show the latest, and any new provider in your ZIP.") + small_link(f"See every provider in {zip_}", q),
                    f"your {period} internet check" if kind == "digest" else "your internet snapshot")
    if kind == "new":
        inner = para("The FCC's latest broadband map shows a new option serving at least part of your ZIP:")
        inner += bullets([f"<b>{e(n)}</b>" for n in new])
        inner += para("It may not reach every street yet, so check your address before you count on it.")
        return card(f"New internet provider in {zip_}", inner + button("See who serves your ZIP", q), "new in your area")
    # promo ending
    inner = big("Heads up", "Your promo price ends soon", "Bills often jump $20 to $40 a month after the first year")
    inner += bullets(["Call your provider and ask for a loyalty or new-customer rate. Mention a competitor's price.",
                      "Ask to drop equipment rental or add-ons you don't use.",
                      "Compare other providers at your address before the higher bill starts."])
    return card("Your internet promo ends soon", inner + button("Compare providers in your ZIP", q), "promo reminder")


SUBJECTS = {"contract": "Your energy contract ends soon", "promo": "Your internet promo price ends soon",
            "drop": "An offer beats your rate", "cheaper": "A cheaper internet plan at your speed",
            "new": "New internet provider in your area"}


def compose(sections, kinds, period="weekly"):
    if "welcome" in kinds:
        subject = "You're set: Ratebird is watching your rates"
        hello = ("Thanks for confirming. Every day we check the Ohio energy offers on the state's charts and the internet "
                 f"providers in your area, and you'll get a {period} update with what we found. "
                 "Here's where things stand today.")
        h1 = "You're all set"
    else:
        h1 = f"Your {period} rate check"
        notable = [k for k in kinds if k in SUBJECTS]
        first = sorted(notable, key=list(SUBJECTS).index)[0] if notable else None
        subject = h1 + (f": {SUBJECTS[first].lower()}" if first else "")
        hello = "We checked today's prices against what you told us. Here's where things stand."
    # Sent with Buttondown's "classic" template: the default "modern" one boxes the email in a white card padded
    # 20px inside, which left gaps beside this header (Gmail strips negative margins; "naked" is paid).
    head = (f'<a href="{SITE}" style="display:block;text-decoration:none"><img src="{HEADER_IMG}" width="600" '
            f'alt="Ratebird: we watch your rates, you keep the savings" style="display:block;width:100%;max-width:600px;'
            f'height:auto;border:0;border-radius:14px 14px 0 0;background:{SLATE};color:#ffffff;{FONT};font-size:22px"></a>')
    intro = (f'<h1 style="margin:20px 0 6px;{FONT};font-size:24px;line-height:1.2;color:{SLATE}">{e(h1)}</h1>'
             f'<p style="margin:0 0 18px;{FONT};font-size:15px;line-height:1.5;color:{MUT}">{e(hello)}</p>')
    to, ask, act = (("weekly", "Want updates more often?", "Switch to the weekly update") if period == "monthly" else
                    ("monthly", "Too many emails?", "Switch to the monthly summary"))
    switch = (f'<p style="margin:16px 0 0;{FONT};font-size:14px;line-height:1.5;color:{SLATE}"><b>{ask}</b> '
              f'<a href="{SITE}alerts-frequency.html?to={to}" style="color:{BLUE};font-weight:700">{act}</a></p>')
    foot = switch + (f'<p style="margin:8px 0 0;{FONT};font-size:12px;line-height:1.5;color:{MUT}">{e(DISCLOSURE)} {e(FOOTER)}</p>'
            f'<p style="margin:8px 0 0;{FONT};font-size:12px;color:{MUT}"><a href="{SITE}" style="color:{BLUE}">ratebird</a> · '
            f'<a href="{SITE}privacy.html" style="color:{BLUE}">Privacy</a></p>')
    body = (f'<div style="max-width:600px;margin:0 auto">{head}'
            f'<div style="padding:0 4px">{intro}{"".join(sections)}{foot}</div></div>')
    return f"{subject} | Ratebird", body


# ---------------------------------------------------------------- per subscriber

def plan_for(sub, today, data, force=False):
    """Return (subject, body, new_metadata) or None. Pure: no network."""
    d, net, isp, zips = data
    md = dict(sub.get("metadata") or {})
    st = {k: v for k, v in md.items() if k.startswith("rb_")}
    new = dict(st)
    sections, kinds = [], []
    welcome = not force and not st.get("rb_welcomed")
    zip_ = str(md.get("zip") or "").strip()[:5]
    tstr = today.isoformat()

    def recent(key, days=MIN_DAYS):
        try:
            return (today - dt.date.fromisoformat(st.get(key, ""))).days < days
        except ValueError:
            return False

    # Subscribers pick "Weekly" (default) or "Monthly summary" and get exactly that: a welcome when
    # they confirm, then one update every 7 or 30 days, even when nothing changed. Reminders ride in
    # the update before their date (the window looks one period further ahead).
    monthly = md.get("frequency") == "monthly"
    gap = MONTHLY_DAYS if monthly else MIN_DAYS
    period = "monthly" if monthly else "weekly"
    if not (force or welcome or not recent("rb_m_date", gap)):
        return None

    for cat, c in (("electric", "e"), ("gas", "g")):
        bill = md.get("bill", "")
        if bill not in (cat, "both"):
            continue
        u = find_utility(d, cat, md.get(f"{cat}_utility", ""), zip_, zips)
        if not u:
            continue
        rate = parse_rate(cat, u, md.get(f"{cat}_rate", ""))
        otype = md.get("offer_type") or "fixed"
        ended = std_ended(u, today)
        offers = [] if ended and not rate else energy_offers(u, cat, otype, rate or u["def"])
        why = "welcome" if welcome else "digest"
        if not welcome and md.get("contract_end") and (force or st.get("rb_contract_sent") != md["contract_end"]):
            m = month_start(md["contract_end"])
            if force or (m and m - dt.timedelta(days=CONTRACT_DAYS + gap) <= today <= m + dt.timedelta(days=31)):
                why = "contract"
                new["rb_contract_sent"] = md["contract_end"]
        if why == "digest" and md.get("rate_alerts") == "no" and not force:
            continue   # they only asked for the contract reminder
        sections.append(energy_section(cat, u, rate, otype, offers, why, period, ended))
        kinds.append("drop" if why == "digest" and offers else why)

    if md.get("internet") == "yes":
        prov = zip_providers(net, isp, zip_)
        names = sorted(prov)
        try:
            pay = float(str(md.get("internet_pay", "")).replace("$", "") or 0)
        except ValueError:
            pay = 0
        speed = int("".join(ch for ch in str(md.get("internet_speed", "")) if ch.isdigit()) or 0)
        plans = net_plans(prov, speed, pay)
        if welcome:
            sections.append(net_section("welcome", zip_, pay, speed, plans=plans, period=period))
            kinds.append("welcome")
        else:
            known = set(filter(None, str(st.get("rb_i_prov", "")).split("|")))
            added = [n for n in names if known and n not in known]
            if md.get("internet_new_provider") == "yes" and (added or force):
                sections.append(net_section("new", zip_, pay, speed, new=added or names[:1]))
                kinds.append("new")
            pe = md.get("internet_promo_end")
            if pe and (force or st.get("rb_promo_sent") != pe):
                m = month_start(pe)
                if force or (m and m - dt.timedelta(days=PROMO_DAYS + gap) <= today <= m + dt.timedelta(days=31)):
                    sections.append(net_section("promo", zip_, pay, speed))
                    kinds.append("promo")
                    new["rb_promo_sent"] = pe
            if md.get("internet_cheaper") != "no" or force:
                sections.append(net_section("digest", zip_, pay, speed, plans=plans, period=period))
                kinds.append("cheaper" if plans else "digest")
        if names:
            new["rb_i_prov"] = "|".join(names)

    if welcome:
        new["rb_welcomed"] = tstr
    if not sections:   # nothing we can report on (e.g. news only): no update email
        return None if new == st else (None, None, {**md, **new})
    new["rb_m_date"] = tstr
    subject, body = compose(sections, kinds, period)
    return subject, body, {**md, **new}


# ---------------------------------------------------------------- Buttondown API

def check_links(body):
    """Open every link in an email; return the ones that fail. Used by test mode."""
    import re
    bad = []
    for url in sorted(set(html.unescape(u) for u in re.findall(r'href="(https?://[^"]+)"', body))):  # http(s) links only
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (ratebird link check)"})
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                code = r.status
        except urllib.error.HTTPError as ex:
            code = ex.code
        except Exception as ex:   # noqa: BLE001
            code = type(ex).__name__
        if code != 200 and code not in (401, 403, 405, 429):   # bot walls still mean the page exists
            bad.append(f"{code} {url}")
    return bad


class BD:
    def __init__(self, key):
        self.h = {"Authorization": f"Token {key}", "Content-Type": "application/json",
                  "User-Agent": "ratebird-alerts"}

    def call(self, method, path, body=None):
        url = path if path.startswith("http") else API + path
        data = json.dumps(body).encode() if body is not None else None
        for attempt in range(4):
            req = urllib.request.Request(url, data=data, method=method, headers=self.h)
            try:
                with urllib.request.urlopen(req, timeout=60) as r:
                    t = r.read()
                    return json.loads(t) if t else {}
            except urllib.error.HTTPError as e:
                if e.code == 429 and attempt < 3:
                    time.sleep(int(e.headers.get("Retry-After") or 10))
                    continue
                msg = e.read().decode("utf-8", "replace")[:300]
                raise RuntimeError(f"{method} {urllib.parse.urlparse(url).path} -> {e.code}: {msg}") from None

    def subscribers(self):
        url = API + "/subscribers?type=regular"
        while url:
            page = self.call("GET", url)
            yield from page.get("results", [])
            url = page.get("next")

    def send(self, sub_id, subject, body):
        # archival_mode disabled: personal alerts must never appear in the public web archive
        em = self.call("POST", "/emails", {"subject": subject, "body": body, "status": "transactional",
                                            "archival_mode": "disabled", "template": "classic"})
        self.call("POST", f"/subscribers/{sub_id}/emails/{em['id']}")

    def hide_archived(self):
        """Take any alert email out of the public archive (safety net; returns how many)."""
        n, url = 0, API + "/emails"
        while url:
            page = self.call("GET", url)
            for em in page.get("results", []):
                if em.get("subject", "").endswith("| Ratebird") and em.get("archival_mode") != "disabled":
                    self.call("PATCH", f'/emails/{em["id"]}', {"archival_mode": "disabled"})
                    n += 1
            url = page.get("next")
        return n

    def save(self, sub_id, metadata):
        self.call("PATCH", f"/subscribers/{sub_id}", {"metadata": metadata})


# ---------------------------------------------------------------- main

def preview(outdir):
    """Write sample emails from made-up subscribers, to check wording. No network."""
    data = load()
    today = dt.date.today()
    out = pathlib.Path(outdir)
    out.mkdir(parents=True, exist_ok=True)
    nxt = (today.replace(day=1) + dt.timedelta(days=40)).strftime("%Y-%m")
    samples = {
        "1-welcome-electric-gas-internet": ({"bill": "both", "electric_utility": "Ohio Power (AEP Ohio)", "electric_rate": "0.139",
                                              "gas_utility": "Columbia Gas of Ohio", "rate_alerts": "yes", "offer_type": "fixed",
                                              "zip": "43215", "internet": "yes", "internet_pay": "85", "internet_speed": "300",
                                              "internet_cheaper": "yes", "internet_new_provider": "yes"}, {}),
        "2-electric-offer-beats-rate": ({"bill": "electric", "electric_utility": "Ohio Edison", "electric_rate": "0.125",
                                          "rate_alerts": "yes", "offer_type": "fixed", "zip": "44308"},
                                         {"rb_welcomed": "2026-11-01"}),
        "3-contract-ends": ({"bill": "gas", "gas_utility": "Columbia Gas of Ohio", "rate_alerts": "no",
                              "offer_type": "fixed", "contract_end": nxt, "zip": "43215"}, {"rb_welcomed": "2026-11-01"}),
        "4-internet-cheaper-and-promo": ({"internet": "yes", "zip": "43215", "internet_pay": "90", "internet_speed": "300",
                                          "internet_cheaper": "yes", "internet_new_provider": "yes",
                                          "internet_promo_end": (today + dt.timedelta(days=20)).strftime("%Y-%m")},
                                         {"rb_welcomed": "2026-11-01", "rb_i_prov": "Spectrum|Starlink"}),
    }
    for name, (md, st) in samples.items():
        r = plan_for({"metadata": {**md, **st}}, today, data)
        if r and r[0]:
            (out / f"{name}.html").write_text(f"<!-- Subject: {html.escape(r[0])} -->\n{r[1]}\n")
            print("wrote", name)
        else:
            print("no email for", name)


# Buttondown's free plan covers 100 subscribers; the $9/month tier covers 1,000 (checked 2026-12-21).
SUB_CAP = int(os.environ.get("BUTTONDOWN_SUB_CAP") or 100)


def cap_warning(n):
    """Flag the run as the list nears the plan's cap, so there's time to upgrade before signups stop.

    60%: upgrade before the next planned push (one push can add 20+ signups in a day).
    80%: upgrade now."""
    if n < SUB_CAP * 0.6:
        return
    left = SUB_CAP - n
    if n < SUB_CAP * 0.8:
        msg = (f"Ratebird alerts list has {n} subscribers ({left} left on the plan's {SUB_CAP} cap). "
               "Upgrade Buttondown ($9/month for up to 1,000) BEFORE the next planned push.")
    else:
        msg = (f"Ratebird alerts list has {n} subscribers, only {left} below the plan's {SUB_CAP} cap. "
               "Upgrade Buttondown now ($9/month for up to 1,000) or new signups may be lost.")
    print(f"::warning title=Subscriber cap::{msg}")
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a") as f:
            f.write(f"### Subscriber cap\n{msg}\n")


def main():
    if len(sys.argv) > 2 and sys.argv[1] == "--preview":
        return preview(sys.argv[2])
    mode = (os.environ.get("ALERTS_MODE") or "dry-run").strip().lower()
    if mode == "off":
        print("Alerts are off (ALERTS_MODE=off).")
        return
    key = os.environ.get("BUTTONDOWN_API_KEY")
    if not key:
        sys.exit("BUTTONDOWN_API_KEY is not set")
    test_ids = {a.strip() for a in os.environ.get("ALERTS_TEST_IDS", "").split(",") if a.strip()}
    if mode == "test" and not test_ids:
        sys.exit("ALERTS_MODE=test needs ALERTS_TEST_IDS")
    data = load()
    today = dt.date.today()
    bd = BD(key)
    n = sent = saved = 0
    kinds = {}
    r2 = None
    for sub in bd.subscribers():
        n += 1
        if mode == "test" and sub.get("id") not in test_ids:
            continue
        md = sub.get("metadata") or {}
        if mode == "test":   # every section, and nothing remembered, so the test can repeat
            tm = {k: v for k, v in md.items() if not k.startswith("rb_")}
            if tm.get("internet") != "yes":   # sample internet answers so the test shows those emails too
                nxt = (today.replace(day=1) + dt.timedelta(days=40)).strftime("%Y-%m")
                tm.update({"internet": "yes", "zip": tm.get("zip") or "43215", "internet_pay": "85",
                           "internet_speed": "300", "internet_cheaper": "yes", "internet_new_provider": "yes",
                           "internet_promo_end": nxt})
            sub = {**sub, "metadata": tm}
        r = plan_for(sub, today, data)
        if mode == "test" and r and r[0] is None:
            r = None
        if mode == "test" and r:
            # a second email showing the price-alert sections, as a later day would send
            r2 = plan_for({**sub, "metadata": {**sub["metadata"], "rb_welcomed": "2000-01-01"}}, today, data, force=True)
        if not r:
            continue
        subject, body, newmd = r
        if subject:
            k = subject.split(" |")[0]
            kinds[k] = kinds.get(k, 0) + 1
        if mode == "dry-run":
            continue
        if mode == "test":
            for b in [body] + ([r2[1]] if r2 and r2[0] else []):
                for x in check_links(b):
                    print("  BROKEN LINK:", x)
        if subject:
            bd.send(sub["id"], ("[TEST] " if mode == "test" else "") + subject, body)
            sent += 1
            if mode == "test" and r2 and r2[0]:
                bd.send(sub["id"], "[TEST] " + r2[0], r2[1])
                sent += 1
        if mode == "test":     # prove metadata writes work on this plan, without touching alert state
            bd.save(sub["id"], {**md, "rb_test_saved": today.isoformat()})
            saved += 1
        if mode == "live":
            bd.save(sub["id"], newmd)   # stops the run if Buttondown refuses, so no one gets repeats
            saved += 1
    hidden = bd.hide_archived() if mode != "dry-run" else 0
    print(f"mode={mode} subscribers={n} emails_sent={sent} states_saved={saved} hidden_from_archive={hidden}")
    cap_warning(n)
    for k, v in sorted(kinds.items()):
        print(f"  would send / sent: {v} x '{k}'")


if __name__ == "__main__":
    main()
