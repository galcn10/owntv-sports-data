#!/usr/bin/env python3
"""athletes.json: a photo for each rider, driver, snooker player and tennis player named in the data files.

  {"v", "updated", "photos": {"<name, lower case, no accents, letters and digits only>": "<photo url>"},
   "tried": {"<same key>": <epoch ms of the last miss>}}

The feeds of those sports carry no pictures. The names are taken from cycling.json, dakar.json, wrc.json and
snooker.json, and from ESPN's tennis scoreboards (the players the rankings do not list: Next Gen, qualifying).
Each is looked up on Wikidata as a person with a matching label and a picture, whose occupation is the sport's
(a namesake in another trade is not taken). The picture is Wikimedia Commons'. A name found is kept; one not
found is asked again after two weeks. Runs with the daily data build; asks only for names it has no answer for.
"""
import json, re, sys, time, unicodedata, urllib.parse, urllib.request

UA = {"User-Agent": "OwnTVFanartBot/1.0 (https://github.com/carlosglcn/owntv-sports-data)"}
SPARQL = "https://query.wikidata.org/sparql?format=json&query="
ESPN_TENNIS = ["https://site.api.espn.com/apis/site/v2/sports/tennis/atp/scoreboard",
               "https://site.api.espn.com/apis/site/v2/sports/tennis/wta/scoreboard"]
# Occupations: tennis player, racing cyclist, rally driver, motorcycle racer, snooker player, racing driver, co-driver.
OCCUPATIONS = "wd:Q10833314 wd:Q2309784 wd:Q10842936 wd:Q3014296 wd:Q17165321 wd:Q378622 wd:Q2465611"
RETRY_MS = 14 * 24 * 3600 * 1000
CHUNK = 60
MAX_SEARCHES = 500
VERSION = 2


def get(url, headers=None):
    h = dict(UA)
    h.update(headers or {})
    with urllib.request.urlopen(urllib.request.Request(url, headers=h), timeout=60) as r:
        return r.read()


def key(name):
    s = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9 ]", " ", s).split() and " ".join(re.sub(r"[^a-z0-9 ]", " ", s).split())


def variants(name):
    """The ways a source may write [name] that Wikidata writes as "First Last"."""
    out = [name]
    plain = re.sub(r'\s*["“][^"”]*["”]\s*', " ", name).strip()  # Ignacio "Nacho" Cornejo
    plain = re.sub(r"\s+", " ", plain)
    if plain != name:
        out.append(plain)
    words = plain.split()
    # "POGAČAR Tadej": the surname in capitals comes first.
    up = [i for i, w in enumerate(words) if len(w) > 1 and w.isupper()]
    if up and up == list(range(len(up))) and len(up) < len(words):
        out.append(" ".join(words[len(up):] + [w.capitalize() for w in words[:len(up)]]))
    return list(dict.fromkeys(out))


def names_from_files():
    found = set()

    def person(o):
        n = (o or {}).get("name")
        if isinstance(n, str) and n.strip():
            found.add(n.strip())

    def walk(o):
        if isinstance(o, dict):
            for k in ("top", "gc"):
                for p in o.get(k) or []:
                    person(p)
            person(o.get("leader"))
            for v in o.values():
                if isinstance(v, (dict, list)):
                    walk(v)
        elif isinstance(o, list):
            for v in o:
                walk(v)

    for f in ("cycling.json", "dakar.json", "wrc.json"):
        try:
            walk(json.load(open(f)))
        except Exception as e:
            print("skip", f, e, file=sys.stderr)
    try:
        for t in json.load(open("snooker.json")).get("teams", []):
            if t.get("athlete") and t.get("name"):
                found.add(t["name"].strip())
    except Exception as e:
        print("skip snooker.json", e, file=sys.stderr)
    return found


def tennis_names():
    found = set()

    def walk(o):
        if isinstance(o, dict):
            a = o.get("athlete")
            if isinstance(a, dict) and a.get("displayName"):
                found.add(a["displayName"].strip())
            for v in o.values():
                if isinstance(v, (dict, list)):
                    walk(v)
        elif isinstance(o, list):
            for v in o:
                walk(v)

    for url in ESPN_TENNIS:
        try:
            walk(json.loads(get(url)))
        except Exception as e:
            print("espn failed", url, e, file=sys.stderr)
    return found


