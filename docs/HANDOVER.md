# bb-betfair-bot – handover (Dec 2026)

Owner: Harry (hwashy00). Works on mobile; runs commands on the DigitalOcean server in a phone terminal.
Everything is TEST MODE – no automated betting. Judge by CLV / A/E vs BSP, not short-run profit.

## Server & running things
- Code: `~/bb-betfair-bot` (git) → deployed to `/opt/bbbot` by `bash deploy/update.sh` (restarts the bot).
  Update is safe while background jobs run (sqlite side files are excluded from rsync).
- Run jobs as the bot user, in the background, one heavy DB job at a time:
  `cd /opt/bbbot && (sudo -u bbbot .venv/bin/python -m bbbot <cmd> > /tmp/x.log 2>&1 &)`
- Secrets only in `/opt/bbbot/.env` (never in chat). Never print `client-2048.key`. Server is 1GB RAM:
  avoid holding big lists in memory.
- Cron (`/etc/cron.d/bbbot-nightly`): 17:30 UTC `nightly --tomorrow` (results → careers → rebuild index →
  tomorrow's lists logged, no Telegram).

## Sports (football etc.)
- Pinnacle (OddsPapi `pinnacle+30` + The Odds API) vs Betfair Exchange → Telegram alerts.
  `/sports` = CLV vs Pinnacle close (+2.96% over 36 alerts on 8 Dec), `/report`, `/alerts`, `/leagues`.
- Known issue: the feed's Pinnacle price sometimes differs from pinnacle.com (Villarreal U3.5: feed 2.04 vs
  site 2.23) – CLV measured on the same feed may flatter. Alerts now show "Pinnacle shown in feed", warn on
  8%+ edges, re-alert only on 3%+ better price. TODO: cross-check closing prices across both feeds.
- `unders` command: Under/Over 2.5 ROI from football-data.co.uk (free CSVs, ~20 leagues, 2015/16+).
- `fbdl` → `/opt/bbbot/football.sqlite` (football-data.co.uk 2012/13+, ~22 leagues: stats, referee, open +
  close Pinnacle/max/avg/B365/BFE for 1X2, O/U 2.5, AH). `fbedge [--only=market,luck,promoted,rest,ref]`
  tests angles by CLV (open Pinnacle vs de-margined close), split 2012-19 / 2019+.
- `dcmodel` = Dixon-Coles goals model (walk-forward, weekly refit, time decay) on football.sqlite: xG each
  side, 1X2, O/U 1.5/2.5/3.5, BTTS (stored in table dc_pred). Backtest vs Pinnacle close/open by league,
  market, season (1X2 2012+, O/U 2.5 2019+; no odds for O/U 1.5/3.5/BTTS -> calibration only).
  Summary to Telegram, full report on stdout. Pinnacle missing in fbdl data from mid-2025/26.
- `ownmodel` = own model: weekly walk-forward goals + shots-on-target + shots ratings, blended by a Poisson
  regression fitted on earlier seasons only; `own+op` also uses the Pinnacle opener. Tests log loss vs
  Pinnacle open/close, bets at the open (CLV, ★clv) and close. Summary to Telegram. dcmodel results (9 Dec):
  goals-only DC worse than Pinnacle in every league; value bets lose 6-9%. ownmodel (9 Dec): SOT ratings
  help (OU gap vs open +0.012 -> +0.008) but still worse than the opener everywhere, no CLV anywhere.
  Then added `blend` = Benter p ∝ p_open^a · p_own^b by season: b>0 (±SE) = our model adds to Pinnacle.
- ownmodel blend result (9 Dec): b<0 in every season (1X2 -0.114±0.030) -> own ratings add nothing to the Pinnacle
  opener. `cornerprobe`: Betfair has O/U 8.5-11.5 corner markets mainly on UEFA games, tiny liquidity (~5% of
  matches in historic files). `gapmodel` = Wheatcroft (2020) GAP ratings O/U 2.5 replication: 6 inputs, value
  bets vs best/avg/B365/Pinnacle open+close, shuffle p-value, CLV. Paper's profit was at max odds only.
- gapmodel result (9 Dec): reproduces the paper only at BEST open price (SOT+corners +1.3%, both periods,
  shuffle p 0.000); every closing price loses; Pinnacle open slightly negative; B365 open + but tiny n.
  `motivation` = end-of-season scan (live table, dead / fight / chase labels in last 8 games) vs Pinnacle CLV.
- motivation result (9 Dec): vs baseline CLV, dead-rubber OVERS (-1.0% vs -3.1%), relegation six-pointer
  DRAWS/UNDERS (-3.1/-2.7% vs -5.3%, both periods) and the dead side v fighting team are better than normal.
  Next: same angles at B365/best OPEN prices, O/U back to 2012 via max/avg columns.
- `xgdl` = Understat xG/npxG/PPDA/deep (top 5 leagues, 2014/15+) -> tables us_team + xg (linked to fb by date +
  fuzzy names). `gapmodel --top5` adds xG, npxG, xG+corners inputs like-for-like on those 5 leagues.
- TheStatsAPI trial (9 Dec): 200 requests total, 12/min; xG only on recent seasons (24/25 yes, 19/20 + 16/17 no).
  `statsprobe [--odds]` checks coverage / historical corner + card odds. Not worth paying for xG.
- `formscan` = Harry's angle: bad results but played fine (lost 3 / points below market expectation / tough fixture
  run, with SOT diff ok) backed next game; excess CLV vs same-price baseline, ROI close + best.
- formscan result (9 Dec, ROI first): 'points short 3+ over 5 vs Pinnacle-expected + SOT diff >= 0' = 5,732 bets,
  best open +4.7% ±1.8% (+4.8 | +4.6 by period), B365 open 0.0% but p=0.000 vs random same-odds bets (random ≈ -5%).
  'tough run now easier' was look-ahead (fixed: picks/bands on OPEN prices) -> nothing. Fade lucky winner away +13% n365.
- `bffbdl` = Betfair BASIC football MATCH_ODDS (2016+, our 10 countries) -> bf_mo (9am / -60 / -5 min LTP), linked to
  fb via bf_link. formscan adds 'BF 9am' / 'BF -5min' books after 2% commission by default (--comm= to change); `formscan --grid` =
  robustness of the points-short angle (short 2-4, window 4-6, SOT bar 0/0.5/1.0 per game).
- `anglelab` (9 Dec): all leads ROI-first. Best: back AWAY when HOME team won 3 while outshot: B365 open +12.1%
  (+12.0 | +12.2), n386, p 0.010; gradient (outshot 1+/game +17%, won 2 of 3 -1.6%). Dead-rubber overs / six-pointer
  unders ≈ breakeven at B365 but beat random. Six-pointer draws + backing the dead side: no.
- Travel + fatigue: `venuesdl` = Wikidata club coordinates -> team_geo (straight-line km); anglelab rest days use
  ALL competitions from Betfair markets (bffb.schedules) once bffbdl is done, else league games only.
- bffbdl now also keeps the IN-PLAY path: bf_ip = LTP every minute from kick-off (zlib JSON [[h,d,a],...]),
  read with bffb.inplay(db, market_id). Files done before in-play existed are re-fetched once automatically.
  9 Dec: Harry's free Soccer BASIC only covered 2016 -> add 2017-2026 on historicdata.betfair.com, rerun.
  Travel angles (anglelab): priced in, drop. Short rest: backing the RESTED side -13.6% at B365 - market may
  overrate fatigue; recheck with full all-competition schedules.
- `inplayscan`: underdog scores first -> priced win chance 2 min later vs actual, bets (back fav / draw, lay dog,
  back dog) at Betfair LTP after 2% commission; first goal detected from price jumps (draw falls; red cards excluded),
  checked against real HT/FT scores of linked matches.
