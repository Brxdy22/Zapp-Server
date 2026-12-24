"""dev140 Live now + score chips.

Map: Teamarr GET /api/v1/channels/managed (TEAMARR_URL, no auth, e.g. http://teamarr:9195; 1.0-rc1: default
empty = feature off: no Teamarr and no ESPN request ever, Live now = event channels by tvg_id, no scores) = Dispatcharr channel id <-> event (provider, league, sport, teams, start). Read at most every MAP_TTL,
off the request path (stale served while refreshing; a channel list refresh asks for a new read). Never loaded
(Teamarr down) = fallback list from channel tvg_id "teamarr-event-*" without scores.

Scores: ONE asyncio loop for every client, alive only while a lease is (a client asked within LEASE s: the
/api/sync poll with ?sp=1 while a sports surface is open, or GET /api/sports/now). Polls the ESPN public scoreboard
once per league with an event in window (start-PRE .. start+typical length+AFTER, final dropped after KEEP), every
POLL s, CONC at a time, TIMEOUT each, backoff per league on errors. Memory only (no table).

Routes: GET /api/sports/now (list, ETag, 304), GET /api/sports/teams (Settings > Sports follow picker).
/api/sync status carries "sp" (the list's tag) while the profile has an event to show: clients refetch only on change.
Parsers fail soft: an unknown ESPN / Teamarr shape = no score / no row, never an error.

1.3.2.5-dev4 status from APIs, not guessed: live / upcoming / finished comes from the event's own status
(ESPN scoreboard state pre/in/post for team sports AND MMA fight cards (current bout round + clock); TheSportsDB
lookupevent strStatus / strResult for tsdb events such as boxing, every TSDB_POLL s per event). The start + typical
length clock is ONLY the fallback for an event no API has a status for (ev "est": true).
"""
import asyncio
import hashlib
import json
import logging
import os
import re
import time
from datetime import datetime, timedelta, timezone

import httpx
from starlette.responses import JSONResponse, Response


log = logging.getLogger("zapp.sports")

TEAMARR_URL = os.environ.get("TEAMARR_URL", "").strip().rstrip("/")  # empty = off (1.0-rc1)
ESPN = "https://site.api.espn.com/apis/site/v2/sports"
TSDB = "https://www.thesportsdb.com/api/v1/json/" + (os.environ.get("TSDB_KEY", "").strip() or "123")  # free test key
TSDB_POLL = 120  # s between TheSportsDB reads of one event (free key: 30 calls/min)
UA = "curl/8.7.1"  # what Teamarr's ESPN client sends
MAP_TTL = 600  # s a Teamarr map read is kept
MAP_RETRY = 60  # s before a failed map read is tried again
MAP_MIN = 30  # s: a channel list refresh asks for a new map read at most this often
LEASE = 75  # s the score loop keeps running after the last client ask
POLL = 30  # s between score rounds
CONC = 2  # leagues fetched at once
TIMEOUT = 5  # s per upstream call
BACKOFF_MAX = 300
PRE = 900  # s before start the scores loop starts looking at an event
SOON = 1800  # s before start an event shows in Live now
KEEP = 1800  # s a final keeps its chip
AFTER = 3 * 3600  # s after the typical end an event stays in window (overtime, delays)
ROWS_MAX = 2000
NS = {"Cache-Control": "no-store"}

DUR = {"football": 3.5 * 3600, "basketball": 2.5 * 3600, "hockey": 2.75 * 3600, "baseball": 3.25 * 3600,
       "soccer": 2 * 3600, "softball": 2.5 * 3600, "lacrosse": 2.5 * 3600, "volleyball": 2.5 * 3600,
       "rugby": 2 * 3600, "field hockey": 2 * 3600,
       # no score source: shown live by the clock for this long (Teamarr defaults; Teamarr's own settings win, see TDUR)
       "boxing": 5 * 3600, "mma": 5 * 3600, "golf": 6 * 3600, "cricket": 4 * 3600}
DUR_DEF = 3 * 3600
TDUR = {}  # sport -> s, Teamarr /settings/durations (its EPG block length); read with the map


def parse_durations(js) -> dict:
    """Teamarr durations (hours per sport) -> {sport: s}; bad values skipped, kept within 1-12 h."""
    out = {}
    for k, v in (js.items() if isinstance(js, dict) else ()):
        try:
            h = float(v)
        except (TypeError, ValueError):
            continue
        if isinstance(k, str) and k != "default" and 1 <= h <= 12:
            out[k.strip().lower()[:30]] = h * 3600
    return out
