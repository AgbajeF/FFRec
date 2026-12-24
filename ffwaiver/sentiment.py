"""Community sentiment: how the fantasy crowd feels about each player on the waiver list.

What it reads (all free; the ones marked optional only run when their secret is set):

  * Google News search (RSS)   headlines from fantasy blogs and news sites, last 7 days
  * Bluesky post search         public posts that name the player, last 7 days.
                                Uses BLUESKY_HANDLE + BLUESKY_APP_PASSWORD when set,
                                otherwise tries Bluesky's public endpoint.
  * Reddit r/fantasyfootball    OPTIONAL. Reddit blocks anonymous requests, so this only
                                runs with REDDIT_CLIENT_ID + REDDIT_CLIENT_SECRET.
  * Sleeper adds vs. drops      what managers are actually doing in the last 24 hours

How the score works:
  Each post or headline is scored with a small fantasy-football word list ("breakout",
  "must add", "workhorse" count as positive; "bust", "fade", "committee", "ruled out" as
  negative; "not a must add" flips). Each source is averaged, then sources are blended
  with weights that grow with the number of posts. Sleeper's add/drop balance is blended
  in as one more voice. The result is a 0 to 100 score:
      60 and up   -> thumbs up
      41 to 59    -> thumbs middle
      40 and down -> thumbs down
  With fewer than 3 posts and no Sleeper signal it says "quiet" instead of guessing.

The thumbs are shown next to each pickup. They do NOT change the ranking: word-list
sentiment is noisy, and the ranking already uses usage, projections and trending adds.

Every public function catches its own errors. A failing source becomes a short notice.
"""
import base64
import html
import json
import math
import os
import re
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from xml.etree import ElementTree

from .http import FetchError, get_bytes, get_json

UP, MID, DOWN, QUIET = "up", "mid", "down", "quiet"
UP_AT, DOWN_AT = 60, 40
LOOKBACK_DAYS = 7
MAX_PLAYERS = 45

