#!/usr/bin/env python3
"""venue_photos_proposed.json: candidate photos for the venues that were blanked by hand.

Run on demand (the venue-photos-find workflow), never as part of the ten-minute build. It proposes; a person
chooses and writes the file name into venue_photos_manual.json. Nothing here is published to the app.

Why it exists: venue_photos.py finds a picture through Wikidata — the venue's item and its P18. When the item is
matched by name alone that can land on another place entirely; "Pazo dos Deportes Paco Paz" in Ourense was given
an aerial shot of the Estadio de la Ciudad de los Deportes in Mexico City, and ten more venues were as wrong.
Those keys are now "" in venue_photos_manual.json, which keeps the bad picture out but also stops the lookup
from ever running again for them.

So this takes the other road: Commons itself, by category and by file search, and it keeps a candidate only when
the file's own title or categories name the venue. A photo whose only link to the venue is the city is dropped —
that is exactly the kind of near-miss that put a Valencia sports hall under Andorra's.

  {"<key>": {"name": "<venue as the data spells it>",
             "candidates": [{"f": "<file name>", "p": "<page>", "a": "<author>", "l": "<licence>",
                             "cats": ["<the file's categories>"]}]}}
"""
import json, os, re, sys, time, urllib.parse, urllib.request

sys.path.insert(0, os.path.dirname(__file__))
from venues import UA, plain, load  # noqa: E402

COMMONS = "https://commons.wikimedia.org/w/api.php?format=json&"
WIDTH = 1280
PER_VENUE = 4
# Words that name no particular place: a candidate matched on these alone has not been matched at all.
GENERIC = {"de", "del", "la", "el", "los", "las", "dos", "da", "do", "the", "of", "and", "pazo", "palacio",
           "palau", "pabellon", "pavello", "poliesportiu", "polideportivo", "deportes", "deportivo", "esports",
           "sports", "sport", "arena", "stadium", "stadion", "estadio", "stade", "stadio", "centro", "center",
           "centre", "complejo", "hall", "sala", "coliseo", "ciudad", "nuevo", "new", "club", "park", "halle",
           "international", "national", "municipal", "olympic", "olimpico", "republican", "community"}
# Files that are not a photograph of the place.
NOT_A_PHOTO = re.compile(r"(logo|\bmap\b|plan|seating|icon|\.svg|diagram|sign|badge|crest|flag|ticket|"
                         r"portrait|\.pdf|\.ogv|\.webm|\.ogg)", re.I)


def call(params, tries=6):
    """Commons answers 429 when its share of the address is busy; wait longer each time rather than give up."""
    for i in range(tries):
        try:
            req = urllib.request.Request(COMMONS + urllib.parse.urlencode(params), headers=UA)
            with urllib.request.urlopen(req, timeout=60) as r:
                return json.loads(r.read().decode("utf-8"))
        except Exception as e:
            if i == tries - 1:
                print("commons failed:", params.get("srsearch") or params.get("titles"), e, file=sys.stderr)
                return None
            time.sleep(10 + 10 * i)
    return None


def tokens(name):
    """The words of a venue's name that could only be this venue."""
    return [w for w in re.sub(r"[^a-z0-9]+", " ", plain(name)).split() if len(w) > 2 and w not in GENERIC]


def titles_for(name):
    """File titles worth looking at: a category of that name first, then a plain search."""
    found = []
    cat = call({"action": "query", "list": "search", "srsearch": name, "srnamespace": 14, "srlimit": 3})
    for hit in (cat or {}).get("query", {}).get("search", []):
        time.sleep(1)
        members = call({"action": "query", "list": "categorymembers", "cmtitle": hit["title"],
                        "cmtype": "file", "cmlimit": 20})
        found += [m["title"] for m in (members or {}).get("query", {}).get("categorymembers", [])]
    time.sleep(1)
    files = call({"action": "query", "list": "search", "srsearch": name, "srnamespace": 6, "srlimit": 20})
    found += [h["title"] for h in (files or {}).get("query", {}).get("search", [])]
    seen, out = set(), []
    for t in found:
        if t not in seen and not NOT_A_PHOTO.search(t):
            seen.add(t)
            out.append(t)
    return out[:30]


def describe(titles, want):
    """The candidates among [titles] whose own title or categories name the venue, best first."""
    out = []
    for i in range(0, len(titles), 25):
        info = call({"action": "query", "prop": "imageinfo|categories", "cllimit": "max",
                     "iiprop": "url|extmetadata", "iiurlwidth": WIDTH, "titles": "|".join(titles[i:i + 25])})
        time.sleep(1)
        for page in (info or {}).get("query", {}).get("pages", {}).values():
            shot = (page.get("imageinfo") or [{}])[0]
            if not shot.get("thumburl"):
                continue
            cats = [c["title"].replace("Category:", "") for c in page.get("categories", [])]
            said = plain(page["title"] + " " + " ".join(cats))
            hits = sum(1 for w in want if w in said)
            if not hits:
                continue
            meta = shot.get("extmetadata", {})
            out.append((hits, {
                "f": page["title"][len("File:"):],
                "u": shot["thumburl"],
                "p": shot.get("descriptionurl"),
                "a": re.sub("<[^>]+>", "", meta.get("Artist", {}).get("value", "")).strip(),
                "l": meta.get("LicenseShortName", {}).get("value", ""),
                "cats": [c for c in cats if not c.startswith(("CC-", "PD-", "GFDL", "Self-published",
                                                              "Files ", "License ", "Images "))][:5],
            }))
    out.sort(key=lambda c: -c[0])
    return [c for _, c in out[:PER_VENUE]]


def main():
    manual = load("venue_photos_manual.json", {})
    venues = load("venues.json", {})
    names = {}
    for teams in (venues.get("teams") or {}).values():
        for full in teams.values():
            names.setdefault(plain(full.split(",")[0].strip()), full.split(",")[0].strip())
    for t in venues.get("tennis") or []:
        if t.get("venue"):
            names.setdefault(plain(t["venue"].split(",")[0].strip()), t["venue"].split(",")[0].strip())

    # Names given on the command line win; they may be venues that are in no file yet (a football ground ESPN
    # named during a build, say), so they are taken as written and folded into their own key.
    # One argument may carry several names separated by ";", so a venue whose name has spaces survives the shell.
    asked_names = [n.strip() for a in sys.argv[1:] for n in a.split(";") if n.strip()]
    given = {plain(n): n for n in asked_names}
    if given:
        names.update(given)
        asked = list(given)
    else:
        # Everything with no picture: the keys blanked by hand, and every venue the data knows that the photo
        # file has nothing for. venue_photos.py retries those through Wikidata and keeps missing them — the
        # handball halls and the smaller grounds especially — so Commons is worth a second, different try.
        photos = load("venue_photos.json", {}).get("photos", {})
        asked = [k for k, v in manual.items() if v == ""]
        asked += [k for k in names if k not in photos and k not in manual]

    out = {}
    for key in asked:
        name = names.get(key, key)
        want = tokens(name) or tokens(key)
        cands = describe(titles_for(name), want) if want else []
        out[key] = {"name": name, "candidates": cands}
        print(f"{key}: {len(cands)} candidate(s)" + (f" — {cands[0]['f']}" if cands else ""))
        time.sleep(1)

    with open("venue_photos_proposed.json", "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1, sort_keys=True)
    print(sum(1 for v in out.values() if v["candidates"]), "of", len(out), "venues have a candidate")


if __name__ == "__main__":
    main()
