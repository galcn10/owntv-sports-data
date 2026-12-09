#!/usr/bin/env python3
"""venue_photos.json: a photo of each stadium, arena, circuit and tennis ground the app names, from Wikimedia Commons.

  {"v", "updated",
   "photos": {"<venue name, lower case, no accents, before the first comma>":
              {"u": "<1280 px picture>", "a": "<author>", "l": "<licence>", "p": "<the file's page on Commons>"}}}

Where the names come from:
  - venues.json (written just before by venues.py): the home arenas of the basketball and handball clubs, and the
    tennis grounds;
  - ESPN's football and Formula 1 scoreboards, from two months back to two months ahead: each match's venue, and
    for football the home side too.

How a picture is found: for a football ground, its home club on Wikidata (football club with that name) and the
club's home venue (P115), as venues.py does for basketball; for every other one, and when that fails, the venue's
own name searched on Wikidata among items that have a picture (P18) and are a place for sport. The picture is the
venue's P18 on Commons — always a free licence — with its author and licence, which the app shows on the picture.

What was found or not is kept in venue_photos_cache.json; a venue that found nothing is asked about again after
RETRY_DAYS. venue_photos_manual.json ({"<key>": "File name on Commons"}, or "" to drop one) overrides by hand.
"""
import datetime, html, json, re, sys, time, urllib.parse, urllib.request

sys.path.insert(0, __import__("os").path.dirname(__file__))
from venues import UA, entities, claim_ids, label, plain, variants, load  # noqa: E402

WIKIDATA = "https://www.wikidata.org/w/api.php?format=json&"
COMMONS = "https://commons.wikimedia.org/w/api.php?format=json&"
ESPN = "https://site.api.espn.com/apis/site/v2/sports/"
VERSION = 1
RULE = 2
RETRY_DAYS = 14
MAX_LOOKUPS = 200
WIDTH = 1280
FOOTBALL = "Q2736"
GENERIC = {"arena", "stadium", "estadio", "stadion", "stade", "stadio", "pavilion", "sports hall", "circuit", "venue"}

SOCCER = ["esp.1", "esp.2", "esp.copa_del_rey", "eng.1", "ita.1", "ger.1", "fra.1", "por.1", "ned.1",
          "uefa.champions", "uefa.europa", "uefa.europa.conf"]
RACING = ["racing/f1"]

# Words one of which a venue's description must hold (in English or Spanish) when it is found by its name alone.
PLACE = re.compile(r"stadium|arena|venue|sports hall|pavilion|circuit|race ?track|raceway|motor ?racing|tennis|"
                   r"velodrome|ground|sports complex|sports centre|sports center|indoor|estadio|pabell|polideportivo|"
                   r"palau|pavell|palacio de (los )?deportes|campo de f|aut[oó]dromo|circuito", re.I)


def fold(name):
    return plain(name.split(",")[0].strip())


def call(base, params):
    req = urllib.request.Request(base + urllib.parse.urlencode(params), headers=UA)
    with urllib.request.urlopen(req, timeout=40) as r:
        return json.loads(r.read().decode("utf-8"))


def espn(url):
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=40) as r:
        return json.loads(r.read().decode("utf-8"))


