"""Daily Ratebird alert emails, sent one subscriber at a time through Buttondown.

Reads each confirmed subscriber's signup answers (Buttondown metadata, set by the
alerts form on the site), compares them with today's data.json, internet.json and
isp_zips.json, and emails anyone who has something new:

  * welcome      the first run after someone confirms
  * energy       an electric or gas offer beats their rate (at least MIN_SAVE cheaper)
  * contract     about 6 weeks before the contract end month they gave
  * internet     a cheaper plan at their speed in their ZIP, a new provider in
                 their ZIP, or about a month before their promo price ends

Everything a subscriber gets in one run goes in ONE email. What we already told
them is kept in their own metadata (keys starting rb_), so nobody gets the same
alert twice. Buttondown's free plan has no automations or segments, so this job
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
import urllib.error
import urllib.parse
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parent.parent
API = "https://api.buttondown.com/v1"
SITE = "https://ratebird.github.io/ratebird/"
USAGE = {"electric": 900, "gas": 70}        # typical Ohio home, same as the site
UNIT = {"electric": "kWh", "gas": "ccf"}
MIN_TERM = 6             # fixed offers shorter than this are left out, like the site's "lowest fixed" box
MIN_SAVE = 0.03          # an offer must be at least 3% below the rate we compare to
RENOTIFY = 0.01          # a later energy alert needs a price at least 1% below the last one we sent
MIN_DAYS = 7             # at most one energy or internet price alert per bill a week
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


def find_utility(d, cat, name, zip_, zips):
    us = [u for u in d["utilities"] if u["cat"] == cat]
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
    out = [o for o in u["offers"] if o["t"] in want and not o.get("intro")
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


def okey(o):
    return f'{o["s"]}|{o["p"]}|{o.get("term", 0)}'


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


def offer_line(o, cat, compare):
    yr = (compare - eff(o, cat)) * USAGE[cat] * 12
    bits = [f'{o["t"].lower()}', f'{o["term"]} months' if o.get("term") else "month to month",
            f'cancel fee {money(o["etf"])}' if o.get("etf") else "no cancel fee",
            f'monthly fee {money(o["fee"], True)}' if o.get("fee") else "no monthly fee"]
    link = f'[See the offer]({o["url"]})' if o.get("url") else ""
    phone = f' or call {o["ph"]}' if o.get("ph") else ""
    return (f'- **{" ".join(o["s"].split())}**: {per(cat, o["p"])} ({", ".join(bits)}). '
            f'About {money(yr)} a year less at {USAGE[cat]:,} {UNIT[cat]} a month. {link}{phone}')


def energy_section(cat, u, rate, otype, offers, why):
    word = "electric" if cat == "electric" else "gas"
    cmp_ = rate or u["def"]
    vs = f"your rate of {per(cat, rate)}" if rate else f'{short(u["name"])}\'s standard price of {per(cat, u["def"])}'
    head = {"drop": f"## An {word} offer beats " + ("your rate" if rate else "the standard price") if cat == "electric"
            else "## A gas offer beats " + ("your rate" if rate else "the standard price"),
            "contract": f"## Your {word} contract ends soon",
            "welcome": f"## Your {word} snapshot"}[why]
    lines = [head, ""]
    if why == "contract":
        lines += [f"You told us your {word} contract ends soon. If you do nothing, many contracts roll onto a "
                  "monthly variable price that can be much higher. Check your supplier's renewal letter, "
                  "then compare:", ""]
    kind = {"fixed": "fixed-price ", "variable": "variable-price "}.get(otype, "")
    if offers:
        n = len(offers)
        lines += [f"Today {n} supplier{'s' if n != 1 else ''} on {short(u['name'])} {'have' if n != 1 else 'has'} "
                  f"{kind}offers that beat {vs} by at least {round(MIN_SAVE*100)}%. The lowest:", ""]
        lines += [offer_line(o, cat, cmp_) for o in offers[:3]]
    else:
        lines += [f"Today no {kind}offer on {short(u['name'])} beats {vs} by {round(MIN_SAVE*100)}% or more. "
                  "We'll keep checking every morning."]
    q = urllib.parse.urlencode({"u": u["name"]})
    page = SITE + ("gas.html" if cat == "gas" else "") + "?" + q
    lines += ["", f"[Compare every {word} offer on Ratebird]({page})", ""]
    return "\n".join(lines)


def net_section(kind, zip_, pay, speed, plans=None, new=None):
    q = SITE + "internet.html?" + urllib.parse.urlencode({"zip": zip_})
    if kind == "cheaper":
        lines = [f"## A cheaper internet plan at your speed in {zip_}", "",
                 f"You pay about {money(pay)} a month" + (f" for {speed} Mbps" if speed else "") + ". These plans cost less:", ""]
        for p in plans[:3]:
            note = f' {p["note"]}.' if p.get("note") else ""
            lines.append(f'- **{pname(p)}**: {money(p["price"])} a month, {p["down"]:,} Mbps.{note} '
                         f'[Check your address]({p["url"]})')
        lines += ["", "Advertised prices often rise after the first year, and taxes, fees and equipment are extra. "
                  "Check that the provider serves your exact address."]
    elif kind == "new":
        lines = [f"## New internet option in {zip_}", "",
                 "The FCC's latest broadband map lists " + ", ".join(f"**{n}**" for n in new) +
                 f" serving at least part of {zip_}. It may not reach every street, so check your address."]
    elif kind == "promo":
        lines = ["## Your internet promo price ends soon", "",
                 "You told us your promo price ends next month. Bills often jump $20 to $40 a month after the first "
                 "year. Call your provider and ask for a new-customer or loyalty rate, or compare other options:"]
    else:  # welcome snapshot
        lines = [f"## Your internet snapshot for {zip_}", ""]
        if plans:
            lines += ["Plans that beat what you pay at your speed today:", ""]
            for p in plans[:3]:
                note = f' {p["note"]}.' if p.get("note") else ""
                lines.append(f'- **{pname(p)}**: {money(p["price"])} a month, {p["down"]:,} Mbps.{note} '
                             f'[Check your address]({p["url"]})')
            lines += ["", "Advertised prices often rise after the first year, and taxes, fees and equipment are extra."]
        else:
            lines.append("We'll email you when a cheaper plan at your speed or a new provider shows up.")
    lines += ["", f"[See every provider in {zip_} on Ratebird]({q})", ""]
    return "\n".join(lines)


def compose(sections, kinds):
    if "welcome" in kinds:
        subject = "You're set: Ratebird is watching your rates"
        intro = ("Thanks for confirming. Every morning we check every Ohio supplier offer and the internet "
                 "providers in your area, and we'll email you only when there's something worth your time. "
                 "Here's where things stand today.")
    else:
        subject = {"drop": "An offer beats your rate", "contract": "Your energy contract ends soon",
                   "cheaper": "A cheaper internet plan at your speed", "new": "New internet provider in your area",
                   "promo": "Your internet promo price ends soon"}[kinds[0]]
        if len(kinds) > 1:
            subject += " (and more)"
        intro = "Ratebird found something for you today."
    body = "\n\n".join([intro, *sections, "---", f"*{DISCLOSURE} {FOOTER}*"])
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

    def recent(key):
        try:
            return (today - dt.date.fromisoformat(st.get(key, ""))).days < MIN_DAYS
        except ValueError:
            return False

    for cat, c in (("electric", "e"), ("gas", "g")):
        bill = md.get("bill", "")
        if bill not in (cat, "both"):
            continue
        u = find_utility(d, cat, md.get(f"{cat}_utility", ""), zip_, zips)
        if not u:
            continue
        rate = parse_rate(cat, u, md.get(f"{cat}_rate", ""))
        otype = md.get("offer_type") or "fixed"
        offers = energy_offers(u, cat, otype, rate or u["def"])
        best = offers[0] if offers else None
        why = None
        if welcome:
            why = "welcome"
        elif md.get("contract_end") and st.get("rb_contract_sent") != md["contract_end"]:
            m = month_start(md["contract_end"])
            if m and m - dt.timedelta(days=CONTRACT_DAYS) <= today <= m + dt.timedelta(days=31):
                why = "contract"
                new["rb_contract_sent"] = md["contract_end"]
        if not why and md.get("rate_alerts") == "yes" and best and okey(best) != st.get(f"rb_{c}_key") \
                and not recent(f"rb_{c}_date"):
            last = st.get(f"rb_{c}_price")
            if last is None or eff(best, cat) <= float(last) * (1 - RENOTIFY):
                why = "drop"
        if force and not why:
            why = "drop"
        if why:
            sections.append(energy_section(cat, u, rate, otype, offers, why))
            kinds.append(why)
        if best and why in ("welcome", "drop", "contract"):
            new.update({f"rb_{c}_key": okey(best), f"rb_{c}_price": round(eff(best, cat), 5), f"rb_{c}_date": tstr})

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
            sections.append(net_section("welcome", zip_, pay, speed, plans=plans))
            kinds.append("welcome")
        else:
            known = set(filter(None, str(st.get("rb_i_prov", "")).split("|")))
            added = [n for n in names if known and n not in known]
            if md.get("internet_new_provider") == "yes" and (added or force):
                sections.append(net_section("new", zip_, pay, speed, new=added or names[:1]))
                kinds.append("new")
            if md.get("internet_cheaper") == "yes" and plans and (force or (
                    f'{plans[0]["prov"]}|{plans[0]["name"]}|{plans[0]["price"]}' != st.get("rb_i_key")
                    and not recent("rb_i_date"))):
                sections.append(net_section("cheaper", zip_, pay, speed, plans=plans))
                kinds.append("cheaper")
            pe = md.get("internet_promo_end")
            if pe and (force or st.get("rb_promo_sent") != pe):
                m = month_start(pe)
                if force or (m and m - dt.timedelta(days=PROMO_DAYS) <= today <= m + dt.timedelta(days=31)):
                    sections.append(net_section("promo", zip_, pay, speed))
                    kinds.append("promo")
                    new["rb_promo_sent"] = pe
        if names:
            new["rb_i_prov"] = "|".join(names)
        if plans and ("welcome" in kinds or "cheaper" in kinds):
            new.update({"rb_i_key": f'{plans[0]["prov"]}|{plans[0]["name"]}|{plans[0]["price"]}', "rb_i_date": tstr})

    if welcome:
        new["rb_welcomed"] = tstr
    if not sections:
        return None if new == st else (None, None, {**md, **new})
    subject, body = compose(sections, kinds)
    return subject, body, {**md, **new}


# ---------------------------------------------------------------- Buttondown API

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
                                            "archival_mode": "disabled"})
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
        "1-welcome-electric-gas-internet": ({"bill": "both", "electric_utility": "AEP Ohio", "electric_rate": "0.139",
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
            (out / f"{name}.md").write_text(f"Subject: {r[0]}\n\n{r[1]}\n")
            print("wrote", name)
        else:
            print("no email for", name)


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
    for k, v in sorted(kinds.items()):
        print(f"  would send / sent: {v} x '{k}'")


if __name__ == "__main__":
    main()
