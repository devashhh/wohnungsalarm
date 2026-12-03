#!/usr/bin/env python3
"""Wohnungs-Alarm: checks listing pages and sends a push (ntfy.sh) for every NEW listing link."""
import json, os, re, sys, urllib.request, urllib.parse, html

SITES_FILE = "sites.json"
SEEN_FILE = "seen.json"
TOPIC = os.environ.get("NTFY_TOPIC", "").strip()
UA = "Mozilla/5.0 (Linux; Android 14) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0 Mobile Safari/537.36"

def fetch(url):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept-Language": "de-DE,de;q=0.9"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return r.read().decode("utf-8", "replace")

def notify(title, msg, link):
    if not TOPIC:
        print("[no NTFY_TOPIC set]", title, msg, link); return
    req = urllib.request.Request(
        f"https://ntfy.sh/{TOPIC}", data=msg.encode("utf-8"),
        headers={"Title": title.encode("utf-8").decode("latin-1", "ignore"),
                 "Click": link, "Priority": "high", "Tags": "house"})
    urllib.request.urlopen(req, timeout=30)

def main():
    sites = json.load(open(SITES_FILE, encoding="utf-8"))
    seen = json.load(open(SEEN_FILE, encoding="utf-8")) if os.path.exists(SEEN_FILE) else {}
    first_run = not seen
    changed = False
    for s in sites:
        name, url, pattern = s["name"], s["url"], s["link_regex"]
        try:
            page = fetch(url)
        except Exception as e:
            print(f"[{name}] fetch failed: {e}", file=sys.stderr); continue
        links = []
        for m in re.finditer(pattern, page):
            link = urllib.parse.urljoin(url, html.unescape(m.group(0)))
            if link not in links:
                links.append(link)
        if not links:
            print(f"[{name}] no listing links found – check link_regex", file=sys.stderr); continue
        known = set(seen.get(name, []))
        new = [l for l in links if l not in known]
        print(f"[{name}] {len(links)} listings, {len(new)} new")
        if new and name in seen and not first_run:
            if s.get("open_url"):
                notify(f"Neue Wohnung: {name}", f"{len(new)} neue Anzeige(n) – jetzt ansehen", s["open_url"])
            else:
                for l in new[:5]:
                    slug = l.rstrip("/").split("/")[-1].replace("-", " ")[:120]
                    notify(f"Neue Wohnung: {name}", slug, l)
        if new or name not in seen:
            seen[name] = sorted(known | set(links))
            changed = True
    if changed:
        json.dump(seen, open(SEEN_FILE, "w", encoding="utf-8"), indent=1, ensure_ascii=False)

if __name__ == "__main__":
    main()