# ---------------------------------------------------------------------------- word list
# (pattern, weight). Patterns are matched on lowercase text at word boundaries.
POSITIVE = [
    (r"must[- ]add", 2.5), (r"league[- ]winner", 2.5), (r"smash( play| spot)?", 2.0),
    (r"break ?out( game| candidate| season| week)?", 2.0), (r"broke out", 2.0),
    (r"workhorse", 2.0), (r"bell ?cow", 2.0), (r"every[- ]down", 1.5), (r"lead back", 1.5),
    (r"rb1|wr1|te1|qb1", 1.5), (r"top[- ](5|10|12|15|20|24)", 1.0),
    (r"waiver (wire )?(targets?|adds?|priority|pick ?ups?|darling|gem)", 1.5), (r"pick ?ups?", 1.0),
    (r"stash", 1.0), (r"(buy|buying) (low|now|him)", 1.5), (r"sleeper pick", 1.5),
    (r"upside", 1.0), (r"ceiling", 0.8), (r"volume", 0.8), (r"target hog", 2.0),
    (r"bigger role|expanded role|increased role|larger role|more work|more touches", 1.5),
    (r"promot(ed|ion)|elevated|named (the )?starter|takes? over|starting job|will start", 1.5),
    (r"emerg(e|ed|es|ing)", 1.2), (r"surg(e|ed|ing)", 1.0), (r"rising|on the rise|stock up", 1.2),
    (r"exploded|explodes|dominat(ed|es|ing)|career[- ]high|big game|monster game|went off", 1.5),
    (r"impress(ed|ive|es)?|electric|explosive|stud|stellar|excellent|great", 1.0),
    (r"start (him|with confidence|'?em)|locked[- ]in|must[- ]start|auto[- ]start", 1.5),
    (r"trending up|hot hand|heating up|red[- ]hot", 1.5), (r"usage (spike|jump)", 1.5),
    (r"healthy|cleared|activated|returns? to practice|full practice|good to go", 1.0),
    (r"love|bullish|confident|excited", 0.8), (r"add(ed)? (him|now|immediately)", 1.5),
]
NEGATIVE = [
    (r"bust(ed|s)?", 2.0), (r"fade", 1.5), (r"avoid", 1.5), (r"stay away", 1.5),
    (r"drop (him|candidate)|droppable|cut bait|safe to drop", 2.0),
    (r"sit (him|'?em)|bench (him|'?em)|benched", 1.5), (r"trap", 1.2), (r"overhyped|over ?rated|fool'?s gold", 1.5),
    (r"committee|timeshare|time share|split (work|carries|backfield)", 1.5),
    (r"demot(ed|ion)|lost (the|his) (job|role)|reduced role|smaller role|fewer (snaps|touches|targets)", 2.0),
    (r"ruled out|will miss|placed on (ir|injured reserve)|to ir|season[- ]ending|torn|tears?|surgery", 2.0),
    (r"injur(y|ed|ies)|hurt|concussion|hamstring|ankle|knee|groin|questionable|doubtful|limited practice|did not practice|dnp", 1.0),
    (r"released|waived|cut by|suspend(ed|sion)", 2.0), (r"fumbl(e|ed|es|ing)", 1.0),
    (r"dud|disappoint(ing|ed|s)?|struggl(e|ed|es|ing)|ugly|awful|terrible|brutal|invisible|quiet game", 1.2),
    (r"regress(ion)?|unsustainable|touchdown[- ]dependent|td[- ]dependent|low floor", 1.2),
    (r"stock down|trending down|cooling off|fell off|dropped off|losing (snaps|work)", 1.5),
    (r"bearish|worried|concern(ed|ing|s)?|red flag", 1.0), (r"bad matchup|tough matchup", 0.8),
]
NEGATIONS = r"(not|no|isn'?t|aren'?t|wasn'?t|won'?t|don'?t|doesn'?t|never|hardly|nothing|without)"
_POS = [(re.compile(r"\b(?:" + p + r")\b"), w) for p, w in POSITIVE]
_NEG = [(re.compile(r"\b(?:" + p + r")\b"), w) for p, w in NEGATIVE]
_NEGATED = re.compile(NEGATIONS + r"\W+(?:\w+\W+){0,2}$")


def score_text(text):
    """Return a score in [-1, 1] for one post or headline, or None if it says nothing either way."""
    t = (text or "").lower().replace("’", "'")
    total, hits = 0.0, 0
    for pats, sign in ((_POS, 1), (_NEG, -1)):
        for rx, w in pats:
            for m in rx.finditer(t):
                s = sign * w
                if _NEGATED.search(t[max(0, m.start() - 30):m.start()]):
                    s = -s * 0.7          # "not a must add" leans negative, a bit weaker
                total += s
                hits += 1
    if not hits:
        return None
    return math.tanh(total / 2.5)


# ---------------------------------------------------------------------------- helpers

def _clean(s):
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", s or ""))).strip()


def _mentions(text, full, last):
    t = (text or "").lower()
    return full.lower() in t or (last and len(last) > 3 and re.search(r"\b" + re.escape(last.lower()) + r"\b", t))


def _focus(text, full, last):
    """Only the sentences that name the player, so a post about five players
    doesn't hand one player's bad news to the other four. '' if he isn't named."""
    # The full name must appear somewhere; a bare "Smith" could be anyone.
    if full.lower() not in (text or "").lower():
        return ""
    parts = [x for x in re.split(r"(?<=[.!?\n])\s+|\n+", text or "") if x.strip()]
    keep = [x for x in parts if _mentions(x, full, last)]
    return " ".join(keep) if keep else text


def _search_name(p):
    if p.get("position") == "DEF":
        return None
    first, last = (p.get("first_name") or "").strip(), (p.get("last_name") or "").strip()
    full = (p.get("full_name") or f"{first} {last}").strip()
    return (full, last) if full else None


# ---------------------------------------------------------------------------- sources

# "A or B: Who Should I Start?" pages are comparison templates, not opinions about one player.
_TEMPLATE = re.compile(r"who should i (start|sit|pick ?up|add|drop|trade)|\bor\b[^:]{0,80}:\s*who\b", re.I)