NO_SCORE = frozenset(("mma", "boxing", "golf", "tennis", "racing", "cricket", "fighting", "wrestling", "motorsport"))
CARD = frozenset(("mma",))  # ESPN fight cards: event status + live bout round, no team score
# TheSportsDB strStatus -> state (lower case); anything else = no status (clock fallback)
T_POST = frozenset(("ft", "aet", "pen", "aot", "ap", "match finished", "finished", "fin", "ended", "final",
                    "after over time", "after extra time", "after penalties", "completed"))
T_OFF = frozenset(("pst", "canc", "abd", "susp", "postponed", "cancelled", "canceled", "abandoned", "suspended"))
T_IN = frozenset(("1h", "2h", "ht", "et", "bt", "p", "live", "in progress", "in play", "inplay", "q1", "q2", "q3",
                  "q4", "ot", "1st half", "2nd half", "halftime", "break time", "extra time", "penalty in progress"))
# Teamarr league code -> ESPN "<sport>/<league>" where it is not "<sport>/<code>" (Teamarr leagues table, 2.28)
PATHS = {"college-softball": "baseball/college-softball",
         "womens-college-field-hockey": "field-hockey/womens-college-field-hockey",
         "rwc": "rugby/164205", "wrwc": "rugby/289237", "6n": "rugby/180659", "trc": "rugby/244293",
         "natchamp": "rugby/17567", "super-rugby": "rugby/242041", "urc": "rugby/270557", "prem": "rugby/267979",
         "top14": "rugby/270559", "ercc": "rugby/271937", "epcr": "rugby/272073", "mlr": "rugby/289262",
         "cc": "rugby/270555", "npc": "rugby/270563", "urba": "rugby/2009", "itm": "rugby/289234",
         "lions": "rugby/268565", "om7s": "rugby/282", "ow7s": "rugby/283", "nrl": "rugby-league/3"}
# NCAA scoreboards: the plain one can miss divisions; groups tried in order until every wanted event is found
GROUPS = {"college-football": ("80", "90", "35"), "mens-college-basketball": ("50", "51"),
          "womens-college-basketball": ("50", "51"), "college-baseball": ("26",), "college-softball": ("31",)}
LABEL = {"mens-college-basketball": "NCAAM", "womens-college-basketball": "NCAAW", "college-football": "NCAAF",
         "college-baseball": "NCAAB", "college-softball": "NCAAS", "mens-college-hockey": "NCAAH",
         "womens-college-hockey": "NCAAWH", "eng.1": "EPL", "usa.1": "MLS", "esp.1": "LALIGA", "ger.1": "BUND",
         "ita.1": "SERIE A", "fra.1": "LIGUE 1", "uefa.champions": "UCL", "uefa.europa": "UEL", "nfl": "NFL",
         "nba": "NBA", "wnba": "WNBA", "nhl": "NHL", "mlb": "MLB", "ufl": "UFL", "cfl": "CFL"}
CLOSE = {"basketball": 6, "football": 8, "hockey": 1, "soccer": 1, "baseball": 2, "softball": 2, "lacrosse": 2,
         "rugby": 7}
# regulation periods (last one = "late"); college men's basketball plays halves
REG = {"basketball": 4, "football": 4, "hockey": 3, "soccer": 2, "baseball": 9, "softball": 7, "lacrosse": 4}
PER = {"basketball": "Q", "football": "Q", "hockey": "P", "lacrosse": "Q"}
# minutes per period (displayClock counts down); college men's basketball plays two 20 min halves
PLEN = {"basketball": 12, "football": 15, "hockey": 20, "lacrosse": 15}
_ABBR = re.compile(r"^[A-Za-z0-9&.'-]{1,12}$")
FOLLOW = re.compile(r"^[a-z0-9-]{1,20}:[a-z0-9.-]{1,60}:[A-Za-z0-9&.'-]{1,12}$")
FOLLOW_MAX = 50


def clean_follow(v):
    """prefs sportsFollow: a list of <= FOLLOW_MAX "<provider>:<league>:<ABBR>" keys (dupes dropped), or None."""
    if not isinstance(v, list) or len(v) > FOLLOW_MAX:
        return None
    out = []
    for k in v:
        if not isinstance(k, str) or not FOLLOW.match(k):
            return None
        if k not in out:
            out.append(k)
    return out


