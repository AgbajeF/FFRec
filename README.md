# Waiver Wire

A phone-friendly page that always shows the best waiver and free-agent pickups for **your** Sleeper team.
It rebuilds itself on a schedule with GitHub Actions and is hosted for free on GitHub Pages.
For a plain-language description of every feature and a log of changes, see [PRODUCT_SPEC.md](PRODUCT_SPEC.md).
There's no server, database or login.

| When (Eastern) | What the page shows |
|---|---|
| Sun 11:45 PM | **WAIVER CLAIMS: Preliminary list** (yellow) |
| Mon 11:30 PM → Tue 2 AM | Checks every 30 min. Once every game is final and the stats are posted, it publishes the **WAIVER CLAIMS: Final list** (green). If the data still isn't complete at 2 AM, it publishes anyway with a note. |
| Tue → Sat, 8 AM → midnight, every 2 hours | **FREE AGENTS: Add anytime** (blue): news, injuries and practice reports. Thursday's 6 PM check lands before Thursday Night Football. |
| Sun 10:00 AM and 11:45 AM | **GAME DAY: Check before kickoff** (orange): inactives, backups who just got the job, your players ruled Out. |

The free-agent and game-day checks only republish (and notify) when something **material** changes:
one of your players gets worse (e.g. Questionable → Out), a starter's injury opens a role, a player's
adds spike on Sleeper, or someone new enters the top 5. Otherwise they quietly do nothing. The Sunday
preliminary and Monday final lists always publish.

---


### Optional: notifications

Off by default. To get a Discord message when a list publishes or urgent news hits your roster:

1. In Discord: *Server Settings → Integrations → Webhooks → New Webhook → Copy Webhook URL*.
2. On GitHub: *Settings → Secrets and variables → Actions → New repository secret*,
   name `DISCORD_WEBHOOK_URL`, paste the URL.
3. In `config.json` set `"notifications": { "enabled": true, ... }`.

To turn notifications off again, set `"enabled": false` (or delete the secret).
Email works the same way: set `notifications.email.enabled` to `true`, fill in `to`,
and add `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASSWORD` secrets (for Gmail use an app password).

### Optional: more sources for the crowd thumbs

The community sentiment thumbs work out of the box with news headlines, Bluesky's public search and
Sleeper adds and drops. Two optional GitHub secrets add more:

- **Bluesky** (if its public search stops answering): create an app password at
  *bsky.app → Settings → Privacy and security → App passwords*, then add secrets
  `BLUESKY_HANDLE` (e.g. `you.bsky.social`) and `BLUESKY_APP_PASSWORD`.
- **Reddit r/fantasyfootball**: Reddit blocks anonymous reading. Create a "script" app at
  https://www.reddit.com/prefs/apps (Reddit may ask you to request API access first), then add
  secrets `REDDIT_CLIENT_ID` and `REDDIT_CLIENT_SECRET`.

The run log prints a `sentiment:` line saying which sources answered.

### Run it by hand

*Actions → Update waiver wire → Run workflow*:
- **mode**: `auto` builds the right list for right now. You can also force `waiver_prelim`,
  `waiver_final`, `free_agent` or `game_day`.
- **dry_run**: prints the list in the run log and attaches a preview of the page, without publishing.
- **now**: pretend it's a different time, e.g. `2026-10-11T11:50-04:00` (testing only).

On your own computer (Python 3.10+, no packages needed):

```bash
python run.py --mode auto --dry-run          # print the current list
python -m unittest discover tests            # run the tests
```

---

## How the recommendations work

1. **Available players** = every QB/RB/WR/TE/K/DEF (plus any other position your league starts) not on a roster in your league.
2. **Free agent vs. on waivers.** After games start, players lock onto waivers until Tuesday 3 AM ET.
   Recently dropped players stay on waivers for the league's `waiver_clear_days`.