def espn_events(path, today):
    """A competition's events from two months back to two months ahead. One wide request is what ESPN
    refuses (HTTP 400) for some competitions, so it falls back to month-long slices, then to slices without
    a limit — whichever answers first."""
    fmt = lambda d: d.strftime("%Y%m%d")
    wide = fmt(today - datetime.timedelta(days=60)) + "-" + fmt(today + datetime.timedelta(days=60))
    slices = []
    for i in range(-2, 2):
        a = today + datetime.timedelta(days=30 * i)
        slices.append(fmt(a) + "-" + fmt(a + datetime.timedelta(days=30)))
    days = [fmt(today + datetime.timedelta(days=i)) for i in range(-7, 8)]
    attempts = [[f"{ESPN}{path}/scoreboard?dates={wide}&limit=1000"],
                [f"{ESPN}{path}/scoreboard?dates={d}&limit=500" for d in slices],
                [f"{ESPN}{path}/scoreboard"],
                [f"{ESPN}{path}/scoreboard?dates={d}" for d in days]]
    best = []
    for n, urls in enumerate(attempts):
        events, ok = [], 0
        for u in urls:
            try:
                events += espn(u).get("events", [])
                ok += 1
            except Exception as e:
                body = ""
                try:
                    body = e.read().decode("utf-8", "replace")[:160]
                except Exception:
                    pass
                if n == len(attempts) - 1 or ok == 0:
                    print("espn failed:", u, e, body, file=sys.stderr)
                if ok == 0 and n < len(attempts) - 1:
                    break
            time.sleep(0.2)
        if ok == len(urls):
            return events
        if len(events) > len(best):
            best = events
    return best


def espn_venues():
    """{key: (venue name, home club or None)} from ESPN's scoreboards."""
    today = datetime.date.today()
    out = {}
    for path in [f"soccer/{s}" for s in SOCCER] + RACING:
        for ev in espn_events(path, today):
            for c in ev.get("competitions", [])[:1]:
                v = c.get("venue") or ev.get("circuit") or {}
                name = (v.get("fullName") or "").strip()
                if not name:
                    continue
                home = None
                if path.startswith("soccer/") and not c.get("neutralSite"):
                    for t in c.get("competitors", []):
                        if t.get("homeAway") == "home":
                            home = (t.get("team") or {}).get("displayName")
                key = fold(name)
                if key not in out or (home and not out[key][1]):
                    out[key] = (name, home)
    print(len(out), "venues from ESPN")
    return out


def picture(entity):
    for c in entity.get("claims", {}).get("P18", []):
        if c.get("rank") == "deprecated":
            continue
        v = ((c.get("mainsnak") or {}).get("datavalue") or {}).get("value")
        if isinstance(v, str) and v:
            return v
    return None


def by_club(club_name):
    """The P18 of the home ground of the football club called [club_name]."""
    for n, text in enumerate(variants(club_name)):
        hits = call(WIKIDATA, dict(action="query", list="search", srlimit=5,
                                   srsearch=f"{text} haswbstatement:P641={FOOTBALL}")).get("query", {}).get("search", [])
        hits = hits if n == 0 else hits[:1]
        clubs = entities([h["title"] for h in hits])
        for h in hits:
            club = clubs.get(h["title"]) or {}
            homes = claim_ids(club, "P115")
            if not homes:
                continue
            ground = entities(homes[:1]).get(homes[0]) or {}
            pic = picture(ground)
            if pic:
                return pic, label(ground)
        time.sleep(0.3)
    return None, None


def by_name(venue_name):
    """The P18 of the place for sport called [venue_name] (its city, after a comma, helps to tell two apart)."""
    name, _, city = venue_name.partition(",")
    city = plain(city.split(",")[0].strip())
    for n, text in enumerate(variants(name.strip())):
        hits = call(WIKIDATA, dict(action="query", list="search", srlimit=6,
                                   srsearch=f"{text} haswbstatement:P18")).get("query", {}).get("search", [])
        if not hits:
            time.sleep(0.3)
            continue
        found = entities([h["title"] for h in hits], "labels|descriptions|claims")
        best = None
        for h in hits:
            e = found.get(h["title"]) or {}
            desc = " ".join(d.get("value", "") for d in (e.get("descriptions") or {}).values())
            lab = label(e) or ""
            # A bare word ("arena", "stadium") is a class, not a ground.
            if len(lab) < 6 or plain(lab) in GENERIC:
                continue
            if not PLACE.search(desc + " " + lab):
                continue
            # A short name must be in the item's own name: "Metropolitano" alone finds many grounds.
            if text != name.strip() and plain(text) not in plain(lab):
                continue
            pic = picture(e)
            if not pic:
                continue
            if city and city in plain(desc + " " + lab):
                return pic, lab
            best = best or (pic, lab)
        if best:
            return best
        time.sleep(0.3)
    return None, None