def _ts(s) -> int:
    if not isinstance(s, str) or not s:
        return 0
    try:
        d = datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        return 0
    if d.tzinfo is None:
        d = d.replace(tzinfo=timezone.utc)
    return int(d.timestamp())


def _s(v, n=120) -> str:
    return v.strip()[:n] if isinstance(v, str) else ""


def _abbr(v) -> str:
    v = _s(v, 12)
    return v if _ABBR.match(v or "-!") else ""


def parse_managed(js) -> list:
    """Teamarr /channels/managed -> [{cid, eid, prov, league, sport, a, h, aa, ha, t}] (bad rows skipped)."""
    rows = js.get("channels") if isinstance(js, dict) else js
    out = []
    for c in rows if isinstance(rows, list) else ():
        if not isinstance(c, dict) or c.get("deleted_at"):
            continue
        cid, eid = c.get("dispatcharr_channel_id"), c.get("event_id")
        if not isinstance(cid, int) or isinstance(cid, bool) or eid in (None, ""):
            continue
        out.append({"cid": cid, "eid": str(eid)[:40], "prov": _s(c.get("event_provider"), 20).lower() or "?",
                    "league": _s(c.get("league"), 60).lower(), "sport": _s(c.get("sport"), 30).lower(),
                    "a": _s(c.get("away_team")), "h": _s(c.get("home_team")),
                    "aa": _abbr(c.get("away_team_abbrev")), "ha": _abbr(c.get("home_team_abbrev")),
                    "t": _ts(c.get("event_date"))})
        if len(out) >= ROWS_MAX:
            break
    return out


def label(league: str) -> str:
    return LABEL.get(league) or league.upper()[:8]


def scorable(r) -> bool:
    return r["prov"] == "espn" and r["sport"] not in NO_SCORE and bool(r["league"])


def tracked(r) -> str:
    """Status source of an event: "espn" (team scoreboard / fight card), "tsdb" (TheSportsDB), "" = clock only."""
    if r["prov"] == "espn" and r["league"] and (r["sport"] not in NO_SCORE or r["sport"] in CARD):
        return "espn"
    if r["prov"] == "tsdb" and base(r["eid"]).isdigit():
        return "tsdb"
    return ""


def base(eid: str) -> str:
    """Provider event id without Teamarr's card part ("2646698-prelims" -> "2646698")."""
    return str(eid).split("-", 1)[0]


def path_of(r) -> str:
    p = PATHS.get(r["league"])
    if p:
        return p
    if "." in r["league"]:
        return "soccer/" + r["league"]
    return r["sport"].replace(" ", "-") + "/" + r["league"]


def dur(r) -> float:
    """Event length: the longer of Zapp's and Teamarr's (an unscored event must not drop off while its EPG block runs)."""
    sp = r.get("sport") or ""
    return max(DUR.get(sp, DUR_DEF), TDUR.get(sp, 0))


def _int(v):
    try:
        return int(float(v))
    except (TypeError, ValueError):
        return None


def _clock(sport, league, st, p, disp, name, short):
    """Short status text: "Q3 4:12", "H2 13:53", "P2 8:01", "OT 1:02", "HT", "67'", "Top 5th", "Final"..."""
    if name == "STATUS_HALFTIME":
        return "HT"
    if st == "post":
        if name in ("STATUS_POSTPONED", "STATUS_CANCELED", "STATUS_SUSPENDED", "STATUS_ABANDONED"):
            return name[7:].title()
        return (short or "Final")[:14]
    if st != "in":
        return ""
    if name == "STATUS_END_PERIOD" or sport in ("baseball", "softball") or sport not in PER and sport != "soccer":
        return (short or "")[:14]
    if sport == "soccer":
        return (disp or short or "")[:10]
    reg = 2 if league == "mens-college-basketball" else REG.get(sport, 4)
    if p is None or p < 1:
        return (short or "")[:14]
    tag = ("H" if reg == 2 else PER[sport]) + str(p) if p <= reg else ("OT" if p == reg + 1 else f"{p - reg}OT")
    return f"{tag} {disp}".strip()[:14] if disp else tag