- inplayscan result (10 Dec, ~50% of matches linked): NO overreaction when the underdog scores first - the scorer
  wins 1-4 pts MORE often than priced (slight underreaction, both periods). Back fav after it scores +0.8% at LTP,
  likely gone after spread / delay. 'Lay dog' ★ rows = artefact of laying at LTP (BASIC has no spread).
  Added: every goal tracked from price jumps (lead + equaliser rules), score check vs real FT scores, and
  'favourite level late on' (70' / 80', 0-0 vs score draw, fav bands) - priced vs actual + bets.
- Fav level late (10 Dec): where states are plausible (fav 1.5-2.5) priced ≈ actual within 1-2 pts at 70' and 80'
  -> efficient. '<1.5 at 0-0' rows are mis-detected (fav already ahead; FT score exact only 45%).
  `inplayscan --tune` grid-searches the detector against real HT/FT scores; `--det=up,down,eq,window` to use one.
- Football unlucky-loser model: Harry wants xG, not SOT. Understat still down (10 Dec); asking Sportmonks /
  FootyStats / StatsBomb how far back lower-league match xG goes before paying.
- TENNIS (10 Dec): `tennisdl` -> tennis.sqlite: Sackmann ATP/WTA stats (GitHub repo gone; Hugging Face mirror
  Aneeshers/tennis-sackmann-archive) + tennis-data.co.uk odds (2013+ xlsx, needs openpyxl). Joined on date + surname
  + initial. `tennisscan`: unlucky loser (lost with ≥50/52% points), bad run ok points, wrong-surface slump now on
  best surface, fade lucky winner (<48% points) - ROI at Pinnacle / best / avg / B365, random p, 2013-18 | 2019+.
  First result: unlucky loser ≥52% points n434: Pinnacle +8.0%±5.6 [+9.6|+6.8] p .034, B365 +5.7%, avg +4.7% p .014
  (≥50% ≈ breakeven - a gradient). Fade lucky winner +3.7% Pinnacle p .09. Wrong-surface slump: nothing.
- tennisscan extra unlucky-loser types (UNLUCKY in tennis.py, from the Sackmann score + break points): lost 2+
  tiebreaks (± ≥50% pts), made more / 3+ more break points than the winner, won more games but lost, lost a close
  deciding set (≤2 games/TB, ± ≥50% pts), any sign + ≥50% pts, ≥52% pts without retirements. Retirements/walkovers
  never count. `tennisscan --copy [--link]` = run on a snapshot (safe during bftennisdl; --link links Betfair so far).
- `tennisstyle [--copy]` (bbbot/tennisstyle.py, Harry 10 Dec: countered favourites): styles from last-365-day aces
  per service point x return points won (BIG/RET/ALL/LOW, tour medians monthly), court speed = tournament ace rate of
  earlier editions (FAST/MID/SLOW). Map of dog wins vs fair chance + extra games per (fav style, dog style, court);
  walk-forward: bet dogs only in cells that beat the market in earlier years; overs = extra games (no games prices).
  Needs aces: ts got EXTRA columns (aces, df, 1st in, svc games, height, hand, rank, minutes) - re-run tennisdl.
  `tennisdl --copy` = snapshot + link Betfair + download stats into tennis_copy.sqlite; `bftennisdl --markets` lists
  the tennis market types in Betfair's free files (for games-line prices).
- `tennismodel [--copy]` (bbbot/tennismodel.py): our own tennis price - Elo overall + surface, serve/return point
  model -> match chance (game/tiebreak/set maths), unlucky last result, aces/return x court speed, lefty, fatigue
  (minutes 3d, matches 14d, rest), h2h. Logistic per tour, walk-forward from 2016: own alone + blend with market
  (Benter). Bets at 5%+ value, fav/dog apart, Pinnacle/best/BF; log loss vs market; blend weights as z-scores.
- bftennisdl: NO country filter since 10 Dec - from 2024 most tennis markets have a blank country and were skipped
  (probe: 41 of 103 files on 12 Nov 2026). `bftennisdl --probe` compares. Re-run --from=2023-01-01 fills the gap.
- bftennisdl --inplay (14 Dec): MATCH_ODDS again with the per-minute in-play path -> tbf_ip (zlib JSON
  [[minute, ltp1, ltp2]...], minute 0 = turned in-play); own done list tbf_files_ip; refills tbf. For 'favourites a set
  down' (set end estimated from Sackmann set scores + match minutes). --type=COMBINED_TOTAL,HANDICAP: other market
  types kept whole in tbf_mkt (trimmed definition incl. bettingType/line fields/runner hc + final status, early/pre
  LTP per 'runnerId|hc', ticks); --show=TYPE prints a few. Layout to be decoded before an overs test.
- `bftennisdl [--from=] [--link]` (bbbot/bftennis.py): Betfair BASIC tennis MATCH_ODDS, singles, PRE-MATCH ONLY
  (no in-play kept) -> tbf (LTP 2h before scheduled start + last trade before in-play, pre-match tick count, winner),
  linked to todds -> tbf_link (bf_ok=0 when Betfair has no/different winner, e.g. walkovers void). Countries asked
  per month (get_collection_options), files listed day by day. Needs Tennis Basic added on historicdata.betfair.com
  (command warns if missing). `tennisscan` then adds BF early / BF pre-off / BF busy (≥ median ticks) after 2%
  commission + "Pin same" (Pinnacle on exactly the BF-linked matches) for a like-for-like comparison.