def google_news(full, team, now):
    """Fantasy headlines from the last week. Returns [{text, source, url, when}]."""
    q = f'"{full}" fantasy when:{LOOKBACK_DAYS}d'
    raw = get_bytes("https://news.google.com/rss/search",
                    {"q": q, "hl": "en-US", "gl": "US", "ceid": "US:en"}, timeout=20, retries=1)
    root = ElementTree.fromstring(raw)
    out = []
    for it in root.iter("item"):
        title = _clean(it.findtext("title"))
        src = _clean(it.findtext("source")) or "News"
        if src and title.endswith(" - " + src):
            title = title[: -len(src) - 3]
        try:
            when = parsedate_to_datetime(it.findtext("pubDate") or "")
        except (TypeError, ValueError):
            when = None
        if when and now - when > timedelta(days=LOOKBACK_DAYS):
            continue
        if _TEMPLATE.search(title):
            continue
        # Auto-generated question headlines ("X: Must-Add Pickup for Week 15?") say less than
        # a real take, so they count less.
        out.append({"text": title, "source": src, "url": it.findtext("link") or "", "when": when,
                    "weight": 0.5 if title.rstrip().endswith("?") else 1.0})
    return out[:40]


_BSKY_TOKEN = {}


def _bsky_token():
    if "t" in _BSKY_TOKEN:
        return _BSKY_TOKEN["t"]
    handle, pw = os.environ.get("BLUESKY_HANDLE"), os.environ.get("BLUESKY_APP_PASSWORD")
    token = None
    if handle and pw and not os.environ.get("FFWAIVER_FIXTURES"):
        try:
            req = urllib.request.Request(
                "https://bsky.social/xrpc/com.atproto.server.createSession",
                data=json.dumps({"identifier": handle, "password": pw}).encode(),
                headers={"Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=20) as r:
                token = json.loads(r.read()).get("accessJwt")
        except Exception:
            token = None
    _BSKY_TOKEN["t"] = token
    return token


_BSKY_DOWN = {}


def bluesky(full, now):
    if _BSKY_DOWN.get("down"):
        return None   # it refused once this run; don't keep asking
    since = (now - timedelta(days=LOOKBACK_DAYS)).strftime("%Y-%m-%dT%H:%M:%SZ")
    params = {"q": f'"{full}"', "limit": 50, "sort": "latest", "since": since}
    token = _bsky_token()
    if token:
        url = "https://bsky.social/xrpc/app.bsky.feed.searchPosts?" + urllib.parse.urlencode(params)
        req = urllib.request.Request(url, headers={"Authorization": f"Bearer {token}"})
        with urllib.request.urlopen(req, timeout=20) as r:
            data = json.loads(r.read())
    else:
        try:
            data = get_json("https://public.api.bsky.app/xrpc/app.bsky.feed.searchPosts", params, timeout=20, retries=0)
        except FetchError:
            _BSKY_DOWN["down"] = True
            raise
    out = []
    for post in data.get("posts") or []:
        rec = post.get("record") or {}
        likes = (post.get("likeCount") or 0) + (post.get("repostCount") or 0)
        handle = (post.get("author") or {}).get("handle") or "bsky"
        uri = post.get("uri") or ""
        rkey = uri.rsplit("/", 1)[-1] if uri else ""
        out.append({"text": rec.get("text") or "", "source": "Bluesky",
                    "url": f"https://bsky.app/profile/{handle}/post/{rkey}" if rkey else "",
                    "weight": 1 + min(2.0, math.log1p(likes) / 3)})
    return out


_REDDIT_TOKEN = {}


def _reddit_token():
    if "t" in _REDDIT_TOKEN:
        return _REDDIT_TOKEN["t"]
    cid, secret = os.environ.get("REDDIT_CLIENT_ID"), os.environ.get("REDDIT_CLIENT_SECRET")
    token = None
    if cid and secret and not os.environ.get("FFWAIVER_FIXTURES"):
        try:
            auth = base64.b64encode(f"{cid}:{secret}".encode()).decode()
            req = urllib.request.Request(
                "https://www.reddit.com/api/v1/access_token", data=b"grant_type=client_credentials",
                headers={"Authorization": f"Basic {auth}", "User-Agent": "ff-waiver-site/1.0"})
            with urllib.request.urlopen(req, timeout=20) as r:
                token = json.loads(r.read()).get("access_token")
        except Exception:
            token = None
    _REDDIT_TOKEN["t"] = token
    return token


def reddit(full):
    token = _reddit_token()
    if not token:
        return None   # not configured
    url = "https://oauth.reddit.com/r/fantasyfootball/search?" + urllib.parse.urlencode(
        {"q": f'"{full}"', "restrict_sr": 1, "sort": "new", "t": "week", "limit": 50})
    req = urllib.request.Request(url, headers={"Authorization": f"Bearer {token}", "User-Agent": "ff-waiver-site/1.0"})
    with urllib.request.urlopen(req, timeout=20) as r:
        data = json.loads(r.read())
    out = []
    for c in (data.get("data") or {}).get("children") or []:
        d = c.get("data") or {}
        votes = max(0, d.get("score") or 0)
        out.append({"text": f"{d.get('title') or ''}. {d.get('selftext') or ''}"[:2000], "source": "Reddit",
                    "url": "https://www.reddit.com" + (d.get("permalink") or ""),
                    "weight": 1 + min(2.0, math.log1p(votes) / 3)})
    return out


def sleeper_moves(kind, limit=300):
    data = get_json(f"https://api.sleeper.app/v1/players/nfl/trending/{kind}",
                    {"lookback_hours": 24, "limit": limit}, timeout=20, retries=1)
    return {str(r.get("player_id")): int(r.get("count") or 0) for r in data if isinstance(r, dict)}


# ---------------------------------------------------------------------------- blend

def crowd_score(adds, drops):
    """Sleeper add/drop balance as [-1, 1] with a confidence weight, or (None, 0)."""
    total = adds + drops
    if total < 50:
        return None, 0.0
    # Waiver targets almost always have more adds than drops, so the raw balance is
    # shrunk: Sleeper alone can lean a player up or down, but the chatter decides most.
    net = 0.6 * (adds - drops) / total
    return net, min(1.5, math.log10(total) / 2.5)    # 300 moves ~ 1.0, 5000+ ~ 1.5


def blend(items, adds=0, drops=0):
    """items: [{text, source, weight?}] already filtered to this player. Returns the summary dict."""
    by_src = {}
    scored = []
    per_pub = {}
    for it in items:
        s = score_text(it["text"])
        pub = (it.get("source") or "").lower()
        per_pub[pub] = per_pub.get(pub, 0) + 1
        src = "Reddit" if it["source"] == "Reddit" else "Bluesky" if it["source"] == "Bluesky" else "News"
        b = by_src.setdefault(src, {"n": 0, "sum": 0.0, "w": 0.0, "pos": 0, "neg": 0})
        b["n"] += 1
        if s is None:
            continue
        w = it.get("weight", 1.0)
        if it["source"] not in ("Bluesky", "Reddit") and per_pub[pub] > 3:
            w *= 0.1       # one site's many pages shouldn't outvote everyone else
        b["sum"] += s * w
        b["w"] += w
        if s > 0.15:
            b["pos"] += 1
        elif s < -0.15:
            b["neg"] += 1
        scored.append((s, it))

    num, den = 0.0, 0.0
    sources = []
    for name, b in by_src.items():
        if b["w"] > 0:
            avg = b["sum"] / b["w"]
            conf = b["w"] / (b["w"] + 4)          # 4 opinionated posts = half confidence
            num += avg * conf
            den += conf
        sources.append({"name": name, "posts": b["n"], "positive": b["pos"], "negative": b["neg"]})
    crowd, cw = crowd_score(adds, drops)
    if crowd is not None:
        num += crowd * 0.5 * cw
        den += 0.5 * cw
        sources.append({"name": "Sleeper", "adds": adds, "drops": drops})

    opinionated = len(scored)
    if den == 0 or (opinionated < 3 and crowd is None):
        thumb, score = QUIET, None
    else:
        val = num / den * min(1.0, 0.4 + 0.6 * den)   # thin evidence pulls toward the middle
        score = round(50 + 50 * val)
        thumb = UP if score >= UP_AT else DOWN if score <= DOWN_AT else MID

    scored.sort(key=lambda x: x[0])
    quotes = []
    if scored:
        best, worst = scored[-1], scored[0]
        if best[0] > 0.2:
            quotes.append({"tone": "up", "text": _clean(best[1]["text"])[:160], "source": best[1]["source"], "url": best[1].get("url", "")})
        if worst[0] < -0.2:
            quotes.append({"tone": "down", "text": _clean(worst[1]["text"])[:160], "source": worst[1]["source"], "url": worst[1].get("url", "")})
    return {"thumb": thumb, "score": score, "posts": sum(b["n"] for b in by_src.values()),
            "opinionated": opinionated, "sources": sources, "quotes": quotes}


# ---------------------------------------------------------------------------- main entry

def gather(picks, players, now, log=print):
    """Return ({player_id: summary}, notices). Never raises."""
    notices = []
    try:
        adds = sleeper_moves("add")
    except Exception:
        adds = {}
    try:
        drops = sleeper_moves("drop")
    except Exception:
        drops = {}
    if not adds and not drops:
        notices.append("Community sentiment: Sleeper add/drop counts unavailable.")

    status = {"news": 0, "news_fail": 0, "bsky": 0, "bsky_fail": 0, "bsky_off": 0,
              "reddit": 0, "reddit_fail": 0, "reddit_off": 0}

    def one(pick):
        pid = pick["player_id"]
        p = players.get(pid) or {}
        nm = _search_name(p)
        items = []
        if nm:
            full, last = nm
            for name, fn in (("news", lambda: google_news(full, p.get("team"), now)),
                             ("bsky", lambda: bluesky(full, now)),
                             ("reddit", lambda: reddit(full))):
                try:
                    got = fn()
                except Exception:
                    status[name + "_fail"] += 1
                    continue
                if got is None:
                    status[name + "_off"] = status.get(name + "_off", 0) + 1
                    continue
                status[name] += 1
                for g in got:
                    focus = _focus(g["text"], full, last)
                    if focus:
                        items.append(dict(g, text=focus))
        return pid, blend(items, adds.get(pid, 0), drops.get(pid, 0))

    targets = picks[:MAX_PLAYERS]
    out = {}
    with ThreadPoolExecutor(max_workers=6) as ex:
        for pid, summary in ex.map(one, targets):
            out[pid] = summary
    log(f"sentiment: {len(out)} players; news ok {status['news']}/fail {status['news_fail']}, "
        f"bluesky ok {status['bsky']}/fail {status['bsky_fail']}/skipped {status['bsky_off']}, "
        f"reddit ok {status['reddit']}/fail {status['reddit_fail']}/not set up {status['reddit_off']}; "
        f"sleeper adds {len(adds)} drops {len(drops)}")
    counts = {}
    for s in out.values():
        counts[s["thumb"]] = counts.get(s["thumb"], 0) + 1
    log(f"sentiment thumbs: {counts}")
    for pk in targets[:20]:
        m = out.get(pk["player_id"]) or {}
        src = ", ".join(f"{x['name']} {x.get('posts', '')}".strip() for x in m.get("sources") or [])
        log(f"  {pk.get('name')}: {m.get('thumb')} {m.get('score')} ({src})")
        for q in m.get("quotes") or []:
            log(f"      {q['tone']}: {q['text'][:110]} [{q['source']}]")
    n = len(targets) or 1
    if status["news_fail"] > n / 2 and status["bsky"] == 0:
        notices.append("Community sentiment is based on Sleeper adds and drops only right now (news and social search unavailable).")
    return out, notices