def credit(file_name):
    """The 1280-px picture of [file_name] on Commons, its author and its licence."""
    doc = call(COMMONS, dict(action="query", prop="imageinfo", iiprop="url|extmetadata", iiurlwidth=WIDTH,
                             titles="File:" + file_name))
    for page in (doc.get("query", {}).get("pages") or {}).values():
        info = (page.get("imageinfo") or [None])[0]
        if not info:
            return None
        meta = info.get("extmetadata") or {}
        artist = re.sub(r"<[^>]+>", "", html.unescape((meta.get("Artist") or {}).get("value", ""))).strip()
        artist = re.sub(r"\s+", " ", artist)[:80] or "Wikimedia Commons"
        lic = (meta.get("LicenseShortName") or {}).get("value", "").strip() or "Commons"
        return dict(u=info.get("thumburl") or info.get("url"), a=artist, l=lic,
                    p=info.get("descriptionurl") or "https://commons.wikimedia.org/wiki/File:" + urllib.parse.quote(file_name))
    return None


def main():
    venues = load("venues.json", {})
    wanted = {}
    for slug, teams in (venues.get("teams") or {}).items():
        for name in teams.values():
            wanted.setdefault(fold(name), (name, None))
    for t in venues.get("tennis") or []:
        if t.get("venue"):
            wanted.setdefault(fold(t["venue"]), (t["venue"], None))
    for key, (name, home) in espn_venues().items():
        if key not in wanted or home:
            wanted[key] = (name, home)

    cache = load("venue_photos_cache.json", {})
    manual = load("venue_photos_manual.json", {})
    now = int(time.time())
    left = MAX_LOOKUPS
    for key, (name, home) in sorted(wanted.items()):
        had = cache.get(key)
        stale = had is None or had.get("r") != RULE or (not had.get("f") and now - had.get("at", 0) > RETRY_DAYS * 86400)
        if key in manual or not stale or left <= 0:
            continue
        left -= 1
        try:
            pic, found = by_club(home) if home else (None, None)
            if not pic:
                pic, found = by_name(name)
            cache[key] = dict(name=name, home=home, f=pic, item=found, at=now, r=RULE)
            print(name, "|", home, "->", found, ":", pic)
        except Exception as e:
            print("lookup failed:", name, e, file=sys.stderr)
        time.sleep(0.3)

    photos = {}
    for key in sorted(set(wanted) | set(manual)):
        file_name = manual.get(key, (cache.get(key) or {}).get("f"))
        if not file_name:
            continue
        had = cache.setdefault(key, dict(name=wanted.get(key, (key,))[0], at=now, r=RULE))
        if had.get("cf") != file_name or not had.get("c"):
            try:
                had["c"] = credit(file_name)
                had["cf"] = file_name
                time.sleep(0.2)
            except Exception as e:
                print("credit failed:", file_name, e, file=sys.stderr)
        if had.get("c") and had["c"].get("u"):
            photos[key] = had["c"]

    with open("venue_photos_cache.json", "w", encoding="utf-8") as f:
        json.dump(cache, f, ensure_ascii=False, indent=1, sort_keys=True)
    doc = dict(v=VERSION, photos=photos)
    old = load("venue_photos.json", {})
    if {k: old.get(k) for k in ("v", "photos")} != doc:
        doc["updated"] = now * 1000
        with open("venue_photos.json", "w", encoding="utf-8") as f:
            json.dump(doc, f, ensure_ascii=False, separators=(",", ":"))
    print(len(photos), "of", len(wanted), "venues have a photo;", MAX_LOOKUPS - left, "looked up this run")


if __name__ == "__main__":
    main()