3. **Points use your league's scoring** (`scoring_settings` from Sleeper). Your league is 0.5 PPR with bonuses.
4. Each player gets a score from:
   - **Usage trend** over the last 3 weeks: snap %, target share, carry share, red-zone looks (weighted more than points)
   - Recent fantasy points
   - Next week's projection
   - **Opportunity**: the starter ahead of him on the depth chart is Out, Doubtful, on IR or suspended
   - Sleeper trending adds (a secondary signal; big spikes get tagged "Trending: likely news")
   - Next week's opponent (points allowed to that position) or bye
5. **Your roster**: positions where you're thin, injured or have byes get a boost, and so do players who'd
   beat your weakest starter. In free-agent and game-day mode, replacements for your Out players and
   QB/TE/K/DEF streamers move up.
6. **FAAB**: a bid range as a % of your remaining budget. (Priority leagues get "worth a high priority?" advice.)
7. **Drop suggestion**: your least valuable bench player, protecting injured stars. K/DEF pickups swap with your current K/DEF.

## Start/Sit tab

The **Start/Sit** tab ranks your own roster for next week's lineup:

- **What to change in Sleeper**: who to start and who to bench compared with the lineup you have set
  now, plus a warning if a starting slot is empty. Players whose game already kicked off stay put.
- **Best lineup and bench**: each player's Sleeper projection, adjusted for the game's Vegas line and
  weather, with the over/under, spread, team implied total (and its rank that week) and the forecast.
  Bench players within about a point of a starter are marked **Close call**.
- **Games by over/under**: every game, highest total first, with both teams' implied totals and which
  of your players are in it.