def lookup(texts):
    """label (as asked) -> picture, for people with one of the occupations."""
    out = {}
    for i in range(0, len(texts), CHUNK):
        chunk = texts[i:i + CHUNK]
        values = " ".join('"%s"@en' % t.replace('"', "").replace("\\", "") for t in chunk)
        q = ("SELECT ?name ?img WHERE { VALUES ?name { %s } ?p rdfs:label|skos:altLabel ?name; "
             "wdt:P106 ?occ; wdt:P18 ?img. VALUES ?occ { %s } }" % (values, OCCUPATIONS))
        try:
            body = get(SPARQL + urllib.parse.quote(q), {"Accept": "application/sparql-results+json"})
            for b in json.loads(body)["results"]["bindings"]:
                img = b["img"]["value"].replace("http://", "https://")
                out.setdefault(b["name"]["value"], img + ("&" if "?" in img else "?") + "width=400")
        except Exception as e:
            print("wikidata chunk failed:", e, file=sys.stderr)
        time.sleep(1)
    return out


SPORT = re.compile(r"tennis|cycl|rider|driver|snooker|racer|racing|rally|motorcycl|co-driver|dakar", re.I)
WIKIDATA = "https://www.wikidata.org/w/api.php?format=json&"


def search_one(name):
    """Wikidata's own search folds accents ("Jodar" finds "Jódar") and reads every language's labels: for a name the
    exact-label query missed, the top person with a picture whose description is of this kind of sport."""
    try:
        hits = json.loads(get(WIKIDATA + urllib.parse.urlencode(
            dict(action="query", list="search", srlimit=5, srsearch=name + " haswbstatement:P18"))))["query"]["search"]
        if not hits:
            return None
        ents = json.loads(get(WIKIDATA + urllib.parse.urlencode(
            dict(action="wbgetentities", props="labels|aliases|descriptions|claims",
                 ids="|".join(h["title"] for h in hits)))))["entities"]
    except Exception as e:
        print("search failed:", name, e, file=sys.stderr)
        return None
    want = key(name)
    for h in hits:
        e = ents.get(h["title"]) or {}
        desc = " ".join(d.get("value", "") for d in (e.get("descriptions") or {}).values())
        if not SPORT.search(desc):
            continue
        names = [l["value"] for l in (e.get("labels") or {}).values()]
        for al in (e.get("aliases") or {}).values():
            names += [a["value"] for a in al]
        if want not in {key(n) for n in names}:
            continue
        for c in (e.get("claims") or {}).get("P18", []):
            v = (c.get("mainsnak", {}).get("datavalue") or {}).get("value")
            if v:
                return "https://commons.wikimedia.org/wiki/Special:FilePath/" + urllib.parse.quote(v.replace(" ", "_")) + "?width=400"
    return None


def main():
    try:
        old = json.load(open("athletes.json"))
    except Exception:
        old = {}
    photos = dict(old.get("photos", {}))
    tried = dict(old.get("tried", {})) if old.get("v") == VERSION else {}  # a new method: ask again
    now = int(time.time() * 1000)
    wanted = names_from_files() | tennis_names()
    todo = {}
    for name in wanted:
        k = key(name)
        if not k or k in photos or now - tried.get(k, 0) < RETRY_MS:
            continue
        todo[name] = k
    print(len(wanted), "names;", len(todo), "to look up")
    if not todo:
        return
    asked = sorted({v for n in todo for v in variants(n)})
    found = lookup(asked)
    hit = 0
    misses = 0
    for name, k in todo.items():
        img = next((found[v] for v in variants(name) if v in found), None)
        if not img and misses < MAX_SEARCHES:
            misses += 1
            img = next((i for i in (search_one(v) for v in variants(name)[-1:]) if i), None)
            time.sleep(0.5)
        if img:
            photos[k] = img
            tried.pop(k, None)
            hit += 1
        else:
            tried[k] = now
    doc = dict(v=VERSION, updated=now, photos=dict(sorted(photos.items())), tried=dict(sorted(tried.items())))
    json.dump(doc, open("athletes.json", "w"), ensure_ascii=False, separators=(",", ":"))
    print("athletes written:", hit, "of", len(todo), "found;", len(photos), "photos in all")


if __name__ == "__main__":
    main()