- `hotunders` (bbbot/hotunders.py, Harry's idea 10 Dec): back UNDER 2.5 when the market expects a hot match - bands
  by average OVER 2.5 price (<1.40 … 2.00+ cold) at opening and closing prices; under/BTTS-no hit rates vs Pinnacle fair;
  ROI at Pinnacle / B365 / avg / best; hot (<1.60) split top 5 vs other 17 leagues.
- `bbtest` (bbbot/bbuilder.py, 20 Dec, free bets -> accuracy not value): PL bet builders, 2-3 team legs (result/
  double chance, goals 1.5-3.5, BTTS, corners 8.5-11.5, cards 2.5-5.5; impossible combos left out). 'Similar matches'
  = K=400 nearest earlier matches (any league) on fair H/D, fair O2.5, expected corners + home share, expected cards,
  referee rate; joint landing rate vs legs multiplied. Test = PL 21/22 on, unseen. Next if it passes: builder checker.
- API-Football (APIFOOTBALL_KEY in .env; free plan = 2022-24 only, Pro $19 = all): `apifprobe` (coverage check:
  PL player stats 2014/15 on), `apifdl [--from=2014]` -> af_fix (fixtures, referee) + af_pl (per player per match:
  minutes, sub, position, shots, sot, fouls c/d, cards, goals, assists; null = 0). For player shots/SOT props.
- `apifdl --stats`: per match team stats (af_tstat: shots in/out box, blocked, fouls, corners, offsides,
  possession, passes/acc, cards, saves, xG) + line-ups (af_lineup: formation, coach; af_start: player grid row:col,
  starter). Newest first, 2 requests a match, resumable. For manager-style matchup tests.
- `apifplayers --match="A,B" [--fouls]`: quick player shots/SOT (opponent concession by shooter position) and
  fouls (v opponent's mirrored position fouls drawn) tables - untested.
- `bbcheck [--match= --legs=]`: live PL builder checker (Betfair fair 1X2/O2.5 anchors the legs, similar matches
  give the links).
- Football ideas not started: shots vs results (unlucky/lucky teams), fixture congestion, promoted teams /
  early season, referees & cards/corners, player props (needs paid player data).

## Racing (main project)
Data in `/opt/bbbot/history.sqlite`: results 12m, careers, Pro racecards since 2023-01, bookie odds history
(core horses + sample, since 2025-03), old races 2016-2023 (trainer results; SP only – no BSP before 2024).
Key commands: `factorindex` (rebuild ~13 min), `histreport --factors [--older|--old|--flat|--class=3]`,
`histreport --tissue`, `oddsdl --test`, `card`, Telegram `/card`.

SCRAPPED 23 Dec 2026 at Harry's request (removed from the bot, don't suggest it again; past picks stay in the database): Harry's CORE angle – NH handicap, back near last winning mark, poor lately,
mark has dropped (A/E ~1.06-1.09; best Class 4 and Ireland ~1.11-1.22; not Class 3; not 3m+ hurdles;
not on the Flat). Early price (first show, best bookie) ≈ +17% (⭐ +22%) vs ~+1-12% at BSP.
Negatives (fade/filter): won or ran close LTO in a weak ("cold") race, top weight in big field, won this
race last year, headgear 2nd-4th time, 3+ bumpers before hurdling.
Class 3 angle (promising, not proven): beaten far LTO in a weak race (1.08 / 1.39).
In progress 8 Dec: `histreport --factors --old` = third test on 2016-23 vs fair SP (incl. YEAR lines).

## Angle miner (bbbot/miner.py) – added 2026-12-08
- `python -m bbbot mine` (cron Sunday 03:00 UTC, Telegram summary; `/miner` shows the full latest list).
- Racing: every factor token + every pair, three periods (2016-19 / 2020-23 at fair SP, 2024-26 at BSP),
  A/E vs same-price horses per period, survivors must beat 1.03 in all 3 and 1.10 overall with z≥3.
  Luck check = same search on results simulated from market prices (`simulate_wins`).
- Engine is sport-agnostic: build a `miner.Data`, call `d.add(tokens: dict, price, won, day, event_id)` per
  selection (price = fair closing price, e.g. Pinnacle de-vigged), then `mine(d)` / `report(res)`.
  Periods come from `_period(day)` – for football, pass days mapped into the 3 periods you want.
  Football chat: plug in here rather than writing a second miner.
- RULE L (own SP from form v night-before bookies, 25%+ bigger, 20/1 or shorter; `ownsp.py`, live `ownlive.py`): passed 2025 and locked 2026 in GB
  jumps handicaps. RULE L IRELAND (`irish.py`, live `ownlive --ire`, own model + table `ownlive_ire`): passed both too. Paper only, 100 bets each.
  MARKS on both lists, bets unchanged: ⏱ quickest two at similar tracks (`ownclock`); ✅ the mixed price agrees (`tick.py`, table `owntick`, learnt once by
  `ownlive --learntick`, from `rules --patterns`). Judge each once, after 100 bets.
  NON-HANDICAPS (`rules --getsbacked`, live `ownlive --nhlog` = `nhlive.py`, table `nhlive`): starts from the 6pm bookie price; Ireland 2025 too few
  to judge (129 bets), so a QUIET paper log from 26 Dec, no Telegram. Judge after 100 bets; Ireland 2026 is still locked (`BB_FINAL=1`).
  Same idea tried and FAILED 24 Dec, don't re-open: jumps non-handicaps (`--novsp`, `--hasrun` on 2026), pace (`--pacesp`), breeding
  (`--breeding`), sire score (`--sirescore`), tennis at 2h (`tennismodel --sp`).

- 27 Dec 2026: JUMPS SEASON ONLY (`season.py`, 25 Sep - 30 Apr) at Harry's request: tests on the night-before prices and the evening lists. Models still learn from every month.
  Telegram: ONE Rule L message a day, GB + Ireland, the ten furthest above our price (`ownlive --tonight`); every bet is still logged and scored.
  Tried 27 Dec and FAILED, don't re-open: good old form added to rule L (`--oldform`), a model per class (`--classmodels`), 20/1 to 30/1 (`--bigprices`, failed on 2026).
  `--forgotten`: horses with good form from further back that has worked out get backed (2025, GB + Ireland) but aren't a bet on their own. 2026 not opened for it.

27 Dec 2026, evening: `ownlive --score --today` (or `--day=`) lists each Rule L bet of a day with price taken, SP and result, then both tallies.
Tried on 2025 and not used: `rules --rank10` (other ways of picking the 10), `--placers` / `--eachway` (win only is worth more), `--snipe` (Betfair the night
before v our price: anything higher -6.4%, 25%+ higher +2.2%, inside luck). `tennismodel --opening` (Challengers v Pinnacle's early prices) failed at 8am;
its September-December 2026 is unopened.
`ownlive --check` (27 Dec): live list put through the test's machinery. Bookie prices match; our price within 5% for 83% (bar was 85%), no lean either way; the
test's own bets on 26-27 Dec did just as badly (-1.4% v -0.1% live), so no fault behind the slow start. Paper until 100 counted bets.
`rules --ltoexposed`: last-time winners, exposed v unexposed, 2016-24; 2025 and 2026 not opened for it. (`--lto`, 20 Dec, had all of them together: 1-3% overbet.)
Result: `--ltoexposed` NOT SHOWN (exposed +2.3%, unexposed -0.8%, both inside luck). Not used.
GOOD OLD FORM (`--forgotten`) passed its one go at 2026 (GB +8.2%, Ireland +5.7% more backed than same-priced horses); as a bet by itself it failed again. Now a 🔥 on
rule L's list (`oldmark.py`, table `ownold`), set by `ownlive --tonight` and, for days already run, by `ownlive --score`. It never picks a bet. Judge once at 100 marked
bets: worth more against SP than the rest, as they'd be paid (last two lines of `ownlive --score --today`).
`rules --laid` (Harry's red flag, 27 Dec): rule L's bets that Betfair also has 25%+ too big at 6pm. 2025: +10.8% (264) v +23.8% (1,187), like with like -20.9% +-6.9%, worse on
both halves, but officially TOO FEW (95 on one half, 100 needed). Harry agreed, before it was run, to open 2026 anyway as an exception: same rule, same pass mark, one go.
`--laid` on 2026: PASSED (+5.5% on 296 v +19.1% on 1,342, like with like -20.5% +-6.8%). Now a ⚠️ on rule L's list (`laidmark.py`, table `ownlaid`), Betfair's price at the
minute the list was logged; set by `ownlive --tonight` and `--score`. It never drops a bet. Judge once at 100 marked bets: worth less than the clear ones, as they'd be paid.
A bigger price on Betfair than at the bookies is the WORST sign (look only: -2% in 2025, -5% in 2026), so never tell Harry to take Betfair because it's bigger.
28 Dec 2026, Harry: the evening message's ten are picked from bets WITHOUT a ⚠️; it says how many were left out. Every bet is still logged and scored, tallies unchanged.
`rules --nightrules` (28 Dec, Harry: 'go through all the rules at night before prices'): live rules C to K at the best MAIN bookie's 6pm price v SP, 2025 season, each judged on its
own. Checked against livetest.py's own picks. A and B need money on the day, so can't be done. 2026 opens per rule, only after a pass: BB_FINAL=1 ... --nightrules --only=K.
`--nightrules` result (2025): nothing beat SP at the night-before price. I -4.6% (498 bets, +9.2% v same-priced horses, FAILED), J -19.1% FAILED, the rest too few and all
below SP (K 65 bets, -7.8%, 2 won v 5.6). 2026 not opened for any. Every horse at the best main bookie: -14.1%.
`ownlive --why --horse="Name"` (`why.py`, 28 Dec): the race as we priced it and what pushed our price for that horse shorter / longer (LightGBM's own breakdown, against the
race's average). Commas for several horses, --day= for another day. Reads only.
`rules --hadday` (29 Dec, Harry on The Clonmel Kid: 'fancied and didn't do anything is a massive red flag'): rule L's bets whose last jumps run was 5/1 or shorter and
beaten 10+ lengths or a DNF, let off if second to a horse that has won since. Shows a scale (6 to 20 lengths). 2025 first; 2026 once after a pass (BB_FINAL=1).
The model treats a short SP last time as a plus whatever the horse did.
Result: `--hadday` FAILED on 2025 (red flag +19.3% on 202 v +22.1% the rest; like with like -2.8% +-8.4%; no better at any number of lengths from 6 to 20). 2026 not opened.
Look only, same run: rule L's bets that were BIGGER than 5/1 last time and flopped +27.6% (691); 5/1 or shorter and ran all right +11.9% (292); fancied last-time winners +7.3% (97).
29 Dec: `--hadday --sample` (25 red-flag bets at random: +2.6%, an unlucky draw) and `--hadday --spread`: rule L's 2025 bets are broad, not a few freak prices - average +21.7%,
middle bet +11.5%, 58% shorter, +20.5% without the ten biggest, +13.2% without the best 5%. `rules --bymonth`: rule L's test bets month by month, 2025 and 2026 (a look) - is
the edge fading into the live period (live: 44 bets, about level, 48% shorter)?
`rules --lowclass` (29 Dec, Harry: 'only class 4 handicaps and 5 ... class 3 and they've got no hope'): rule L's GB bets at the main bookies, Class 4-5 against Class 1-3,
like with like. 2025 is where the idea came from (earlier looks: +28% v +14 to +18%); 2026 has never been split by class and is the test: BB_FINAL=1, once, after 2025 passes.
A pass on 2026 = evening list Class 4-5 only in GB (not built yet).
`rules --nowlist` (29 Dec, a look): Class 4-5 and no ⚠️ together. List +26.3% (2025), +20.0% (2026); in Class 4-5 a ⚠️ is 1 bet in 12 and no worse, the bad pile is Class 1-3 with a ⚠️.
So from 29 Dec the evening message (`ownlive.tonight`) sends EVERY GB Class 4-5 bet plus Ireland, no limit of ten, and a ⚠️ is only a mark on the line (Harry: 'send through every class 4/5, leave the others, don't worry about !').
30 Dec: Harry asked for the original rule L (every class), then the same morning 'sorry I only want class 4/5' - so the message STAYS every GB Class 4-5 bet plus Ireland, no limit, 🔥 and ⚠️ as marks. Everything is still logged and scored. Leave the list alone until 100 counted GB bets.
`rules --bybreak` RESULT 30 Dec: horses off 60+ days no worse (+29.2% on 461 v +20.8% on 1,805; like with like +16.5% in 2025, +0.8% in 2026). They stay in.
`rules --byprice` (29 Dec, a look): the list by price taken. 14/1-20/1 +23.7% both years (974 bets), as good as the rest; under 5/1 weakest (+12.6%). Big prices stay.
`rules --freshtype` (30 Dec, Harry: 'filter which horses can run fresh or not ... test it without looking at price before'): each horse typed from its past spells (RPR of the fresh run less the 2nd/3rd runs back; 4lb either way, 2+ spells), handicaps 2016-24 v same-priced horses. Pass marks in `bbbot/freshtype.py`. 2025/2026 shut for it. A YES on 1 = put it on rule L's bets. RESULT 30 Dec: NOT SHOWN (goes-fresh -1.4%, needs-a-run -2.3%, gap +0.9% give or take 12.4%; 53% couldn't be typed; every runner back from a break -0.2% v SP). Types dropped. Breaks there are counted in jumps and bumper runs only.
`rules --rule4` (30 Dec, a look; Harry: 'can't it work out the rule 4 ... or did we just test every bet that didn't have non-runners'): it was the second - every rule L test bins races that prices show lost a runner after 6pm (`bspguess.build`). This puts them back, paid with Rule 4 estimated from the hole in the book, and counts races where an outsider came out unnoticed (named in `bflate` / results). ALL BETS AS PAID is what to expect. `bspguess.read` = the prices before any race is binned.
`--rule4` RESULT 30 Dec: HOLDS UP. All bets as paid +26.5% (2025), +20.3% (2026), +23.1% on 2,687; races that lost a runner +28.9% / +20.4% after the cut. The old test had missed withdrawals in 743 races, worth 0.8% (+23.1% -> +22.3%); 413 of 2025's GB races and 75 Irish couldn't be checked by name.
`rules --noground` (30 Dec, a check): rule L learnt again with today's ground hidden, against knowing it. The live bot reads the night-before ground off the card, so the truth is in between. Never a live rule.
`--noground` RESULT 30 Dec: HOLDS WITHOUT IT (+26.0% / +20.3% with no ground at all v +26.5% / +20.3%).
`rules --roi` (30 Dec, a look; Harry: 'what's the actual roi of the model on class 4/5 instead of beating bsp'): real profit and loss of the list in the test, as paid.
`ownlive --check` AGAIN 30 Dec (26-30 Dec, 52 races): bookies' prices MATCH (99%); OUR PRICE DOES NOT (78% within 5%, bar 85%, no lean) - cause not found yet, but not the reason for the losses: the test's way -6.7% on 61 v live -5.6% on 59, 55 on both. No run of 59 bets in 2025 was that bad (worst -3.8%). Typical miss from SP: 2025 us 39%, best bookie 46%; now us 42%, bookie 37%.
`rules --sharper` (30 Dec, a look): are the bookies nearer to SP for good or just at Christmas - 'the pull' month by month, same weeks a year apart.
`--roi` RESULT: GB Class 4-5 +26.1% (give or take 15%) on 2,133; whole list +28.1% on 2,687; same horses at SP +3-4%; any 41 in a row lost money 36%, -32% or worse 15%.
`--sharper` RESULT 30 Dec: NOT SHRINKING year on year (-8% in spring and in autumn, inside the give or take), BUT the pull fell late: Oct 2026 +65%, Nov +52%, 1-11 Dec +38%, 26-30 Dec +30% (last Christmas +64%), and it's OUR miss from SP that grew, not the bookies' that shrank. Class 1-3 pull +36-44% v +54-70% on the list's races.
SUSPECT: `nightly` fetches each day's results ONCE, the evening after, and never again, so a rating (RPR) that turns up or is altered later never gets in; the test's years were downloaded in one go long after. `ownlive --inputs` (30 Dec) checks it, and every number our price is made from against last year. FIRST RUN 30 Dec: the ratings part was void (looked for `rpr`; this feed calls it `performance_rating`), fixed, to be run again. The rest stands: no runners missing; SP, mark, beaten distance as stored; only 3 of 56 numbers moved against last year (ground 2.42 -> 1.74, a drier autumn; change of ground; sire rate), each 1% or less of our price.
`--inputs` SECOND RUN 30 Dec: ratings are fine too (56-60% have one, same now as when stored; 4% changed, by 1-2lb). NO FAULT IN THE DATA.
`rules --reteach` (30 Dec): is the bot out of date? Same recipe taught on every race up to just before the ones it prices, v the live model. Pass marks in `bbbot/reteach.py`. The live model file isn't touched; a YES means building the switch.
`--reteach` RESULT 30 Dec: KEEP THE ONE WE HAVE. 2025 +26.1% v +26.5% (worse), 2026 +22.1% v +20.3%, pull Nov-Dec +52% v +48% (needed 5 points). The live days did NOT get in (n0), cause not looked into; 2025 had already failed it.
`rules --bygap` (30 Dec, a look; Harry: 'did we test the bigger gap, like only backing 50%'): the list by price over ours. A YES earns a mark, not a change.
`--bygap` RESULT 30 Dec: YES. As paid, 50%+ over ours +39.0% (2025) / +31.7% (2026) v 25-50% +18.2% / +12.2%; at like prices +20.6% / +20.0%. Rises all the way: 50-75% +25%, 75-100% +38%, double or more +65%. 50%+ is about 3.6 a day. So: a ⭐ on the evening list and day sheet with its own score (`bbbot/gapmark.py`, judged at 100 ⭐ bets on the list). It drops nothing.
TRAINER INTENT (30 Dec, Harry's new line of ideas: 'nothing to do with form, simply trainer targets and intent'; he brings the signals). First: `rules --lastone` - a yard sends 2 or 3 horses 110+ miles, the earlier ones come nowhere, back the last. 2016-24 v same-priced horses at SP; day-of bet, so not a rule L thing. 2025/2026 shut.
`--lastone` RESULT 30 Dec: NOT SHOWN, the wrong way if anything (-8.3% give or take 8.3% on 2,360, down on both halves; an earlier one ran well -2.8%; local yard +2.9%). Binned.
`rules --fartrips` (30 Dec): the top 15 UK yards (by the year before), every runner sent 110+ miles, ROI at SP, winners a trip, yard by yard. 2016-24, 2025/2026 shut.
`--fartrips` RESULT 30 Dec: NO (really 2017-24, 2015's winners aren't on file). 8,941 far runners ROI -11.4%, 1,555 won v 1,607; 0.32 winners a trip, at least one on 28% v 29% by price; no yard passed.
`rules --smalltrips` (30 Dec, Harry: 'it's the small trainers really and do class 3/4/5 only'): yards with 10-99 runners the year before, Class 3-5, 110+ miles. 2025/2026 shut. `rules --allyards`: the same for every yard, any size (asked for before the small result was seen).
`--allyards` RESULT 31 Dec: NOT SHOWN. 28,550 far runners ROI -11.0%, 4,140 won v 4,204; small yards far -5.3% v prices, ROI -20.7%; 11 of 152 yards well above their prices, luck gives about 9. DISTANCE IS DEAD (lone raider, last of 2-3, top 15, everyone). Not yet tried: a yard's record at the track when it seldom goes.
`rules --jockone` (31 Dec, jockey intent): mid-range jockeys (21st-80th the year before) with one ride at a meeting, or two and the first came nowhere. Class 3-5, 2025/2026 shut.
`--jockone` RESULT 31 Dec: NOT SHOWN, both (really 2017-24). One ride 1,819 won v 1,839, ROI -10.5%; two rides, first flopped, the second 488 v 500, ROI -16.5%.
`rules --nightintent` (31 Dec, Harry: 'night before prices and do trainer night before too'): every intent signal is bang on SP, so do they SHORTEN from the 6pm price? Six signals (far yard, its only runner, small yard far, mid-range jockey's only ride, the same at a track he hardly uses, any jockey's only ride 110+ miles from the middle of where he rode the year before), GB Class 3-5 handicaps, 2025, 2026 shut. A pass needs 2026 before it's a mark.
`--nightintent` RESULT 31 Dec: none of the six. Far yard -0.6%, lone runner -1.6%, small yard -2.6%, mid-range only ride -3.4%, any jockey far from his patch -4.0% against others at the same price. ONE THE WRONG WAY: mid-range jockey's only ride at a track he hardly uses -8.2% (give or take 4.5%), both halves, 27% shorter v 34%. Offered as a red flag mark if it passes ONE go at 2026; Harry hasn't answered. 2026 still shut for it.
`rules --jockup` (31 Dec, Harry: 'jockey upgrades, however not the big jockeys ... that don't ride very often for the trainer in the last year'). 2025 night-before price judged, SP 2017-24 to look at. 2026 shut.
`--jockup` RESULT 31 Dec: the quiet upgrade had only 55 horses, TOO FEW. BUT, to look at only: UPGRADE TO A TOP 20 JOCKEY at the night-before price +6.6% v SP (give or take 5%) on 554, +18.3% v others at the same price, 47% shorter; a DOWNGRADE -19.6%, -11.3% v same price on 1,054. At SP 2017-24 those upgrades won 7.4% LESS than their prices. Offered: check how often jockeys change overnight (the test uses who rode), then ONE go at 2026. Not agreed yet.
`rules --farride` (31 Dec, Harry: 'change the travelling time to five hours plus for one ride'): any jockey, one ride, 185+ miles from his main yard (or the middle of his rides). 2026 shut.
`--farride` RESULT 31 Dec: NOTHING. At SP 5h+ 556 won v 564 (-1.3%) on 3,903; 7h+ -13.4%, ROI -29.8%. Night before 2025: 250 horses -14.8% v SP, -5.2% v same price (90/160, too few). Travel is done with.
HARRY 31 Dec: ALL TESTS MUST BE JUDGED ON NIGHT-BEFORE PRICES (2025 from 17 March; 2026 locked). SP is to look at only.
`rules --jockbig` (31 Dec): the switch to a top 20 jockey, by the jockey the CARD named, not who rode. CORRECTION: the night-before cards were never saved (`cards` was fetched after the day), so step one is whether the cards ever differ from who rode (0.5%+ to be trusted). BB_FINAL=1 opens 2026 once, only after a pass on trusted cards. From 31 Dec the evening job saves tomorrow's jockeys (`nightjock`); `ownlive --jockeys` does it by hand and prints how many changed.
`rules --windlog --today`: today's runners that are in the wind log, with the gust forecast for each race.
`rules --windlog` (1 Jan 2027, Harry at Exeter in a gale: 'get the weather for the past year, find the windy days and courses, record every horse's result and who ran well'): hourly wind from Open-Meteo (tables `wind`, `windrun`), 40mph+ gusts round the off, rating against its own usual, spreadsheet to Telegram; `--day=` / `--horse=` look one up. Ratings only, NO PRICES, so 2026 is still shut for a betting test. Next idea, not agreed yet: proven stayers (placed 2f+ further) on windy days at night-before prices, 2025.
`--windlog` RESULT 1 Jan 2027: 45 windy jumps meetings, 2,226 jumps runs in 2026. Ran well 33% windy v 31% calm. Ran well in wind, then next time: 3 of 11 windy, 144 of 288 calm - too few to say it repeats. Written up as a doc for Harry. Offered: wind back to 2016 (repeat check, and 2025 wind for the stayers test).
`rules --windyears` (1 Jan 2027, Harry: 'do the older years'): jumps-season wind back to 2016 (Open-Meteo, paced under its free limits, newest first, resumes, stops 17:10-18:20 UTC). JUDGED: a good run in the last WINDY race (40mph+) must tell us more about this windy race than the CALM race before it did. Gust bands to look at only. Ratings only, no prices. Adds the older windy runs to `windrun`. Next after it: proven stayers on windy days, 2025 night-before prices (not agreed yet).
`--windyears` RESULT 1 Jan 2027: REAL by the bar set (40mph+: last windy race tells 5.6 points more than the calm one before it, give or take 4.4; 30mph+ 4.2, give or take 1.5), no cut-off gust, just gradually more non-finishers. HOLE, told Harry: the calm run was always OLDER, and windy often means soft. Fairer check offered (calm run AFTER, similar ground), he said 'not yet'. `--jockbig` RESULT: passes but CAN'T TELL (cards name a non-rider 10 times in 28,067, so written over); waiting on `nightjock`.
`rules --crossbar` (1 Jan 2027, Harry's hot form idea, REWRITTEN the same afternoon from his Soldier's Leap example before any result was seen): 2nd/3rd last time within 5 lengths, no jumps win this season, ran in 60 days, beaten by a BETTER HORSE = any one of: its race before was hot, highly tried (Class 1, or won Class 2+, in a year), ran well since. No limit on runs, no ratings. GB + Ireland together, night-before prices 2025, counts first then loosens in a fixed order; 2026 once after a pass.
`--crossbar` RESULT 1 Jan 2027: NOT SHOWN. 537 horses -11.1% v SP, +2.4% v same price (give or take 3.5), 88 won v 89; the better horse added 0.8 points (give or take 5.4). 2026 not opened.
`rules --samespot` (1 Jan 2027, Harry: hot form only 'at tracks that are similar with the same ground'): hot run in the last year but not last time, wrong track or ground every time since, its track type and ground back tomorrow. Night-before 2025, counts first, then loosens in a fixed order; 2026 once after a pass. Excuses tightened by Harry the same evening, before any result: a wrong track only excuses it if it has never run well at that type (in a race less than two classes below the hot one); wrong ground at a right track needs a run within 12 lengths. Prints five examples with no results. Stiff = courses.py plus EXETER_GROUP; Windsor sharp (courses.py still has it galloping, left alone because rule L learnt on it).
`--samespot` RESULT 1 Jan 2027: the rule TOO FEW (64 and 60 at the loosest step, 8 lengths and 90 days; +9.7% v same price). TO LOOK AT ONLY: its conditions back but no excuse 1,022 horses, -4.2% v SP, +9.5% v same price (give or take 3.0), 151 won v 134; a hot run in DIFFERENT conditions +4.6% (2.2). So the excuse is dropped.
`rules --hotspot` (1 Jan 2027): that lot without the excuse, fixed. Two checks on 2025 before 2026 is used: against horses with the same good run in the same conditions where nobody has won since, and without the ones that are already fire (`forgotten.py`). Both must pass, then BB_FINAL=1 once.
`--hotspot` RESULT 1 Jan 2027: NOT BOTH, 2026 not opened. Hot in its conditions +9.8% v same price (2.9) on 1,146, but only +4.0% (give or take 4.2) better than the same good run where nobody has won since, and the ones that aren't already fire only +3.5% (3.9). 581 of 1,146 were fire already: those +14.8% (4.1), +1.1% v SP; fire without the conditions +10.3% (2.5). So the fire mark IS the hot form edge; last-time-out and conditions versions are done with. Don't re-open on 2025.
`docs/EYE.md` (from 1 Jan 2027): Harry's own calls on rule L's list (crossed off / liked), written down the night before. Fill in SP and result after racing.
`rules --smallfield` (1 Jan 2027, from 'From The Clouds looks an awful bet'): rule L's list by field size, and bets where our own price is longer than an even share of the race. Both years open already, so it can only show a hole.
NEXT, AGREED 1 Jan 2027, NOT BUILT: FALLS. `ownsp.py` counts any non-finish as beaten 60 lengths (Risk It All, unseated, priced ~58% longer for it). Harry: 'scratch falls off normally, unless the write up says was weakening when fell out; if it says was making headway, 2 out, fell last, every chance'. Comments are in the stored results (`factors.py` reads `comment`). Three sorts: going well / can't tell (ignore the run) / weakening (counts against it). Test the night-before price first; only then re-teach rule L.
`--smallfield` RESULT 1 Jan 2027: NO HOLE, the opposite. 7 or fewer +29.7% on 872, 8-11 +22.2%, 12+ +15.4%; small fields +13.1% v the rest at the same price (5.7), both years. Small field AND an outsider to us (From The Clouds) +31.0% on 454. Nothing changed.
`rules --clouds`: those 454 listed with NO RESULTS for Harry to cross off (`--cross=`), a blind test of his eye; the first go counts (table `eye`). NEVER tell him a result from it before he's sent his numbers. Falls test still next.
`rules --eyerules` (1 Jan 2027): Harry found the blind list too slow after 15 calls, so his reasons became five rules (form, ground, old, break, trip), run on all of rule L's night-before bets. The bets are now kept in `lbets.json` (next to the database), so any later look at rule L's list takes a minute, not 20: use `eyerules.bets`.
`--eyerules` RESULT 1 Jan 2027: NOT SHOWN. Crossed off +25.7% on 1,226, left in +20.8% on 1,460 (+4.4% at the same price, give or take 4.8; both years the 'wrong' way). None of the five reasons does worse by itself; GROUND did better (+7.6%, 6.8). So nothing comes off the list for looking out of form, wrong ground, old, fresh or untried at the trip. The 15-call match didn't print the first time (fixed after). The five rules agreed with only 10 of his 15 calls (they left in 4 of the 8 he crossed off), so they are NOT a fair copy of his eye. BUG FIXED 1 Jan 2027: `update.sh` was deleting `lbets.json` and `clouds.json` on every update (rsync --delete), now excluded. Any new file kept beside the database needs adding there. FALLS TEST IS NEXT, use `eyerules.bets` / `lbets.json`.
`rules --nochance` (2 Jan 2027, Harry: 'one rule to just flush out no chancers', 'have to have no excuse though, tracks similar and ground'): two shockers (pulled up, beaten 30+, or last and beaten 5+) in the last three jumps runs, falls skipped, on rule L's night-before bets. How strict the excuse is gets picked on the COUNT alone (100+ a year). Passing = a mark on the list, judged live. Seventh go at crossing horses off the same bets. Uses `lbets.json`, so a couple of minutes. FIRST RUN 08:36: too few (19/37 strict, 69/106 looser), but it couldn't read 1,749 of 3,973 non-finishes: full results are in THREE tables and it looked in two (`races` = last 12 months on, `oldraces` = 2016-23, `careers` = each horse's own record and the only one with 2024-25). Fixed before any result was seen.
`--nochance` RESULT 2 Jan 2027 08:39: NOT SHOWN, no mark. 223 no-chancers (looser excuse used: 102 in 2025, 121 in 2026; strict one only 26/41) +26.3% v SP, 26 won v 23, against +22.8% on the other 2,463: +3.3% at the same price, give or take 9.0, both years the wrong way. It threw out 0 of the 8 Harry crossed off and 1 of the 7 he gave a chance, so it isn't his eye either. To look at only: top weights that aren't no-chancers +16.6% on 245. 302 non-finishes still unreadable (8%). NO MORE CROSSING-OFF RULES on these bets (seven goes). His own live calls are the test of his eye. NEXT SUGGESTED: rule L with the jockey hidden (the test knew who RODE, not who was booked).
`rules --winlearn` (2 Jan 2027, Harry, from a rugby-model video: 'let's go learning from winners'): rule L's bot taught WHO WON (race by race) instead of Betfair SP, same figures, 2016-23, settled on 2024. Against the live model at night-before prices on 2025; 2026 once with BB_FINAL=1 only if 2025 passes all three marks in `bbbot/winlearn.py`. Live model untouched. Both bots know who rode, so the jockey question doesn't favour either. AFTER THIS, still waiting: the jockey hidden, then how far back to look (1, 3, 6 or 10 runs, best picked on 2024, tried on 2025 and 2026).
`--winlearn` RESULT 2 Jan 2027: NOT BETTER, 2026 stays shut. Taught winners +20.3% v SP on 1,396 bets (154 won v 165, ROI +17%) against +26.3% on 1,245 for the live bot (147 v 154, +25%): -5.9 points, give or take 2.6, worse on both halves. Favourites won: SP 30.9%, taught SP 24.7%, taught winners 24.4% (3,013 handicaps). NEITHER knows anything SP doesn't (best mix with SP = none of ours): the edge is being ahead of SP the night before, not being smarter than it. To look at only: both bots agree +30.2% on 886, only the live bot +16.6% on 359, only the winners bot +3.2% on 510. NEXT: run grades (docs/GRADES.md), starting with a count.
`rules --gradecount` (2 Jan 2027): the count before building run grades, no bets: who has no RPR, is our price further out on horses whose last run finished but wasn't rated (the mark for building), how much of a jump in rating a horse keeps by how many runs it's had (2016-23), easy wins.
`--gradecount` RESULT 2 Jan 2027: NO GAP WORTH FILLING. Every run beaten under 30 lengths has an RPR (100%); the missing ~40% are the ones beaten 30+ (1% rated) and the non-finishers. Horses whose last run finished unrated: 20% of the list's runners in 2025, and our price is CLOSER on them than on rated ones at the same SP (-3.5 points, 1.4). So our own run grades are NOT being built. KEEPING A JUMP (2016-23): a run 15lb+ above its usual keeps about 70% next time, 15lb+ below about 64%, and nearly the same whether it has had 1-2 runs or 16+ (68%, 61%). Flattered: only counts if the next run was rated, so not beaten 30+. Easy wins: too few marked. SUGGESTED NEXT: the bot only has single-run ratings (last, best of 3, best of 6), nothing for its usual: add the middle of its last 6 and how far the last run was from it, both v today's mark.
The daily report's 'on track' label (racing place models) now means within 2.5 standard errors; it had been 25%.
QUICKER BUILDS (Harry 30 Dec): `pip install pytest-xdist`, then `python3 -m pytest -q -n auto tests` (5 min, was 10). A new stand-alone `rules --x` needs its own tests only; the full set when anything live or shared changes.
`rules --bybreak` (30 Dec, a look; Harry: 'we don't want to be backing first time outers from a break'): the evening list by days off, flat runs counted. Worth leaving out 60+ days only if clearly worse like with like in BOTH years.
`--bymonth` result: sliding, not dead. Spring 2025 +29.5%, autumn 2025 +18.4%, early 2026 +19.1%, autumn 2026 +13.9% (middle bet +6%). December is the weak month both
years (2025 +12.9%, Christmas week +5.6%; 1-11 Dec 2026 +1.3%); January 2026 bounced to +22.9%. Price history on file ends 11 Dec 2026. Live (26-28 Dec, 44 bets, about level)
is in line with the test's own December. Judge again in January; paper until then.
`--lowclass` PASSED 2025 (Class 4-5 +27.8% v Class 1-3 +11.2%, like with like +17.9% +-6.5%) and its one go at 2026 (+19.5% v +8.0%, +12.6% +-6.2%, both halves). So from
29 Dec the evening message takes GB bets from Class 4-5 only (`classmark.py`, table `ownclass`); Ireland unchanged; every bet still logged and scored, with Class 4-5 /
Class 1-3 / Ireland lines in `ownlive --score --today`. Judge once at 100 GB Class 1-3 bets.
29 Dec 2026, TENNIS ITF (Harry: 'let's test itf'): step one is `tennisitf` (`tennisitf.py`), A LOOK ONLY - ITF results (Sackmann futures + women's qual_itf, 2016 on,
table `tit`, files remembered in `tit_files`) matched to Betfair's `tbf`, counted by grade and year: on Betfair / priced on both players at 2 hours and at the start / busy
(50+ price changes), Challengers as the yardstick. Judges nothing; 2026 gives counts only. Next: Harry picks the grade and the angle, pass bar written down first.
2 Jan 2027, TENNIS, ITF DROPPED (`tennisitf`: almost nothing trades on Betfair). Harry wants CHALLENGER STYLE CLASHES, 2026 locked. `tennisclash` (`tennisclash.py`): a style for every
Challenger player from his last 365 days (five types, table `cstyle`; `--player=NAME` looks one up), then who counters who, v ability (Elo) and v Betfair's price at the start. Map learnt
2016-21, scored on 2022-25, no picking. 2026 is cut off in the query, never read. No bets counted. Next: talk the map through with Harry, then ONE betting rule at the 2-hour price,
2026 opened once (its results stop in June).
`tennisclash` RESULT 2 Jan 2027: NOT SHOWN, both. 58,647 matches with both styles. v ability +0.85 points (give or take 0.90), v Betfair's start price -0.03 (0.90) on 14,289 in 2022-25; about half the
20 match-ups repeated, i.e. luck. To look at only, found AFTER seeing it: quick returners on CLAY beat Betfair's price in both spells (mostly v big servers and all-rounders). Not tested, 2026 not read.
Styles mostly look right (Bublik, Cilic, Rinderknech / Brooksby, Navone, Dzumhur); weak spot is minutes a point as rally length (Gaston comes out as SHORT POINTS).
`tennisclash --dogs` (`tennisdog.py`, 2 Jan 2027, Harry: underdogs whose style counters the favourite, and can we get over/under lines): who counters who from 2016-21 v RATINGS only (1+ point,
100+ matches), then those underdogs at Betfair 2 hours before on 2022-25. 2026 never read. Bar in the file's first lines; strict, so it needs about 2.5 points on each half. Also games played
v the usual (look only) and how many Challenger matches have a traded Betfair games line in what's fetched (Oct 2017 - Aug 2018; more = `bftennisdl --type=COMBINED_TOTAL`, all levels).
`--dogs` RESULT 2 Jan 2027: FAILED. 2,772 countering underdogs +0.4 points (give or take 1.7), profit -2.4%, halves -0.9 / +1.7; every other underdog -0.1, also -2.4%. They don't drag matches out
either (-0.11 games v the usual). 2026 not read. GAMES LINES: of 5,736 Challenger matches on Betfair Oct 2017 - Aug 2018, 3 had a games market and none a price on both sides, so not worth
downloading more for Challengers. Pinnacle totals (OddsPapi) would be 2026 only, the locked year. Style clashes from serve stats: two goes, both nothing.
`tennisop --lines` (2 Jan 2027, Harry: 'I want to test over unders though'): a look only - does OddsPapi's history hold Pinnacle's total games lines for 12 Challenger matches (Jan-Aug 2026), how early,
can it give final scores (our results stop June 2026), and how many Betfair games markets at any level had both sides priced. Prints no price or result. If yes: the lines need their own download
(`tennisopdl` kept only match winner), and since they only exist from Jan 2026 Harry must agree how 2026 is split before any price is read.
`tennisop --lines` RESULT 2 Jan 2027: YES. 10 of 12 Challenger matches have Pinnacle games lines (2 to 7 each), typically first up 16h before; `/scores` answers. Betfair Oct 2017 - Aug 2018, all
levels: 3,300 games markets, 517 priced on both sides at 2 hours, 61 with 20+ trades - no good. So `tennisop --download --lines` (about 16 hours, resumes): EVERY Pinnacle market, pre-match, into
`pxall` in tennisop.sqlite, market names in `mkts` (read which side is over from there). Only counts printed. Judge over/unders on BEATING THE CLOSE (early line v last line), not ROI.
DON'T READ A PRICE in it until Harry has agreed how 2026 is split. The `--dogs` and clash tests were judged on winners/ROI, not on the price shortening; Harry asked, not rerun yet.
DARTS, 2 Jan 2027 (Harry: 'focus on darts while I have the api ... extract every data set possible as cleanly as possible'). `dartsall` (`dartsall.py`). FOUND: the Statorium download kept 7 of the 19 match stats,
never put the DART BY DART data into a table (each visit has `bythrow`: number, treble/double/single, points), skipped women's leagues and seasons with no year in the name, and had NO daily top-up (nothing since
about 14 Dec, so the Worlds were missing). `dartsall --fetch` = raw answers to everything into `st_raw` / `st_match` (resumes; 1 call a second): all seasons and calendars, missing matches, matches changed since
13 Dec (`updates/{unix time}`), players, venues, Order of Merit. `dartsall` = rebuild clean `sd_` tables from the raw, offline, plus a report. Cron 06:40 UTC daily. Old `st_` tables keep the same matches (men's, year
known), so older tests are unchanged. Use `sd_match.stats_ok / legs_ok / darts_ok` and `twin IS NULL`. Key paid by the month from about 14 Dec 2026. API docs: statorium.com/darts-api-documentation.
2 Jan 13:10: `dartsall` died with 'database is locked' after 5 silent minutes. Cause, CONFIRMED from /tmp/dartslive.log: every pass of `dartslive` failed in `_settle` ('type tuple is not supported': the books carry (runner, line) keys too), so NO match-odds paper result was being settled, now fixed; and `dartslive` tripping mid-write and sleeping 120s without letting go (a hole in the code, proved
in a test; now commits after every pass and logs the full error). It runs from 09:30 to 23:00, so after an update it needs restarting by hand to pick up the fix. `dartsall` now says when it's waiting.
`dartsall` FIRST RESULT 2 Jan 13:41 (only what was downloaded in December): 61,130 matches, 2011-12-15 to 2026-12-13. NOT ONE SINGLE DART and only 7 of the 19 stats in any stored record, though the docs show both.
Averages on 42,370, 180s on 14,846, checkout % on 12,036. Every leg, visit by visit: 116 matches in 2024, 603 in 2025, 4,978 in 2026 (57,166 legs, 586,597 visits). 180s from the visits match their stat 100%;
averages only 71%, not looked into. `dartsall --look` asks the live API for a few matches, to see whether the extras exist on this plan (the site says throw by throw is there on request).
`dartsall --look` RESULT 2 Jan 13:44. ALL 19 STATS ARE THERE NOW on matches with legs (they've been added since December and aren't in the updates list), so `--fetch` takes those ~5,700 again once. On matches without legs
(2024 and before) the 12 new ones are all 0 = missing. NO SINGLE DARTS on this plan (0 in every match looked at). Worlds 2027: 124 played, all with legs. Old checkout % can be a COUNT, not a % (Burton v Merkx 4 / 9).
AVERAGES: floor (Players Championships) 3,813 of 3,813 match points over darts; TV events theirs is about 2.2 to 3.3 LOWER, most likely because the winning visit is counted as 3 darts. `sd_match.avg_h/avg_a` is the true one
where every leg is there (`avg_from` = legs / theirs), and the report checks theirs against Mastercaller by year. OLD RESULTS THAT MIX THEIR FLOOR AND TV AVERAGES ARE SUSPECT UNTIL RUN AGAIN: Worlds 'shrinkers'
(dartsworlds), stage v floor form (dartsodd, dartssheet, dartsmine), padded averages (dartspress), dartsleg, and the live stats card.
`dartsmodus` (2 Jan 2027, Harry: 'let's start with modus super series'): a LOOK, no rules. Our Statorium plan has no MODUS and Betfair's files don't name the tournament, so matches are picked out (both players 3+ matches
that day, not in Statorium / a PDC event on Mastercaller). Shows how many, who, which markets, how good the prices are, and whether they're right to the end of 2025. 2026 counted only, kept back. Next: Harry's angle.
`dartsmodus` RESULT 2 Jan 13:55: picked out right (Duff, Thornton, Coulson, West the busiest). 27,436 matches 2020-26, 23,286 to the end of 2025; 15 a day, 6 players, 5 each; the same two never meet twice in a day.
ONLY MATCH ODDS on Betfair (no 180s, handicaps, totals), and THIN: 2 to 5 trades on a player before the off, so the price may not be there to take. To the end of 2025 the last price is right everywhere: 0.97-0.99 in every
band, and 0.98 / 0.99 / 0.98 by first / second-third / later match of the day, so TIREDNESS IS NOT A THING. Short ones at the first price -3.4% (z -4.4). 2026 not opened.
`dartsmodus --model` (`modusform.py`, 2 Jan 2027, Harry: 'a prediction model that doesn't look at prices', 'introduce look back of 5 matches'): who wins a MODUS match from results only. Look backs of 5, 15 and 40
against a long Elo rating and everything together; learnt 2020-23, picked on 2024, tried on 2025, 2026 once with BB_FINAL=1 only if both marks in the module are met. No scores or averages exist for MODUS here.
`dartsmodus --model` RESULT 2 Jan 14:56: NOT GOOD ENOUGH YET, 2026 stays shut. 2025, right about the winner: last 5 57.9%, last 15 60.3%, last 40 60.6%, long rating 62.1%, the lot 62.7%, Betfair's last price 63.3%. Mark 1 met,
mark 2 not: 1,860 bets won 1.01 times the price, z +0.3, ROI +0.4%. SHORT FORM COUNTS FOR NOTHING once the long rating is in (last 5 -0.05, today +0.07, past week +0.01), so THE HOT HAND IS DEAD on MODUS; what counts is long-run
class (+1.15), average elsewhere (+0.36) and the record against him (+0.20). Mixed with the price it helps by 0.0008, next to nothing. Missing: scores and averages. Bigger problem: 2-5 trades before the off on Betfair.
CORRECTION 2 Jan 15:05: the '2 to 5 trades before the off' on MODUS are PRICE CHANGES (`ticks`), not bets. Betfair's free BASIC files only record the last traded price when it changes, once a minute, with no amounts, so
they can't say how much was bet or how fresh the closing price is. Only watching it live (or the paid ADVANCED files) can. Betfair darts prices aren't topped up by any cron: `dartsbfdl --from=YYYY-MM-DD` by hand.
`dartsmodus --now` / `--money` (`dartsmoney.py`, 2 Jan 2027, Harry: 'worth checking Betfair prices? can we do that now?'): how much money is really on darts. --now = live, every match in the next 12 hours, pounds to
back and lay. `dartslive` writes the same down every 2 minutes from 45 minutes before until in play (`dm_money`); --money adds it up by competition. The live catalogue gives a competition name, which should pick MODUS out (not seen yet).
TENNIS, 2 Jan 2027 15:40 (from the darts/racing chat; Harry: 'I want to go for tennis but I need all pinnacle closing lines'): `tennisop --closing` (`tennispin.py`). Every finished 2026 singles match that isn't a Challenger (main
tour, WTA 125, ITF, in that order) into `fxall` / `pxall`, after the Challenger `--download --lines` finishes (same lock, same one call per 5 s), then `pinclose` = first and CLOSING price per match, market and side, Challengers
included. Closing = last price on offer at or before the REAL start. `--closing --count` = counts only, no download. OddsPapi's docs: nothing before January 2026. Only counts printed; 2026 still not to be read until Harry agrees the split.
OLDER PINNACLE TENNIS PRICES, 2 Jan 2027 (Harry: 'I need to go further back then January'). OddsPapi starts Jan 2026. Looked at: minmaxxxer.dev ($149 file, ATP/WTA 2009-Jan 2026 with totals; Challengers by the match on Apify
`sports-odds-lab/tennis-odds-results`, ~$5 per 1,000), Matchstat (2010+, can't tell which price is the closing one), Cito (2021+, $299/mo), Tennis Data API (tennisdatabaseapi.com; games markets from 2009, but PINNACLE NOT NAMED
anywhere in its docs, CSV exports only on Complete $119, and its terms bar bulk downloading to rebuild the database). `deploy/tennisdb_check.py` (`--key` first) asks the last one, on its free key: is Pinnacle there yesterday, and
how many matches have prices by year. Nothing bought, no importer built.
Harry has a 7-day key for Tennis Data API (2 Jan 16:24), so the check also tries one July day in 2010, 2013, 2016, 2019, 2022 and 2025.
Harry's 7-day key was for SportsAPI365 (sportsapi365.com = Matchstat's own shop), NOT Tennis Data API, which refused it (401). It sits in .env as TENNISDB_KEY. Trial: 10,000 calls, 4 a second, card given, turns into $29 a month
on about 9 January unless cancelled. `tennisop --old` (`tennisold.py`, 2 Jan 2027): a look, nothing saved: how many matches since 2010 have Pinnacle's old winner price and over/unders, and whether the last stored price is
the CLOSING one (main tour against `todds`, same within 2% on 70%+ of 30+ matches; Challengers against Betfair in `tbf`, half within 3 points). Their manual says first and last are 'not necessarily' open and close. 2026 counted only.
`tennisop --old` RESULT 2 Jan 17:08 (430 calls). THE LAST STORED PINNACLE PRICE IS THE CLOSING ONE: same within 2% on 84% of 121 main-tour matches (first price 9%, none 10+ points off). Challengers/ITFs: 1.7 points from Betfair typically,
95% within 5 (39 matches). Players are the OTHER WAY ROUND on 52 of 121, so any download must settle which is which (meta.matchKey v queryMatchKey). Pinnacle winner price, share of matches opened: main tour 58% 2010-15, 100% since 2016;
Challenger+ 0% 2010-12, 62% 2013-15, 100% 2016-21, 88% 2022-23, 56% 2024-25; small ITFs patchy. Pinnacle total GAMES: main 53-58% to 2015, 100% 2016-21, 21% 2022-23, 0% since; Challenger+ 21% 2016-18, 54% 2019-21, 0% otherwise.
NOT SETTLED: Pinnacle has an 'Over Under' market on 218 matches but only about 127 have a line of 12-66 games, so about 91 were left out by our own filter. Probably total SETS (2.5), not looked at yet. Small samples (8-36 a cell).
`tennisop --old --itf` (`tennisolddl.py`, 2 Jan 2027; Harry: 'Can we download ITF 2024 - 2026, leaving 2026'): Pinnacle's old ITF prices for 2024-25 from SportsAPI365 into tennisold.sqlite (ol_match, ol_px), shuffled order, resumes.
First checks on 80 main-tour matches whose price is whose (order of players in the key the archive answers with; mark 95%). 7,000 calls a go on the trial; `--calls=190000` if he pays $29 (Pro, 200,000 a month). 2026 is never asked for:
it comes free from OddsPapi (`tennisop --closing`) and is the year kept back. Only counts printed. Rough size from four Wednesdays: 100,000+ flagged ITF matches, of which a third to a half may have Pinnacle.