How the adjustment works (kept modest, since Sleeper's projection already accounts for some of this):

- **Implied team total** = (over/under ± spread) / 2. A team implied for 10% more than that week's
  average gets about +5% (capped at ±15%). Defenses use the *opponent's* implied total instead.
- **Game script**: RBs on big favorites get a small boost; WR/TE on big underdogs get +3%.
- **Weather** (outdoor games within 7 days of kickoff, forecast for mid-game): wind of 15+ mph hurts
  kickers most, then QB/WR/TE; 20+ mph, rain and snow hurt more. Domes are marked and skip the forecast.

Sources, all free with no API key: the **ESPN scoreboard** betting line (preferred, freshest),
**nflverse** `schedules/games.csv` (`spread_line`, `total_line`, `roof`) as a fallback, and the
**Open-Meteo** hourly forecast. A suggested lineup swap, or very windy or snowy weather for one of your
starters, counts as a material change and republishes the page.

## Trends tab

- **Your players**: the last 6 weeks of snap %, targets, target share, air yards, carries and red-zone
  looks (Sleeper stats plus nflverse), with a **Role growing / shrinking** tag when the last two weeks'
  usage score clearly differs from the weeks before.
- **Expected vs actual points** from ffverse's `ffopportunity` model
  (`ep_weekly_{season}.csv`, scored full PPR and moved to your league's points per reception).
  Players 2.5+ points a game below expected over 3+ games are **Due for more**; 2.5+ above is
  **Running hot** (3.5 for QBs, 2 for TEs).
- **Sell high** (yours, running hot) and **Buy low around your league** (others' players with a
  real role who are due for more, with a button that opens the trade analyzer).

If the expected-points file is unavailable, the tab still shows usage.

## Trades tab

The page has a second tab, **Trades**, rebuilt with every list:

- **Suggested trades**: 1-for-1, 2-for-1 and 1-for-2 deals with every team in your league that make
  your starting lineup better, don't make theirs worse (or give them enough extra value to say yes),
  and are within about 10% on market value. Each one says who would start for you and for them.
- **Trade analyzer**: pick a team, tap players on each side, and see the value on each side, a verdict
  (fair / you win / you overpay), how each starting lineup changes, and who you'd have to drop.
- **Recent trades in your league**, graded with today's values.

How it judges a trade:
1. **Value** of every player. Redraft and keeper leagues use FantasyPros' rest-of-season consensus ranks;
   dynasty leagues use DynastyProcess's dynasty values (1QB or superflex). Ranks become values on
   DynastyProcess's curve (#1 is about 10,000, #50 about 3,200, #100 about 1,000), so stars cost more than depth.
   FantasyPros' ranks are full PPR, so for half PPR (or standard) they're re-ordered using each player's
   season so far: pass catchers slide down and runners and QBs move up. `config.json` → `trades.league_format`
   is `redraft` (the default); set it to `dynasty` or `auto` (use Sleeper's league type) to change.
   When FantasyCalc answers, its redraft ranks for your scoring (based on real trades) are averaged in.
2. **Market value** of each side: best player at full value, the next at 85%, then 72%, and so on.
3. **Team impact**: each team's best starting lineup by value plus a little bench depth, before and after.
   If a team receives more players than it sends, its weakest bench players are dropped first.

Trade suggestions stop after your league's trade deadline. If the value source is down, the Trades
tab says so and the waiver list is unaffected.

### Data sources

- **Sleeper official API**: league, rosters, users, transactions, players, trending, NFL state.
  The large player list is cached and refreshed at most every 12 hours (and before each game-day check).
- **Unofficial endpoints** (`ffwaiver/unofficial_sources.py`): Sleeper weekly stats and projections, and
  ESPN's scoreboard, injuries and news. These aren't officially supported and could change. If one fails,
  the page still builds and shows a small note such as "Projections unavailable this week."
- **DynastyProcess data** (`ffwaiver/trades.py`): free CSVs on GitHub, updated weekly: FantasyPros
  consensus ranks, dynasty values and a FantasyPros-to-Sleeper player id map (cached for 3 days).
  The ranks belong to FantasyPros, so keep this site for personal / league use.
- **FantasyCalc** (`ffwaiver/trades.py`): unofficial, keyless API. Optional; the page builds without it.
- **nflverse** (`ffwaiver/nflverse.py`): season-long weekly stats (target share, opponent points allowed)
  and the schedule. nflverse often posts a week's data on Tuesday; a missing update never breaks a run.

### Files

```
config.json                 your league settings
run.py                      entry point (scheduled or manual)
ffwaiver/schedule.py        Eastern-time schedule, modes, daylight saving handling
ffwaiver/pipeline.py        fetches data, decides preliminary/final, decides whether to publish
ffwaiver/recommend.py       scoring, roster needs, reasons, drops, FAAB advice
ffwaiver/trades.py          trade values, analyzer math, trade suggestions
ffwaiver/changes.py         "is this a material change?" rules
ffwaiver/render.py          the page (docs/index.html) and docs/data.json
ffwaiver/notify.py          optional Discord / email
.github/workflows/update.yml  schedules + "Run workflow" button
docs/                       the published site; docs/data.json is also the "previous list" used to spot changes
```

### Timing, daylight saving and late runs

GitHub's cron runs in UTC, ignores daylight saving time, and often starts scheduled runs late
(sometimes by hours). So the workflow wakes up every 30 minutes and the script works out, in real
Eastern time, which slot is open and hasn't run yet. A late run catches up instead of missing the
slot (for example, a game-day check that starts at 12:15 PM still runs before the 1 PM games), and
each slot runs only once. Most wake-ups find nothing to do and finish in seconds. Public repos get
these minutes free.

### Troubleshooting

- **The page didn't update.** Open *Actions* and look at the latest run. "Nothing scheduled" or
  "no material changes" are normal. A red run usually means Sleeper itself was down; the next run retries.
- **Schedules stopped.** GitHub pauses scheduled workflows in repos with no activity for 60 days. Each
  published list is a commit, so this only happens in the offseason. Re-enable it from the *Actions* tab.
- **Wrong team.** Set `my_roster_id` in `config.json` to your roster number.