def _progress(sport, league, st, p, disp, name):
    """How far a live game is, 0-100 (None = unknown, caller falls back to the clock): period + clock."""
    if st != "in":
        return None
    if name == "STATUS_HALFTIME":
        return 50
    reg = 2 if league == "mens-college-basketball" else REG.get(sport)
    if reg is None or p is None or p < 1:
        return None
    if p > reg:
        return 100
    if sport == "soccer":
        m = re.match(r"\s*(\d+)", disp or "")
        return min(100, int(m.group(1)) * 100 // 90) if m else (p - 1) * 50 + 25
    if sport in ("baseball", "softball"):
        return min(100, int((p - 0.5) * 100 / reg))
    ln = 20 if reg == 2 and sport == "basketball" else 10 if league in ("wnba", "womens-college-basketball") else PLEN.get(sport)
    left = None
    m = re.match(r"\s*(\d+):(\d+)", disp or "")
    if m and ln:
        left = min(1.0, (int(m.group(1)) * 60 + int(m.group(2))) / (ln * 60))
    elif ln and disp:
        left = 0.0 if name == "STATUS_END_PERIOD" else None
    done = (p - 1) + (1 - left if left is not None else 0.5)
    return max(0, min(100, int(done * 100 / reg)))


def parse_scoreboard(js, league="", sport="") -> dict:
    """ESPN scoreboard -> {event id: {as, hs, st, clk, late, close, aa, ha, an, hn}}; unknown shapes skipped."""
    if sport in CARD:
        return parse_card(js)
    out = {}
    evs = js.get("events") if isinstance(js, dict) else None
    for e in evs if isinstance(evs, list) else ():
        try:
            eid = str(e["id"])
            stat = e.get("status") or {}
            ty = stat.get("type") or {}
            st = ty.get("state") if ty.get("state") in ("pre", "in", "post") else ""
            name = ty.get("name") or ""
            comp = (e.get("competitions") or [{}])[0]
            sides = {}
            for t in comp.get("competitors") or ():
                if t.get("homeAway") in ("home", "away"):
                    sides[t["homeAway"]] = t
            if len(sides) != 2:
                continue
            a, h = sides["away"], sides["home"]
            sa, sh = (_int(a.get("score")), _int(h.get("score"))) if st != "pre" else (None, None)
            if name in ("STATUS_POSTPONED", "STATUS_CANCELED"):
                sa = sh = None
            p = _int(stat.get("period"))
            reg = 2 if league == "mens-college-basketball" else REG.get(sport)
            late = st == "in" and reg is not None and p is not None and p >= reg
            lim = CLOSE.get(sport)
            close = st == "in" and lim is not None and sa is not None and sh is not None and abs(sa - sh) <= lim
            out[eid] = {"as": sa, "hs": sh, "st": st,
                        "clk": _clock(sport, league, st, p, _s(stat.get("displayClock"), 10), name,
                                      _s(ty.get("shortDetail"), 30)),
                        "late": bool(late), "close": bool(close),
                        "pg": _progress(sport, league, st, p, _s(stat.get("displayClock"), 10), name),
                        "aa": _abbr((a.get("team") or {}).get("abbreviation")),
                        "ha": _abbr((h.get("team") or {}).get("abbreviation"))}
        except (KeyError, TypeError, AttributeError, IndexError):
            continue
    return out


def parse_card(js) -> dict:
    """ESPN MMA scoreboard -> {event id: {st, clk "R2 3:14", pg (bouts done), late (main event on)}}; no score."""
    out = {}
    evs = js.get("events") if isinstance(js, dict) else None
    for e in evs if isinstance(evs, list) else ():
        try:
            eid = str(e["id"])
            ty = (e.get("status") or {}).get("type") or {}
            st = ty.get("state") if ty.get("state") in ("pre", "in", "post") else ""
            bouts = [c for c in e.get("competitions") or () if isinstance(c, dict)]
            sts = [((c.get("status") or {}).get("type") or {}).get("state") for c in bouts]
            if st == "pre" and "in" in sts:
                st = "in"
            clk, pg, late = "", None, False
            if st == "in" and bouts:
                done = sum(x == "post" for x in sts)
                cur = sts.index("in") if "in" in sts else -1
                pg = min(95, done * 100 // len(bouts))
                if cur >= 0:
                    cs = bouts[cur].get("status") or {}
                    p = _int(cs.get("period"))
                    clk = (f"R{p} " + _s(cs.get("displayClock"), 6)).strip() if p and p > 0 else ""
                    late = cur == len(bouts) - 1  # the main event is the last bout
            elif st == "post":
                name = ty.get("name") or ""
                clk = name[7:].title() if name in ("STATUS_POSTPONED", "STATUS_CANCELED") else "Final"
            out[eid] = {"as": None, "hs": None, "st": st, "clk": clk[:14], "late": late, "close": False, "pg": pg,
                        "aa": "", "ha": ""}
        except (KeyError, TypeError, AttributeError, IndexError, ValueError):
            continue
    return out


def parse_tsdb(js, scored=False) -> dict:
    """TheSportsDB lookupevent -> {st, clk, as, hs} or None (no usable status: the clock decides)."""
    try:
        e = (js.get("events") or [None])[0]
        if not isinstance(e, dict):
            return None
        raw = _s(e.get("strStatus"), 40)
        k = raw.lower()
        if str(e.get("strPostponed") or "").lower() == "yes" or k in T_OFF:
            st, clk = "post", ("Postponed" if k in ("pst", "postponed") or not k else raw.title())[:14]
        elif k in T_POST or (not k and _s(e.get("strResult"), 400)):
            st, clk = "post", "Final"  # boxing: no status, but a result once the card is over
        elif k in T_IN or re.match(r"^\d{1,3}'?$", k):
            st, clk = "in", raw[:14]
        else:
            return None  # pre / unknown: TSDB often never leaves "Not Started" on fight cards, so pre is no proof
        sa, sh = (_int(e.get("intAwayScore")), _int(e.get("intHomeScore"))) if scored and st != "pre" else (None, None)
        return {"as": sa, "hs": sh, "st": st, "clk": clk, "late": False, "close": False, "pg": None, "aa": "", "ha": ""}
    except (KeyError, TypeError, AttributeError, IndexError):
        return None


def espn_date(t: int) -> str:
    """ESPN scoreboards are per US Eastern day: the event's ET date (fixed -5 h; -4 h would only move 00:00-01:00
    EDT starts, which ESPN lists on the next day either way)."""
    try:
        from zoneinfo import ZoneInfo
        return datetime.fromtimestamp(t, ZoneInfo("America/New_York")).strftime("%Y%m%d")
    except Exception:
        return (datetime.fromtimestamp(t, timezone.utc) - timedelta(hours=5)).strftime("%Y%m%d")


class Sports:
    def __init__(self, channels=None, hidden=None, url=TEAMARR_URL, http=None, clock=time.time):
        self.channels = channels
        self.hidden = hidden
        self.url = (url or "").strip().rstrip("/")
        self.off = not self.url  # no Teamarr configured: never reads the map, so never polls ESPN either
        self.http = http
        self.clock = clock
        self.rows = None  # Teamarr map rows (None = never loaded)
        self.map_at = 0.0  # last good read
        self.map_try = 0.0  # last attempt
        self.dur_at = -1e9  # last Teamarr durations read
        self.map_err = ""
        self._chans = None  # channel list object the map was read for
        self._map_task = None
        self.sc = {}  # (league, event id) -> score dict (+ "fin" epoch s of the first final seen)
        self.rev = 0  # bumps on map / score change
        self.lease = 0.0
        self._loop = None
        self.fails = {}  # league path -> (n, next try)
        self.grp = {}  # (league, event id) -> NCAA group that had it
        self.tsdb_at = {}  # TheSportsDB event id -> last read (TSDB_POLL apart)
        self.seen = {}  # follow key -> (name, league label): teams seen in the map since start
        self.calls = 0  # upstream calls (tests / Server debugging)
        self._memo = {}  # id(view) -> (view, rev, bucket, ev, tag)
        self.poll = POLL

    # ---- map -----------------------------------------------------------------------------------------------
    def _client(self):
        if self.http is None:
            self.http = httpx.AsyncClient(timeout=httpx.Timeout(TIMEOUT), headers={"User-Agent": UA},
                                          follow_redirects=False)
        return self.http

    def kick(self, chans=None):
        """Start a background map read when due (stale / channel list changed); never waits."""
        if self.off:
            return
        now = self.clock()
        if self._map_task is not None and not self._map_task.done():
            return
        if self._chans is None and chans is not None and self.rows is not None:
            self._chans = chans  # first sight of a list after a read: the base for "changed"
        due = (now - self.map_at > MAP_TTL and now - self.map_try > MAP_RETRY) or \
              (chans is not None and self._chans is not None and chans is not self._chans
               and now - self.map_try > MAP_MIN)
        if self.rows is None and now - self.map_try > MAP_RETRY:
            due = True
        if due:
            self.map_try = now
            self._chans = chans if chans is not None else self._chans
            try:
                self._map_task = asyncio.get_running_loop().create_task(self.load_map(chans))
            except RuntimeError:
                pass

    async def load_map(self, chans=None):
        if self.off:
            return False
        self.map_try = self.clock()
        try:
            self.calls += 1
            r = await self._client().get(self.url + "/api/v1/channels/managed", timeout=TIMEOUT)
            if r.status_code != 200:
                raise ValueError(f"HTTP {r.status_code}")
            rows = parse_managed(r.json())
        except Exception as e:
            self.map_err = type(e).__name__
            log.info("teamarr map read failed: %s", self.map_err)
            return False
        if self.clock() - self.dur_at > 3600:  # Teamarr's per-sport event length, hourly, best effort
            self.dur_at = self.clock()
            try:
                self.calls += 1
                d = await self._client().get(self.url + "/api/v1/settings/durations", timeout=TIMEOUT)
                if d.status_code == 200:
                    TDUR.clear()
                    TDUR.update(parse_durations(d.json()))
            except Exception as e:
                log.info("teamarr durations read failed: %s", type(e).__name__)
        if chans is not None:
            self._chans = chans
        self.map_at, self.map_err = self.clock(), ""
        if rows != self.rows:
            self.rows = rows
            self.rev += 1
            for r in rows:
                for ab, n in ((r["aa"], r["a"]), (r["ha"], r["h"])):
                    if ab and len(self.seen) < ROWS_MAX:
                        self.seen[f"{r['prov']}:{r['league']}:{ab}"] = (n or ab, label(r["league"]))
        if self.clock() < self.lease:
            self.touch_loop()  # a client is looking and the map just arrived: start scores now
        return True

    # ---- phases --------------------------------------------------------------------------------------------
    def window(self, r, now) -> bool:
        """The scores loop looks at this event now."""
        s = self.sc.get((r["league"], r["eid"]))
        if s and s.get("fin"):
            return now - s["fin"] <= KEEP
        if s and s.get("st") == "in":
            return True  # the API says live: keep reading until it says final, however long it runs
        t = r["t"]
        return bool(t) and t - PRE <= now <= t + dur(r) + AFTER

    def phase(self, r, now):
        """(st, status dict | None) for Live now / chips, or None = not shown. The API status decides; the clock
        (start + typical length) only when no API has a status for the event (status dict None = estimated)."""
        s = self.sc.get((r["league"], r["eid"])) if tracked(r) else None
        if s and s.get("st") not in ("pre", "in", "post"):
            s = None
        t = r["t"]
        if s:
            if s.get("fin"):
                return ("post", s) if now - s["fin"] <= KEEP else None
            if s["st"] == "in":
                return "in", s
        if not t:
            return None
        if now < t:
            return ("pre", s) if t - now <= SOON else None
        if s is not None:
            return ("pre", s) if now < t + dur(r) else None  # the API still says pre: a late start
        if now < t + dur(r):
            return "in", None  # FALLBACK: no API status, live by the clock (ev "est")
        return None

    # ---- list ------------------------------------------------------------------------------------------------
    def build(self, view, now) -> list:
        chans = (view or {}).get("channels") or []
        by = {c["id"]: c for c in chans}
        out = []
        if self.rows is None:  # Teamarr never answered: event channels by tvg_id, no scores
            for c in chans:
                if str(c.get("tvg_id") or "").startswith("teamarr-event-"):
                    out.append(self._ev(c, None, "", None, now))
            return out
        for r in self.rows:
            c = by.get(r["cid"])
            if c is None:
                continue
            ph = self.phase(r, now)
            if ph is None:
                continue
            out.append(self._ev(c, r, ph[0], ph[1], now))
        rank = {"in": 0, "": 1, "pre": 1, "post": 2}
        out.sort(key=lambda e: (rank[e["st"]], -(e["pg"] or 0), not e["close"], e["t"] or 0, e["num"] if e["num"] is not None else 1e9))
        return out

    @staticmethod
    def _pg(r, s, st, now):
        """Game progress 0-100 in steps of 5 (ESPN period + clock, else minutes since start); None unless live."""
        if st != "in":
            return None
        v = s.get("pg")
        if v is None and r.get("t") and now >= r["t"]:
            v = min(95, int((now - r["t"]) * 100 / dur(r)))
        return None if v is None else v // 5 * 5

    @staticmethod
    def _ev(c, r, st, s, now):
        r = r or {}
        s = s or {}
        lg, prov = r.get("league", ""), r.get("prov", "")
        aa, ha = r.get("aa") or s.get("aa", ""), r.get("ha") or s.get("ha", "")
        return {"cid": c["id"], "num": c.get("number"), "name": c.get("name", ""),
                "lg": label(lg) if lg else "", "sport": r.get("sport", ""), "league": lg,
                "a": r.get("a", ""), "h": r.get("h", ""), "aa": aa, "ha": ha,
                "as": s.get("as"), "hs": s.get("hs"), "st": st, "clk": s.get("clk", "") if st != "pre" else "",
                "t": r.get("t", 0), "close": bool(s.get("close")) and st == "in", "fin": int(s.get("fin") or 0),
                "est": st == "in" and s.get("st") != "in",
                "late": bool(s.get("late")) and st == "in", "pg": Sports._pg(r, s, st, now),
                "ka": f"{prov}:{lg}:{aa}" if aa and lg else "", "kh": f"{prov}:{lg}:{ha}" if ha and lg else ""}

    def listing(self, view):
        """(ev list, tag int) for a profile's channel view; memo per view + rev + 10 s."""
        now = self.clock()
        b = int(now // 10)
        k = id(view)
        hit = self._memo.get(k)
        if hit and hit[0] is view and hit[1] == self.rev and hit[2] == b:
            return hit[3], hit[4]
        ev = self.build(view, now)
        raw = json.dumps(ev, separators=(",", ":"), sort_keys=True).encode()
        tag = int.from_bytes(hashlib.blake2b(raw, digest_size=4).digest(), "big") & 0x7FFFFFFF if ev else 0
        if len(self._memo) > 50:
            self._memo.clear()
        self._memo[k] = (view, self.rev, b, ev, tag)
        return ev, tag

    # ---- scores loop -----------------------------------------------------------------------------------------
    def leagues(self, now) -> dict:
        """{(path, league, sport, date): {event ids}} of tracked events in window (TheSportsDB: ("tsdb:<id>", ...))."""
        out = {}
        for r in self.rows or ():
            src = tracked(r)
            if src and self.window(r, now):
                key = (path_of(r), r["league"], r["sport"], espn_date(r["t"])) if src == "espn" else \
                    ("tsdb:" + base(r["eid"]), r["league"], r["sport"], "")
                out.setdefault(key, set()).add(base(r["eid"]))
        return out

    def touch(self):
        """A client looks: keep / start the loop (only when some scorable event is in window)."""
        self.lease = self.clock() + LEASE
        self.touch_loop()

    def touch_loop(self):
        now = self.clock()
        if not self.off and (self._loop is None or self._loop.done()) and self.leagues(now):
            try:
                self._loop = asyncio.get_running_loop().create_task(self._run())
            except RuntimeError:
                pass

    def running(self) -> bool:
        return self._loop is not None and not self._loop.done()

    async def _run(self):
        try:
            while self.clock() < self.lease:
                if not await self.tick():
                    break
                await asyncio.sleep(self.poll)
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("sports loop")

    async def tick(self) -> bool:
        """One round: every league in window, CONC at a time. False = nothing in window (loop ends)."""
        now = self.clock()
        work = self.leagues(now)
        if not work:
            return False
        sem = asyncio.Semaphore(CONC)

        async def one(key, eids):
            n, nxt = self.fails.get(key[0], (0, 0))
            if now < nxt:
                return False
            if key[0].startswith("tsdb:"):
                if now - self.tsdb_at.get(key[0], -1e9) < TSDB_POLL:
                    return False
                if len(self.tsdb_at) > ROWS_MAX:
                    self.tsdb_at.clear()
                self.tsdb_at[key[0]] = now
            async with sem:
                try:
                    got = await self.fetch(key, eids)
                except Exception as e:
                    n += 1
                    self.fails[key[0]] = (n, now + min(self.poll * 2 ** n, BACKOFF_MAX))
                    log.info("scores %s failed (%s), backoff %d", key[0], type(e).__name__, n)
                    return False
            self.fails.pop(key[0], None)
            return self.merge(key[1], got, now)

        res = await asyncio.gather(*(one(k, v) for k, v in work.items()))
        if any(res):
            self.rev += 1
        return True

    async def fetch(self, key, eids) -> dict:
        path, league, sport, day = key
        if path.startswith("tsdb:"):
            self.calls += 1
            got = parse_tsdb(await self._get(f"{TSDB}/lookupevent.php", {"id": path[5:]}), sport not in NO_SCORE)
            return {path[5:]: got} if got else {}
        url = f"{ESPN}/{path}/scoreboard"
        groups = GROUPS.get(league)
        if not groups:
            self.calls += 1
            return parse_scoreboard(await self._get(url, {"dates": day}), league, sport)
        got = {}
        want = set(eids)
        known = [self.grp.get((league, e)) for e in want]
        order = sorted(set(g for g in known if g), key=groups.index) + [g for g in groups if g not in known]
        for g in order:
            self.calls += 1
            part = parse_scoreboard(await self._get(url, {"dates": day, "groups": g}), league, sport)
            for e in want & set(part):
                self.grp[(league, e)] = g
            got.update(part)
            if want <= set(got):
                break
        return got

    async def _get(self, url, params):
        r = await self._client().get(url, params=params, timeout=TIMEOUT)
        if r.status_code != 200:
            raise ValueError(f"HTTP {r.status_code}")
        return r.json()

    def merge(self, league, got: dict, now) -> bool:
        """Store the events of the map from one league answer; True when anything shown changed."""
        rows = {r["eid"]: r for r in self.rows or () if r["league"] == league}
        changed = False
        for eid in rows:
            g = got.get(eid) or got.get(base(eid))  # a card part ("-prelims") follows its event
            if not g:
                continue
            k = (league, eid)
            new = dict(g)
            old = self.sc.get(k)
            fin = (old or {}).get("fin") or 0
            if not fin and new["st"] == "post":
                # first seen final: now, but a game that should be long over ended about its typical end (+30 min),
                # so finals from hours ago do not come back as fresh chips when the loop starts late
                r = rows[eid]
                fin = int(now) if not r["t"] else int(min(now, r["t"] + dur(r) + 1800))
            new["fin"] = fin
            if new != old:
                self.sc[k] = new
                changed = True
        if len(self.sc) > ROWS_MAX:
            live = {(r["league"], r["eid"]) for r in self.rows or ()}
            self.sc = {k: v for k, v in self.sc.items() if k in live}
        return changed

    def teams(self) -> list:
        return sorted(({"k": k, "n": n, "lg": lg} for k, (n, lg) in self.seen.items()),
                      key=lambda t: (t["lg"], t["n"].casefold()))

    async def close(self):
        for t in (self._loop, self._map_task):
            if t is not None and not t.done():
                t.cancel()
        if self.http is not None:
            try:
                await self.http.aclose()
            except Exception:
                pass


# ---- glue ------------------------------------------------------------------------------------------------------
def _pid(request):
    from .profiles import of  # profiles imports this module (PREFS sportsFollow): late import, no cycle
    return of(request)


def _view(st, pid):
    """The profile's channel view from the cached list only (None before the first channel read)."""
    data = getattr(st.channels, "data", None)
    if data is None:
        return None, None
    return st.hidden.view(data, pid), data


def sync_sp(request):
    """/api/sync: the "sp" tag for the active profile (None = nothing to show). ?sp=1 renews the lease."""
    st = request.app.state
    sp = getattr(st, "sports", None)
    if sp is None:
        return None
    try:
        view, data = _view(st, _pid(request))
        sp.kick(data)
        if request.query_params.get("sp") == "1":
            sp.touch()
        if view is None:
            return None
        ev, tag = sp.listing(view)
        return tag if ev else None
    except Exception:
        log.exception("sports sync")
        return None


async def now_route(request):
    st = request.app.state
    sp = st.sports
    try:
        data = await st.channels.get()
    except Exception:
        return JSONResponse({"error": "dispatcharr unavailable"}, status_code=502)
    sp.kick(data)
    sp.touch()
    ev, tag = sp.listing(st.hidden.view(data, _pid(request)))
    etag = f'"sp{tag}"'
    h = {"Cache-Control": "private, no-cache", "ETag": etag}
    if etag in request.headers.get("if-none-match", ""):
        return Response(status_code=304, headers=h)
    # off: no scores by choice, not an outage (clients show no "scores not available" note)
    return JSONResponse({"rev": tag, "ok": sp.rows is not None, "off": sp.off, "ev": ev}, headers=h)


async def teams_route(request):
    st = request.app.state
    k = getattr(st, "kids", None)
    if k is not None and k.is_kid(_pid(request)):
        return JSONResponse({"teams": []}, headers=NS)
    st.sports.kick()
    return JSONResponse({"teams": st.sports.teams(), "off": st.sports.off}, headers=NS)


ROUTES = (("/api/sports/now", now_route, ["GET"]),
          ("/api/sports/teams", teams_route, ["GET"]))
