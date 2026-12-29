#!/usr/bin/env python3
"""Wohnungs-Alarm v2
Checks listing pages, opens each NEW listing, reads price / size / rooms / address,
applies the filters in settings.json and sends a push via ntfy.sh.
Never crashes the workflow (no GitHub failure e-mails)."""
import hashlib
import json, os, re, sys, html, time, urllib.request, urllib.parse

SITES_FILE, SEEN_FILE, SETTINGS_FILE = "sites.json", "seen.json", "settings.json"
TOPIC = os.environ.get("NTFY_TOPIC", "").strip()
DRY = os.environ.get("DRY_RUN") == "1"          # for testing: print instead of push
UA = "Mozilla/5.0 (Linux; Android 14) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0 Mobile Safari/537.36"
S = {}  # settings

# ---------------------------------------------------------------- helpers
def fetch(url):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept-Language": "de-DE,de;q=0.9"})
    with urllib.request.urlopen(req, timeout=25) as r:
        return r.read().decode("utf-8", "replace")

def to_text(h):
    h = re.sub(r"(?is)<(script|style|noscript|svg|nav|footer|header|form)\b.*?</\1>", " ", h)
    h = re.sub(r"(?i)<br\s*/?>|</(p|div|li|tr|dd|dt|h\d)>", "\n", h)
    t = html.unescape(re.sub(r"<[^>]+>", " ", h))
    t = re.sub(r"[ \t\r\f\v\xa0]+", " ", t)
    return re.sub(r"\n\s*\n+", "\n", t).strip()

def num(s):
    """German number -> float: '1.157,00' -> 1157.0, '52,5' -> 52.5, '1157.00' -> 1157.0"""
    if s is None: return None
    s = s.strip().rstrip(".,")
    if re.fullmatch(r"\d{1,3}(\.\d{3})+(,\d+)?", s): s = s.replace(".", "").replace(",", ".")
    elif re.fullmatch(r"\d+,\d+", s): s = s.replace(",", ".")
    elif re.fullmatch(r"\d+\.\d{1,2}", s): pass
    else: s = s.replace(".", "").replace(",", ".")
    try: return float(s)
    except ValueError: return None

N = r"(\d{1,3}(?:\.\d{3})+(?:,\d{1,2})?|\d+(?:[,.]\d{1,2})?)"
def first(patterns, t, lo=None, hi=None):
    for p in patterns:
        for m in re.finditer(p, t, re.I):
            v = num(m.group("n"))
            if v is not None and (lo is None or v >= lo) and (hi is None or v <= hi):
                return v
    return None

STREET = r"([A-ZÄÖÜ][a-zäöüß\-]+(?:[ \-][A-ZÄÖÜ]?[a-zäöüß\-]+)*(?:straße|strasse|str\.|weg|allee|chaussee|damm|ring|platz|stieg|kamp|twiete|ufer|reihe|redder|wall|deich|gang|brook|hof|berg|markt|park|graben|twiete|bogen|terrasse|koppel|landstraße|höhe|grund|winkel)(?: \d+ ?[a-zA-Z]?(?:-\d+)?)?)"

