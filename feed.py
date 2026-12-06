#!/usr/bin/env python3
"""Builds the board's extra tiles and saves them to Firebase under /boards/<key>/feed.

Tiles: your teams (next game and live score with soccer scorers), Australian cricket
on match days, tomorrow's sunrise and rain, countdowns, your streak and a blunt weekly verdict.

Runs every few minutes on GitHub Actions. Needs two secrets: DB_URL and BOARD_KEY.
Run locally with:  DB_URL=... BOARD_KEY=... python3 feed.py --dry-run
Only uses Python's standard library.
"""
import json, os, sys, time, unicodedata, urllib.request, urllib.error
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

TZ = ZoneInfo("Australia/Sydney")
LAT, LON = -33.87, 151.21          # Sydney
ESPN = "https://site.api.espn.com/apis/site/v2/sports"
CRICKET = "https://site.web.api.espn.com/apis/v2/scoreboard/header?sport=cricket"
HERE = os.path.dirname(os.path.abspath(__file__))
NOW = datetime.now(timezone.utc)
TODAY = NOW.astimezone(TZ).date()
problems = []                      # shown on the phone page so failures are not silent


_cache = {}


def get(url, timeout=20):
    if url in _cache:
        return _cache[url]
    _cache[url] = _get(url, timeout)
    return _cache[url]