# ---------------------------------------------------------------- parsing
def parse_generic(h, url):
    t = to_text(h)
    cands = re.findall(r'(?i)<meta property="og:title" content="([^"]+)"', h) + re.findall(r"(?is)<h1[^>]*>(.*?)</h1>", h) \
        + re.findall(r"(?is)<title>(.*?)</title>", h)
    cands = [re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", c))).strip() for c in cands]
    cands = [c for c in cands if c]
    good = [c for c in cands if re.search(r"zimmer|wohnung|apartment|maisonette|altbau|dachgeschoss|penthouse|loft", c, re.I)]
    title = re.split(r" [»|–-] (?=[^»|–-]*(?:Immobilien|Makler|GmbH|Wentzel|Bayer))", (good or cands or [""])[0])[0]
    return title, t, t[:6000]

def parse_kleinanzeigen(h):
    g = lambda p: (re.search(p, h, re.S | re.I) or [None, ""])[1]
    clean = lambda s: re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", s))).strip()
    title = clean(g(r'id="vip-ad-title"[^>]*>(.*?)</h1>'))
    price = clean(g(r'id="vip-ad-price"[^>]*>(.*?)</'))
    addr = clean(g(r'id="vip-ad-address"[^>]*>(.*?)</div>'))
    details = clean(g(r'class="definition-list-addetails"[^>]*>(.*?)</dl>'))
    desc = clean(g(r'id="viewad-description-text"[^>]*>(.*?)</p>'))
    t = f"{title}\nAdresse: {addr}\nPreis: {price}\n{details}\n{desc}"
    return title, t, title + "\n" + desc, price, addr

def parse_wggesucht(h):
    g = lambda p: (re.search(p, h, re.S | re.I) or [None, ""])[1]
    clean = lambda s: re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", s))).strip()
    title = clean(g(r'<meta property="og:title" content="([^"]+)"'))
    facts = " ".join(clean(x) + ";" for x in re.findall(r'(?is)class="key_fact_detail">(.*?)</b>', h))
    addr = clean(g(r'(?is)Adresse\s*</h2>.*?<span class="section_panel_detail">(.*?)</span>'))
    desc = clean(g(r'(?is)id="ad_description_text">(.*?)<div class="row'))[:5000]
    bis = re.search(r"frei bis:\s*(?:<[^>]+>\s*)*(\d\d\.\d\d\.\d{4})", h)
    if bis: desc = f"[befristet bis {bis.group(1)}] " + desc
    t = f"{title}\nAdresse: {addr}\n{facts}\n{desc}"
    return title, t, title + "\n" + desc, addr

def extract(site, link, page_ctx=None):
    """returns dict with title, warm, cold, price, size, rooms, address, plz, district, text, desc"""
    d = {"title": "", "warm": None, "cold": None, "price": None, "size": None, "rooms": None,
         "address": "", "plz": None, "district": None, "text": "", "desc": "", "url": link}
    addr_hint = ""
    if page_ctx is not None:                       # list-page item (no detail page)
        d["title"] = next((l.strip() for l in page_ctx.split("\n") if re.search(r"zimmer|wohnung|apartment|maisonette|altbau|penthouse|loft", l, re.I)), page_ctx.split("\n")[0])[:150]
        t = d["desc"] = page_ctx
    else:
        h = fetch(link)
        if "kleinanzeigen.de" in link:
            d["title"], t, d["desc"], price, addr_hint = parse_kleinanzeigen(h)
            d["price"] = first([r"(?P<n>" + N + r")\s*€"], price, 100, 20000)
        elif "wg-gesucht.de" in link:
            d["title"], t, d["desc"], addr_hint = parse_wggesucht(h)
        else:
            d["title"], t, d["desc"] = parse_generic(h, link)
            if not d["title"]: d["title"] = t.strip().split("\n")[0][:150]
    d["text"] = t
    sep = r"[\s:]*(?:ca\.|circa|rd\.|EUR|€)?\s*"
    d["warm"] = first([r"(?:Warmmiete|Gesamtmiete|Bruttowarmmiete|Bruttomiete|Miete warm|Warm-?miete|Gesamtkosten|Gesamtbetrag|Miete inkl\.? ?(?:NK|BK|Neben-?kosten|Heiz\w*)|Nutzungsgebühr gesamt|Pauschalmiete|warm)" + sep + r"(?P<n>" + N + r")",
                       r"(?P<n>" + N + r")\s*(?:€|EUR|Euro)\s*(?:warm\w*|Gesamtmiete|inkl\.?|all-?in)"], t, 150, 20000)
    d["cold"] = first([r"(?:Kaltmiete|Nettokaltmiete|Grundmiete|Nettomiete|Miete kalt|Kalt-?miete|kalt|Mietpreis|Nutzungsgebühr)" + sep + r"(?P<n>" + N + r")",
                       r"(?P<n>" + N + r")\s*(?:€|EUR|Euro)\s*(?:netto)?(?:kalt\w*|zzgl\.?)"], t, 150, 20000)
    if d["warm"] is None and d["cold"]:
        nk = first([r"(?:Nebenkosten|Betriebskosten|NK-Vorauszahlung|Nebenkostenvorauszahlung)" + sep + r"(?P<n>" + N + r")"], t, 10, 1500)
        hk = first([r"(?:Heizkosten)" + sep + r"(?P<n>" + N + r")"], t, 10, 800)
        if nk:
            d["warm"] = d["cold"] + nk + (hk or 0); d["warm_est"] = not hk
    d["size"] = first([r"(?:Wohnfläche|Wohnflaeche|Größe|Fläche)\s*:?\s*(?:ca\.?|circa|rd\.)?\s*(?P<n>" + N + r")\s*(?:m²|m2|qm|m\b)",
                       r"(?P<n>" + N + r")\s*(?:m²|m2|qm|Quadratmeter)"], d["title"] + "\n" + t, 12, 400)
    d["rooms"] = first([r"(?P<n>\d(?:[,.]5)?)\s*-?\s*(?:Zimmer|Zi\b|Zi\.|Raum|Räume)"], d["title"], 1, 9) or \
                 first([r"(?:Zimmer|Zimmeranzahl|Anzahl Zimmer|Räume)(?:\s*:\s*|\s+)(?P<n>\d(?:[,.]50?)?)\b",
                        r"(?P<n>\d(?:[,.]5)?)\s*-?\s*(?:Zimmer|Zi\b|Zi\.|Raum-|Räume)"], t, 1, 9)
    # address / plz / district
    zone = (addr_hint + "\n" + d["title"] + "\n" + t[:5000])
    pm = re.search(r"\b(2[0-2]\d{3})\s+Hamburg", zone) or re.search(r"Hamburg\s*\(?(2[0-2]\d{3})\b", zone) \
         or re.search(r"\b(2[0-2]\d{3})\b", addr_hint + " " + d["title"])
    if pm: d["plz"] = pm.group(1)
    sm = re.search(STREET, addr_hint) or re.search(STREET + r",?\s*(?:\d{5})", zone) or re.search(STREET + r"\s*\d+", zone)
    street = sm.group(1).strip() if sm else ""
    d["district"] = find_district(addr_hint + " " + link + " " + d["title"]) or find_district(t[:5000]) or plz_district(d["plz"])
    parts = [p for p in [street, (d["plz"] or "") + (" " if d["plz"] else "") + (d["district"] or "")] if p.strip()]
    d["address"] = addr_hint or ", ".join(parts)
    return d

# ---------------------------------------------------------------- areas
def norm(s):
    s = s.lower().replace("ü", "u").replace("ö", "o").replace("ä", "a").replace("ß", "ss")
    return re.sub(r"[^a-z0-9]+", " ", s)

def all_districts():
    a = S["areas"]
    return a["top"] + a["ok"] + a["conditional"] + a["skip"]

def find_district(text):
    n = " " + norm(text) + " "
    best = None
    for name in sorted(all_districts(), key=len, reverse=True):
        k = " " + norm(name).strip() + " "
        i = n.find(k)
        if i >= 0 and (best is None or i < best[0]): best = (i, name)
    return best[1] if best else None

def plz_district(plz):
    return S["plz_map"].get(plz) if plz else None

def classify(d):
    """returns (verdict, reason) verdict in top/ok/unknown/skip"""
    a, f = S["areas"], S["filters"]
    if d["plz"] in f["skip_plz"]: return "skip", f"PLZ {d['plz']}"
    dist = d["district"]
    if dist in a["conditional"]:
        rule = S["conditional_rules"].get(dist, {})
        ok = d["plz"] in rule.get("allow_plz", []) or any(w.lower() in d["text"].lower() for w in rule.get("allow_words", []))
        return ("ok", "") if ok else ("skip", f"{dist} (nicht Stadtpark-Nähe)")
    if dist in a["top"]: return "top", ""
    if dist in a["ok"]: return "ok", ""
    if dist in a["skip"]: return ("skip", dist) if f.get("skip_other_districts", True) else ("unknown", "")
    return "unknown", ""

def check_filters(d):
    f = S["filters"]
    blob = d["title"] + "\n" + d["desc"] + "\n" + d["url"]
    for w in f.get("skip_title_words", []):
        if re.search(w, d["title"], re.I): return f"Titel '{w}'"
    if d["size"] is not None and d["size"] > f.get("max_size", 9999): return f"{fmt(d['size'])} m² (zu groß)"
    for w in f["skip_words"]:
        if re.search(w, blob, re.I): return f"Stichwort '{w}'"
    if d["rooms"] is not None and d["rooms"] < f["min_rooms"]: return f"{fmt(d['rooms'])} Zi"
    if d["rooms"] is not None and d["rooms"] > f.get("max_rooms", 99): return f"{fmt(d['rooms'])} Zi (zu groß)"
    if d["size"] is not None and d["size"] < f["min_size"]: return f"{fmt(d['size'])} m²"
    if d["warm"] is not None and d["warm"] > f["max_warm"]: return f"{fmt(d['warm'])} € warm"
    if d["warm"] is None and d["cold"] is not None and d["cold"] > f["max_cold_if_no_warm"]: return f"{fmt(d['cold'])} € kalt"
    if d["warm"] is None and d["cold"] is None and d["price"] is not None and d["price"] > f["max_warm"]: return f"{fmt(d['price'])} €"
    return None

def fmt(v, dec=1):
    if v is None: return "?"
    if dec == 0: return f"{round(v):,}".replace(",", ".")
    s = f"{v:,.1f}".replace(",", "X").replace(".", ",").replace("X", ".")
    return s[:-2] if s.endswith(",0") else s

# ---------------------------------------------------------------- push
def notify(title, msg, link, priority=3, tags=("house",)):
    if DRY or not TOPIC:
        print(f"  [PUSH p{priority}] {title} | {msg.replace(chr(10), ' / ')} | {link}"); return
    try:
        body = json.dumps({"topic": TOPIC, "title": title[:250], "message": msg[:1500], "click": link,
                           "priority": priority, "tags": list(tags)}).encode("utf-8")
        urllib.request.urlopen(urllib.request.Request("https://ntfy.sh/", data=body,
                               headers={"Content-Type": "application/json"}), timeout=20)
    except Exception as e:
        print(f"[notify failed] {e}", file=sys.stderr)

def push_listing(site, d, verdict):
    price = (("≈" if d.get("warm_est") else "") + f"{fmt(d['warm'], 0)} € warm") if d["warm"] else \
            (f"{fmt(d['cold'], 0)} € kalt" if d["cold"] else (f"{fmt(d['price'], 0)} €" if d["price"] else "Preis ?"))
    head = [d["district"] or "Lage ?", f"{fmt(d['rooms'])} Zi", f"{fmt(d['size'])} m²", price]
    flags = []
    low = (d["title"] + " " + d["desc"]).lower()
    if re.search(r"möbliert|furnished|moebliert", low): flags.append("möbliert")
    if re.search(r"zwischenmiete|untermiete|befristet|auf zeit|temporary|sublet", low): flags.append("befristet/Untermiete?")
    if re.search(r"\btausch|wohnungs?swap", low): flags.append("TAUSCH?")
    msg = "\n".join(x for x in [d["address"] or "Adresse ?", d["title"][:160],
                                (" · ".join(flags) + "\n" if flags else "") + f"Quelle: {site['name']}"] if x)
    prio = {"top": 3, "ok": 3, "unknown": 2}[verdict]
    tags = {"top": ("rotating_light", "house"), "ok": ("house",), "unknown": ("grey_question", "house")}[verdict]
    notify(" · ".join(head), msg, site.get("open_url") or d["url"], prio, tags)
    print(f"  pushed: {' · '.join(head)} | {d['title'][:60]}")

# ---------------------------------------------------------------- main
def get_items(site, page):
    """returns list of (id, context_or_None). mode: detail (default) | list | page"""
    url, pat, mode = site["url"], site.get("link_regex", ""), site.get("mode", "detail")
    if mode == "watch":   # no listing structure known: fingerprint the main content and report any change
        m = re.search(pat or r"(?is)<main\b.*?</main>", page)
        txt = to_text(m.group(0) if m else page)
        for w in site.get("ignore_text", []): txt = re.sub(w, " ", txt)
        txt = re.sub(r"\s+", " ", txt).strip()
        links = " ".join(sorted(set(re.findall(r'(?:href|src)="([^"]+)"', m.group(0) if m else page))))
        return [("watch:" + hashlib.sha1((txt + "|" + links).encode("utf-8")).hexdigest()[:16], txt or "(neue Bilder/Links)")]
    ms = list(re.finditer(pat, page))
    items, ids = [], set()
    for i, m in enumerate(ms):
        raw = html.unescape(m.group(1) if m.groups() else m.group(0)).strip()
        iid = raw if mode == "page" else urllib.parse.urljoin(url, raw)
        if iid in ids: continue
        ids.add(iid)
        ctx = None
        nxt = next((x.start() for x in ms[i + 1:] if (x.group(1) if x.groups() else x.group(0)).strip() != raw), len(page))
        if mode == "page":
            ctx = (raw + "\n" if m.groups() else "") + to_text(page[m.end():min(nxt, m.end() + 4000)])
        elif mode == "list":
            s = page.rfind("<a", 0, m.start())
            e = page.rfind("<a", 0, nxt) if nxt < len(page) else s + 40000
            tm = re.match(r'(?is)<a[^>]*title="([^"]+)"', page[s:m.end() + 3000])
            ctx = (html.unescape(tm.group(1)) + "\n" if tm else "") + to_text(page[s:min(max(e, s + 200), s + 40000)])[:3000]
        rn = site.get("require_near")   # e.g. city/PLZ pattern that must appear in this listing's card
        if rn:
            prev = max([x.end() for x in ms[:i] if (x.group(1) if x.groups() else x.group(0)).strip() != raw] or [0])
            if not re.search(rn, to_text(page[prev:min(nxt, m.end() + 8000)]), re.I): continue
        if site.get("link_template"):
            iid = site["link_template"].format(raw)
        items.append((iid, ctx))
    return items

def vonovia_items(site):
    """Vonovia: JSON API with a short-lived search token (X-VON-Search-Token)."""
    base = "https://www.vonovia.de"
    tok = json.loads(fetch(base + "/api/real-estate/search-token")).get("token", "")
    req = urllib.request.Request(site["url"], headers={"User-Agent": UA, "X-VON-Search-Token": tok})
    with urllib.request.urlopen(req, timeout=25) as r:
        data = json.loads(r.read().decode("utf-8", "replace"))
    items = []
    for x in data.get("results", []):
        url = base + "/zuhause-finden/immobilien/" + (x.get("slug") or x.get("wrk_id", ""))
        ctx = (f"{x.get('titel','')}\n{x.get('strasse','')}, {x.get('plz','')} {x.get('ort','')}\n"
               f"{x.get('anzahl_zimmer','')} Zimmer\nWohnfläche {x.get('groesse','')} m²\nKaltmiete {x.get('preis','')} €").replace(".", ",")
        items.append((url, ctx))
    return items

import threading
LOCK = threading.Lock()
BLOCK_UNTIL = {}   # host -> time until which we pause (bot protection hit)

def default_interval(site):
    """seconds between checks of a site in loop mode"""
    if "interval" in site: return site["interval"]
    u = site["url"]
    if "kleinanzeigen" in u: return 45
    if "wg-gesucht" in u: return 60
    if "immowelt" in u: return 90 if "/nbh" not in u and "/ad09" not in u else 300
    return 600

def check_site(site, seen, only=None):
    changed = False
    name = site["name"]
    if only and only.lower() not in name.lower(): return changed
    if site.get("disabled"): return changed
    host = urllib.parse.urlparse(site["url"]).netloc
    if BLOCK_UNTIL.get(host, 0) > time.time(): return changed
    if "immowelt" in site["url"]: time.sleep(1.5)   # be gentle with Immowelt
    if site.get("mode") == "vonovia":
        try:
            items = vonovia_items(site)
        except Exception as e:
            print(f"[{name}] fetch failed: {e}", file=sys.stderr); return changed
        page = ""
    else:
        try:
            page = fetch(site["url"])
        except Exception as e:
            print(f"[{name}] fetch failed: {e}", file=sys.stderr); return changed
    if "captcha-delivery" in page or "geo.captcha" in page:
        BLOCK_UNTIL[host] = time.time() + 900
        print(f"[{name}] bot protection – pausing {host} for 15 min", file=sys.stderr); return changed
    if site.get("mode") != "vonovia":
        items = get_items(site, page)
    if not items:
        print(f"[{name}] no listings found – check link_regex", file=sys.stderr); return changed
    known = set(seen.get(name, []))
    new = [it for it in items if it[0] not in known]
    if os.environ.get("TEST_ALL"): new = items[:int(os.environ.get("TEST_ALL"))]
    print(f"[{name}] {len(items)} listings, {len(new)} new")
    if site.get("mode") == "watch":
        if new and name in seen:
            notify(f"Neu bei {name}", "Seite hat sich geändert: " + new[0][1][:300], site.get("open_url") or site["url"], 3)
        if new or name not in seen:
            seen[name] = [new[0][0] if new else items[0][0]]; changed = True
        return changed
    if new and (name in seen or os.environ.get("TEST_ALL")):
        for iid, ctx in new[: site.get("max_new", 8)]:
            try:
                d = extract(site, iid, ctx)
            except Exception as e:
                print(f"  [{name}] could not read {iid}: {e}", file=sys.stderr)
                notify(f"Neue Wohnung: {name}", "Details nicht lesbar – bitte ansehen", site.get("open_url") or iid, 3)
                continue
            sw = [w for w in site.get("skip_words", []) if re.search(w, d["text"], re.I)]
            if sw:
                print(f"  skip (site word {sw[0]}): {d['title'][:70]}"); continue
            rw = site.get("require_words", [])
            if rw and not any(re.search(w, d["text"], re.I) for w in rw):
                print(f"  skip (nicht Hamburg/require_words): {d['title'][:70]} | {iid}"); continue
            verdict, why = classify(d)
            why = why or check_filters(d)
            if verdict == "skip" or why:
                print(f"  skip ({why}): {d['title'][:70]} | {iid}")
                continue
            key = norm(d["title"])[:80] + "|" + (d["district"] or "") + "|" + fmt(d["size"])
            with LOCK:   # fast + slow thread share the duplicate list
                pushed = seen.setdefault("_pushed", [])
                dup = bool(d["title"]) and key in pushed
                if d["title"] and not dup:
                    pushed.append(key); del pushed[:-500]; changed = True
            if dup:
                print(f"  skip (schon gemeldet): {d['title'][:70]}"); continue
            push_listing(site, d, verdict)
            time.sleep(0.5)
    if not os.environ.get("TEST_ALL") and (new or name not in seen):
        seen[name] = sorted(known | {it[0] for it in items})
        changed = True
    return changed

def save_seen(seen):
    with LOCK:
        data = json.dumps(seen, indent=1, ensure_ascii=False)
        tmp = SEEN_FILE + ".tmp"
        open(tmp, "w", encoding="utf-8").write(data)
        os.replace(tmp, SEEN_FILE)   # atomic: never a half-written file

def git_save():
    """commit + push seen.json during long runs (only when GIT_SAVE=1, i.e. inside GitHub Actions)"""
    if os.environ.get("GIT_SAVE") != "1": return
    import subprocess
    sh = lambda c: subprocess.run(c, shell=True, capture_output=True, text=True)
    sh('git add seen.json')
    if sh('git diff --cached --quiet').returncode == 0: return
    sh('git commit -m "update seen listings"')
    if sh('git push').returncode != 0:
        sh('git pull --rebase -X theirs && git push')

def run():
    global S
    S = json.load(open(SETTINGS_FILE, encoding="utf-8"))
    sites = json.load(open(SITES_FILE, encoding="utf-8"))
    seen = json.load(open(SEEN_FILE, encoding="utf-8")) if os.path.exists(SEEN_FILE) else {}
    only = os.environ.get("ONLY_SITE")
    loop_min = float(os.environ.get("LOOP_MINUTES", "0") or 0)
    if loop_min <= 0:     # single pass (old behaviour)
        changed = False
        for site in sites:
            changed |= check_site(site, seen, only)
        if changed: save_seen(seen)
        return
    # loop mode: two threads – fast portals (Kleinanzeigen/WG-Gesucht/Immowelt) and slow sites (agents,
    # property managers) – so a slow site never delays a fast check.
    end = time.time() + loop_min * 60
    state = {"dirty": False}
    def worker(group, tag):
        last, rnd = {}, 0
        while time.time() < end:
            rnd += 1; t0 = time.time()
            for site in group:
                if time.time() >= end: break
                if t0 - last.get(site["name"], 0) < default_interval(site) - 3: continue
                last[site["name"]] = time.time()
                try:
                    if check_site(site, seen, only):
                        save_seen(seen); state["dirty"] = True
                except Exception as e:
                    print(f"[{site['name']}] error: {e}", file=sys.stderr)
            print(f"-- {tag} round {rnd}: {time.time()-t0:.0f}s", flush=True)
            time.sleep(max(3, 15 - (time.time() - t0)))
    fast = [x for x in sites if default_interval(x) <= 120]
    slow = [x for x in sites if default_interval(x) > 120]
    th = [threading.Thread(target=worker, args=(g, t), daemon=True) for g, t in ((fast, "fast"), (slow, "slow"))]
    for t in th: t.start()
    last_git = time.time()
    while any(t.is_alive() for t in th):
        time.sleep(5)
        if state["dirty"] and time.time() - last_git > 600:
            state["dirty"] = False; git_save(); last_git = time.time()
    save_seen(seen)

if __name__ == "__main__":
    try:
        run()
    except Exception as e:
        print(f"[unexpected error] {e}", file=sys.stderr)
    sys.exit(0)