def _get(url, timeout=20):
    req = urllib.request.Request(url, headers={"User-Agent": "bedside-board/1.0"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.load(r)


def ascii_(s, limit=60):
    """The board's fonts only have plain letters, so strip accents (Sesko, not Šeško)."""
    s = unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode()
    s = " ".join(s.split())
    return s if len(s) <= limit else s[: limit - 3].rstrip() + "..."


def local(dt):
    return dt.astimezone(TZ)


def when(dt):
    """'Today 7:30pm', 'Tomorrow 11:05am', 'Sat 4:35pm', 'Sat 13 Mar'."""
    d = local(dt)
    t = d.strftime("%I:%M%p").lstrip("0").lower()
    days = (d.date() - TODAY).days
    if days == 0:
        return f"Today {t}"
    if days == 1:
        return f"Tomorrow {t}"
    if days < 7:
        return f"{d.strftime('%a')} {t}"
    return d.strftime("%a ") + str(d.day) + d.strftime(" %b")


def parse_dt(s):
    s = s.replace("Z", "+00:00")
    if len(s) == 22:  # 2026-12-06T03:30+00:00 (no seconds)
        s = s[:16] + ":00" + s[16:]
    return datetime.fromisoformat(s)


def score_of(c):
    s = c.get("score")
    if isinstance(s, dict):
        return s.get("displayValue") or str(int(s.get("value", 0)))
    return str(s or "")


def short(team):
    return team.get("abbreviation") or team.get("shortDisplayName") or team.get("displayName", "")


# ---------------------------------------------------------------- team sports

def find_team_id(t):
    if t.get("id"):
        return t["id"]
    data = get(f"{ESPN}/{t['sport']}/{t['league']}/teams")
    for item in data["sports"][0]["leagues"][0]["teams"]:
        team = item["team"]
        if t["match"].lower() in team.get("displayName", "").lower():
            return team["id"]
    return None


def line_for(ev, team_id):
    """('W 27-20 v Rams' style result, opponent name, us, them) for one event."""
    comp = ev["competitions"][0]
    us = them = None
    for c in comp["competitors"]:
        if str(c.get("id") or c["team"]["id"]) == str(team_id):
            us = c
        else:
            them = c
    if not us or not them:
        return None
    home = us.get("homeAway") == "home"
    opp = them["team"].get("shortDisplayName") or them["team"].get("displayName")
    vs = ("v " if home else "@ ") + opp
    return us, them, vs


def scorers(t, ev, team_id):
    """Goal scorers and minutes for a soccer game, from the league scoreboard for that day."""
    day = local(parse_dt(ev["date"])).strftime("%Y%m%d")
    utc_day = parse_dt(ev["date"]).strftime("%Y%m%d")
    for d in {day, utc_day}:
        sb = get(f"{ESPN}/{t['sport']}/{t['league']}/scoreboard?dates={d}")
        for e in sb.get("events", []):
            if e["id"] != ev["id"]:
                continue
            goals = []
            for x in e["competitions"][0].get("details", []):
                if not x.get("scoringPlay") or x.get("shootout"):
                    continue
                who = x.get("athletesInvolved") or [{}]
                name = who[0].get("shortName") or who[0].get("displayName") or "?"
                name = name.split(". ", 1)[-1]          # "B. Sesko" -> "Sesko"
                mine = str(x.get("team", {}).get("id")) == str(team_id)
                tag = " (og)" if x.get("ownGoal") else (" (pen)" if x.get("penaltyKick") else "")
                mins = x.get("clock", {}).get("displayValue", "")
                goals.append((mine, name, f"{mins}{tag}"))
            # "Cunha 8', 10'" instead of "Cunha 8', Cunha 10'"
            grouped = {}
            for mine, name, m in goals:
                grouped.setdefault((mine, name), []).append(m)
            return [(mine, f"{name} {' '.join(ms)}") for (mine, name), ms in grouped.items()], e
    return [], None


def team_tile(t):
    """Returns (tile or None, status line for the phone page)."""
    team_id = find_team_id(t)
    if not team_id:
        return None, f"{t['label']}: not on the ESPN feed yet"
    title = t["label"].upper()

    # 1. Live now? The league scoreboard has live status and soccer goal details.
    sb = get(f"{ESPN}/{t['sport']}/{t['league']}/scoreboard")
    for ev in sb.get("events", []):
        st = ev["competitions"][0]["status"]["type"]
        r = line_for(ev, team_id)
        if r and st.get("state") == "in":
            us, them, vs = r
            text = f"LIVE {score_of(us)}-{score_of(them)} {vs}"
            sub = ascii_(ev["competitions"][0]["status"]["type"].get("shortDetail", ""))
            if t.get("scorers"):
                goals, _ = scorers(t, ev, team_id)
                mine = [g for m, g in goals if m]
                if mine:
                    sub = ascii_(sub + ". " + ", ".join(mine))
            return {"title": title, "text": ascii_(text), "sub": sub, "live": True, "icon": t.get("icon", "")}, ascii_(f"{t['label']}: {text}")

    # 2. Otherwise the next game from the team's schedule.
    base = f"{ESPN}/{t['sport']}/{t['league']}/teams/{team_id}/schedule"
    events = {e["id"]: e for e in get(base).get("events", [])}
    if t["sport"] == "soccer":   # soccer schedules list results only; fixtures come separately
        events.update({e["id"]: e for e in get(base + "?fixture=true").get("events", [])})
    events = sorted(events.values(), key=lambda e: e["date"])
    last = nxt = None
    for ev in events:
        st = ev["competitions"][0]["status"]["type"]
        if st.get("completed"):
            last = ev
        elif nxt is None and parse_dt(ev["date"]) > NOW - timedelta(hours=4):
            nxt = ev

    # Upcoming games only (Andrew doesn't want past results).
    text = sub = ""
    show = False
    if nxt:
        r = line_for(nxt, team_id)
        if r:
            text = f"{r[2]}, {when(parse_dt(nxt['date']))}"
            show = (local(parse_dt(nxt["date"])).date() - TODAY).days <= CFG["show_next_within_days"]
    if not text:
        return None, f"{t['label']}: no upcoming games listed (off season?)"
    status = ascii_(f"{t['label']}: {text}", 200)
    if not show:
        return None, status + " (not on the board: nothing this week)"
    return {"title": title, "text": ascii_(text), "sub": ascii_(sub), "icon": t.get("icon", "")}, status


LEAGUE_SHORT = {"afl": "AFL", "eng.1": "EPL", "3": "NRL", "nba": "NBA", "nfl": "NFL"}


def league_live():
    """Other live games in your teams' leagues: just the scores, e.g. "NBA  LAL 54-50 GSW  Q3"."""
    out, seen = [], set()
    mine = {str(t.get("id")) for t in CFG["teams"]}
    for t in CFG["teams"]:
        key = (t["sport"], t["league"])
        if key in seen:
            continue
        seen.add(key)
        sb = get(f"{ESPN}/{t['sport']}/{t['league']}/scoreboard")
        for ev in sb.get("events", []):
            comp = ev["competitions"][0]
            if comp["status"]["type"].get("state") != "in":
                continue
            cs = comp["competitors"]
            if any(str(c.get("id") or c["team"]["id"]) in mine for c in cs):
                continue   # your own team's game already has the big live band
            home = next((c for c in cs if c.get("homeAway") == "home"), cs[0])
            away = next((c for c in cs if c is not home), cs[-1])
            clock = comp["status"]["type"].get("shortDetail", "")
            out.append(ascii_(f"{LEAGUE_SHORT.get(t['league'], '')}  {short(away['team'])} {score_of(away)}-{score_of(home)} {short(home['team'])}  {clock}", 60))
    return out[: CFG.get("max_other_live", 6)]


def cricket_tiles():
    tiles, status = [], []
    data = get(CRICKET)
    for lg in data["sports"][0]["leagues"]:
        for ev in lg.get("events", []):
            names = [c.get("displayName", "") for c in ev.get("competitors", [])]
            for wanted in CFG["cricket"]:
                if wanted not in names:
                    continue
                state = ev.get("status", "")
                start = parse_dt(ev["date"])
                if state == "post":
                    continue   # upcoming and live only
                if state == "pre" and (local(start).date() - TODAY).days > CFG["show_next_within_days"]:
                    continue
                parts = [f"{c.get('abbreviation') or c.get('displayName', '')} {c.get('score', '')}".strip() for c in ev["competitors"]]
                summary = ascii_(ev.get("summary", ""))
                if state == "pre":
                    text = "Next: " + " v ".join(c.get("abbreviation") or c.get("displayName", "") for c in ev["competitors"]) + f", {when(start)}"
                else:
                    text = ("LIVE " if state == "in" else "") + " v ".join(parts)
                tile = {"title": "CRICKET", "text": ascii_(text), "sub": ascii_(f"{lg.get('name','')}. {summary}"), "icon": "cricket"}
                if state == "in":
                    tile["live"] = True
                tiles.append(tile)
                status.append(ascii_("Cricket: " + text, 200))
    if not tiles:
        status.append("Cricket: Australia not playing in the next few days")
    return tiles, status


# ---------------------------------------------------------------- weather, countdowns, habits

def sun_tile():
    d = get(f"https://api.open-meteo.com/v1/forecast?latitude={LAT}&longitude={LON}"
            "&daily=sunrise,precipitation_probability_max,temperature_2m_max,temperature_2m_min"
            "&timezone=Australia%2FSydney&forecast_days=2")["daily"]
    rise = datetime.fromisoformat(d["sunrise"][1]).strftime("%I:%M%p").lstrip("0").lower()
    rain = d["precipitation_probability_max"][1]
    return {"title": "TOMORROW", "text": f"Sunrise {rise}, rain {rain}%",
            "sub": f"High {round(d['temperature_2m_max'][1])}°, low {round(d['temperature_2m_min'][1])}°"}


def countdown_tiles(board):
    out = []
    items = board.get("countdowns") or []
    items = items.values() if isinstance(items, dict) else items
    for c in items:
        if not c or not c.get("name") or not c.get("date"):
            continue
        try:
            day = datetime.strptime(c["date"], "%Y-%m-%d").date()
        except ValueError:
            continue
        n = (day - TODAY).days
        if n < 0:
            continue
        text = "Today" if n == 0 else ("Tomorrow" if n == 1 else f"{n} days")
        out.append((n, {"title": "COUNTDOWN", "text": ascii_(f"{text}: {c['name']}"),
                        "sub": day.strftime("%a ") + str(day.day) + day.strftime(" %B")}))
    return [t for _, t in sorted(out, key=lambda x: x[0])]


def today_bits(board):
    nn = board.get("nn") or []
    nn = [nn.get(str(i)) for i in range(4)] if isinstance(nn, dict) else list(nn) + [None] * 4
    today = TODAY.isoformat()
    return "".join("1" if (x and x.get("done_on") == today) else "0" for x in nn[:4]), nn


def habit_tile(board, log):
    """Streak and a blunt verdict on the last 7 full days."""
    bits, nn = today_bits(board)
    names = [ascii_((x or {}).get("text", "") or f"#{i+1}", 30) for i, x in enumerate(nn[:4])]
    used = [i for i, x in enumerate(nn[:4]) if x and x.get("text")] or [0, 1, 2, 3]
    full = lambda b: all(b[i] == "1" for i in used)

    streak = 1 if full(bits) else 0
    d = TODAY - timedelta(days=1)
    while d.isoformat() in log and full(log[d.isoformat()]):
        streak += 1
        d -= timedelta(days=1)

    week = [(TODAY - timedelta(days=k)).isoformat() for k in range(1, 8)]
    known = [log[x] for x in week if x in log]
    if len(known) < 3:
        return {"title": "THIS WEEK", "text": "Not enough days logged yet",
                "sub": f"Streak: {streak} day{'s' if streak != 1 else ''} all done"}
    total = sum(b[i] == "1" for b in known for i in used)
    possible = len(known) * len(used)
    pct = total / possible
    if pct >= 0.93:
        verdict = "Locked in. Don't get cocky."
    elif pct >= 0.75:
        verdict = "Solid week. Tighten up the gaps."
    elif pct >= 0.5:
        verdict = "Average. You know you can do better."
    elif pct >= 0.25:
        verdict = "Lazy week. Sort it out."
    else:
        verdict = "You've been a lazy shit this week."
    skipped = min(used, key=lambda i: sum(b[i] == "1" for b in known))
    misses = sum(b[skipped] == "0" for b in known)
    sub = f"{total}/{possible} ticks. Streak {streak}."
    if misses:
        sub += f" Skipped most: {names[skipped]} ({misses}x)"
    return {"title": "THIS WEEK", "text": verdict, "sub": ascii_(sub)}


# ---------------------------------------------------------------- main

def fb(method, path, body=None):
    url = f"{DB}/boards/{KEY}/{path}.json"
    data = None if body is None else json.dumps(body).encode()
    req = urllib.request.Request(url, data=data, method=method, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.load(r)


def safe(name, fn, *a):
    try:
        return fn(*a)
    except Exception as e:  # one broken feed must not stop the others
        problems.append(f"{name}: {type(e).__name__} {e}"[:120])
        return None


def week_data(board, log):
    """The 6 days before today as "1011" strings (oldest first) plus 7 day letters, for the grid."""
    days = [(TODAY - timedelta(days=k)) for k in range(6, 0, -1)]
    month = [log.get((TODAY - timedelta(days=k)).isoformat(), "") for k in range(1, 31)]
    counts = [sum(1 for b in month if len(b) == 4 and b[i] == "1") for i in range(4)]
    return {"bits": [log.get(d.isoformat(), "") for d in days],
            "letters": "".join(d.strftime("%a")[0] for d in days + [TODAY]),
            "counts": counts}   # times each one was done in the 30 days before today


def build(board, log):
    global problems
    problems = []
    _cache.clear()   # fresh scores every time round
    live, tiles, status = [], [], []
    for t in CFG["teams"]:
        r = safe(t["label"], team_tile, t)
        if r:
            tile, line = r
            status.append(line)
            if tile:
                (live if tile.get("live") else tiles).append(tile)
    r = safe("Cricket", cricket_tiles)
    if r:
        for tile in r[0]:
            (live if tile.get("live") else tiles).append(tile)
        status += r[1]
    habit = safe("Week", habit_tile, board, log)
    sun = safe("Weather", sun_tile)
    counts = safe("Countdowns", countdown_tiles, board) or []

    # Bottom line of the board: your teams' next games, then countdowns. It scrolls.
    others = safe("Other live games", league_live) or []
    strip = ([f"{t['title']}  {t['text']}" for t in live[1:]] + [f"{t['title']}  {t['text']}" for t in tiles]
             + others + [c["text"] for c in counts[:2]])
    feed = {
        "updated": int(datetime.now(timezone.utc).timestamp() * 1000),
        "tiles": (live + ([habit] if habit else []) + tiles + counts[:2] + ([sun] if sun else []))[:9],
        "strip": ascii_("     /     ".join(strip), 400) if strip else "",
        "strip_icons": "".join(f"{t.get('icon', '')}," for t in tiles if t.get("icon"))[:60],
        "status": [ascii_(x, 200) for x in status][:20],
        "problems": problems[:10],
    }
    if habit:
        feed["week"] = dict(week_data(board, log), verdict=habit["text"], sub=habit["sub"])
    if live:
        l = live[0]
        feed["live"] = {"icon": l.get("icon", ""), "head": l["title"], "score": l["text"].replace("LIVE ", "", 1), "sub": l.get("sub", "")}
    return feed, bool(live or others)


def main():
    global DB, KEY, CFG
    dry = "--dry-run" in sys.argv
    DB = os.environ["DB_URL"].rstrip("/")
    KEY = os.environ["BOARD_KEY"]
    CFG = json.load(open(os.path.join(HERE, "teams.json")))

    board = fb("GET", "board") or {}
    log = fb("GET", "log") or {}

    # Record today's ticks too, in case the board or phone missed it.
    bits, _ = today_bits(board)
    old = log.get(TODAY.isoformat(), "0000")
    merged = "".join("1" if a == "1" or b == "1" else "0" for a, b in zip(bits, old))
    log[TODAY.isoformat()] = merged

    feed, is_live = build(board, log)
    if dry:
        print(json.dumps(feed, indent=2))
        print("log today:", merged)
        return
    fb("PUT", "feed", feed)
    if merged != old:
        fb("PUT", f"log/{TODAY.isoformat()}", merged)
    print(f"saved {len(feed['tiles'])} tiles; live: {is_live}; problems: {problems or 'none'}")

    # While one of your teams is playing, keep re-checking every minute until the next
    # scheduled run takes over (GitHub can't schedule more often than every 5 minutes).
    if "--follow-live" in sys.argv:
        started = time.monotonic()
        while is_live and time.monotonic() - started < 8.5 * 60:
            time.sleep(60)
            feed, is_live = build(board, log)
            fb("PUT", "feed", feed)
            print(f"live update: {feed.get('live', {}).get('score', '')} | {feed['strip'][:120]}")


if __name__ == "__main__":
    main()
