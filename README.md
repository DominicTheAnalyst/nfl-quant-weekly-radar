# NFL Weekly Stadium Weather, 3-Book EV & SGP Copula Radar

*Auto-updated via GitHub Actions (`2026-12-10 04:30 UTC`) using open-source `nflverse` data and live keyless NOAA `api.weather.gov` stadium forecasts.*

**Run Both Production NFL Quant & MCP Actors on Apify Store:**
- **Actor #1 (6-Tab Excel & Full-Slate Weather Engine):** [NFL Prop EV, 3-Book Odds & SGP Calculator Excel](https://apify.com/dominic_the_analyst/nfl-odds-prop-sgp-calculator?utm_source=github&utm_medium=weekly_radar&utm_campaign=nfl_quant)
- **Actor #2 (Zero-Key Primetime Props, FTN Usage & MCP API):** [NFL Player Props Hit Rate, FTN Usage & SGP Picks API](https://apify.com/dominic_the_analyst/nfl-player-props-hit-rate-sgp-picks?utm_source=github&utm_medium=weekly_radar&utm_campaign=nfl_quant)

## Live Apify Actor Previews

### Actor #1 — 6-Tab Excel Engine (`Executive_Summary` & `3Book_Validation_Board`)

![Actor #1 Executive Summary and 3-Book Validation Board Preview](assets/actor1_excel_preview.png)

### Actor #2 — Dark-Mode Primetime Bet Card & Same-Book Copula SGP (`NFL_Primetime_Bet_Card.html`)

![Actor #2 Dark-Mode Primetime Bet Card Preview](assets/actor2_bet_card_preview.png)

## Executive Weather & Calibration Briefing

In Giants at Seahawks, 15.0 mph winds at Lumen Field trigger a -0.96 point adjustment on the 40.5-point total. Meanwhile, benign winds yield 0.0 point adjustments for both Bills at Packers (3.0 mph) and Vikings at Patriots (1.0 mph).

## Live NFL Stadium Wind & v2.1 Total Adjustments

Fitted out-of-sample across 1,184 historical `nflverse` games (2021-2025 Weeks 4+): every 1 mph of outdoor wind above `12 mph` compresses scoring by **`-0.32 pts`**, and outdoor games with **`>=15 mph`** kickoff wind hit the **Under at `62.65%` (`52-31`)**.

| Matchup | Venue | NOAA Wind & Temp | v2.1 Total Delta | Quantitative Signal |
| :--- | :--- | :--- | ---: | :--- |
| **NYG @ SEA** | Lumen Field | 15 mph, 55F (Chance Light Rain) | `-0.96 pts` | UNDER LEAN • 62.7% Hist. Under (15+ mph) |
| **BUF @ GB** | Lambeau Field | 3 mph, 34F (Partly Cloudy) | `+0.00 pts` | COLD MYTH TRAP • Calm Wind = 0.0 pt Penalty |
| **MIN @ NE** | Gillette Stadium | 1 mph, 34F (Clear) | `+0.00 pts` | COLD MYTH TRAP • Calm Wind = 0.0 pt Penalty |
| **DEN @ NYJ** | MetLife Stadium | 1 mph, 39F (Partly Cloudy) | `+0.00 pts` | CLEAN AIR • No Weather Penalty (0.0 pt) |
| **KC @ CIN** | Paycor Stadium | 0 mph, 40F (Chance Rain Showers) | `+0.00 pts` | CLEAN AIR • No Weather Penalty (0.0 pt) |
| **ATL @ CLE** | Huntington Bank Field | 5 mph, 41F (Mostly Cloudy) | `+0.00 pts` | CLEAN AIR • No Weather Penalty (0.0 pt) |
| **TB @ BAL** | M&T Bank Stadium | 2 mph, 41F (Cloudy) | `+0.00 pts` | CLEAN AIR • No Weather Penalty (0.0 pt) |
| **IND @ PHI** | Lincoln Financial Field | 0 mph, 41F (Mostly Cloudy) | `+0.00 pts` | CLEAN AIR • No Weather Penalty (0.0 pt) |
| **HOU @ WAS** | Northwest Stadium | 1 mph, 42F (Cloudy) | `+0.00 pts` | CLEAN AIR • No Weather Penalty (0.0 pt) |
| **NO @ CAR** | Bank of America Stadium | 2 mph, 48F (Chance Light Rain) | `+0.00 pts` | CLEAN AIR • No Weather Penalty (0.0 pt) |
| **LA @ SF** | Levi's Stadium | 2 mph, 52F (Clear) | `+0.00 pts` | CLEAN AIR • No Weather Penalty (0.0 pt) |
| **PIT @ JAX** | EverBank Stadium | 7 mph, 62F (Rain Likely) | `+0.00 pts` | CLEAN AIR • No Weather Penalty (0.0 pt) |
| **TEN @ DET** | DET Dome / Controlled Roof | Dome (70F) | `+0.00 pts` | DOME TRACK • Clean Passing Environment |
| **LAC @ LV** | LV Dome / Controlled Roof | Dome (70F) | `+0.00 pts` | INDOOR DOME • Zero Weather Drag (0.0 pt) |
| **SF @ LAC** | LAC Dome / Controlled Roof | Dome (70F) | `+0.00 pts` | INDOOR DOME • Zero Weather Drag (0.0 pt) |
| **CHI @ MIA** | Hard Rock Stadium | 3 mph, 76F (Mostly Clear) | `+0.00 pts` | CLEAN AIR • No Weather Penalty (0.0 pt) |

## Direct Use-Case Presets (16 Live Apify & MCP Tasks)

### Actor #1: Full-Slate Weather, 3-Book EV & 6-Tab Excel (8 Tasks)

- [NFL Stadium Weather & Wind Totals Excel Model](https://apify.com/dominic_the_analyst/nfl-odds-prop-sgp-calculator/examples/nfl-stadium-weather-wind-totals-excel)
- [Compare FanDuel & DraftKings NFL Odds vs Sharp Pinnacle](https://apify.com/dominic_the_analyst/nfl-odds-prop-sgp-calculator/examples/compare-fanduel-draftkings-pinnacle-nfl-odds)
- [NFL Same Game Parlay (SGP) Student-t Copula Auditor](https://apify.com/dominic_the_analyst/nfl-odds-prop-sgp-calculator/examples/nfl-same-game-parlay-sgp-correlation-auditor)
- [Illinois $0.50 Sportsbook Wager Fee Bet-Sizing Calculator](https://apify.com/dominic_the_analyst/nfl-odds-prop-sgp-calculator/examples/illinois-nfl-50-cent-wager-fee-stake-optimizer)
- [Automated Discord NFL +EV Props & Excel Alert Bot](https://apify.com/dominic_the_analyst/nfl-odds-prop-sgp-calculator/examples/automated-discord-nfl-ev-props-alert-bot)
- [NFL Player Prop Target-Share & Bayesian Shrinkage Sheet](https://apify.com/dominic_the_analyst/nfl-odds-prop-sgp-calculator/examples/nfl-injury-target-share-prop-calculator)
- [NFL Kelly Criterion & Mean-CVaR Bankroll Excel Sheet](https://apify.com/dominic_the_analyst/nfl-odds-prop-sgp-calculator/examples/nfl-kelly-cvar-bankroll-bet-sizing-sheet)
- [MCP AI Agent NFL Odds, Weather & Prop EV Tool](https://apify.com/dominic_the_analyst/nfl-odds-prop-sgp-calculator/examples/mcp-ai-agent-nfl-betting-odds-tool)

### Actor #2: Zero-Key Primetime Props, FTN Usage & Same-Book SGP (8 Tasks)

- [Thursday Night Football (TNF) Top 5 Props & SGP](https://apify.com/dominic_the_analyst/nfl-player-props-hit-rate-sgp-picks/examples/thursday-night-football-tnf-player-props-sgp)
- [Sunday Night Football (SNF) Hit Rate Props & SGP](https://apify.com/dominic_the_analyst/nfl-player-props-hit-rate-sgp-picks/examples/sunday-night-football-snf-player-props-picks)
- [Monday Night Football (MNF) Top 5 Props & Bet Card](https://apify.com/dominic_the_analyst/nfl-player-props-hit-rate-sgp-picks/examples/monday-night-football-mnf-props-bet-card)
- [NFL WR/TE Receiving Props & FTN 1st-Read Usage API](https://apify.com/dominic_the_analyst/nfl-player-props-hit-rate-sgp-picks/examples/nfl-wr-te-receiving-yards-ftn-first-read-props)
- [NFL RB Rushing Yards & Stacked Box Hit-Rate Finder](https://apify.com/dominic_the_analyst/nfl-player-props-hit-rate-sgp-picks/examples/nfl-rb-rushing-yards-stacked-box-props-finder)
- [FanDuel & DraftKings Same-Book Copula SGP Builder](https://apify.com/dominic_the_analyst/nfl-player-props-hit-rate-sgp-picks/examples/fanduel-draftkings-same-book-copula-sgp-builder)
- [NFL Verified Season Unit Track Record & Brier Audit](https://apify.com/dominic_the_analyst/nfl-player-props-hit-rate-sgp-picks/examples/nfl-verified-season-unit-ledger-brier-audit)
- [Query NFL Player Props & FTN Usage via MCP Agent](https://apify.com/dominic_the_analyst/nfl-player-props-hit-rate-sgp-picks/examples/mcp-ai-agent-nfl-player-props-hit-rate-api)

<!-- SEASON_LEDGER_START -->
## Season Paper-Tracked Unit Ledger (Live Tuesday Audit)

*Paper-tracked model units for educational analytics — graded at official multi-book `Avg Odds`.*

| Graded Games | Singles Record | Singles Units | Copula SGP | Total Net Units | ROI | Brier |
| ---: | :--- | ---: | ---: | ---: | ---: | ---: |
| 0 | 0-0-0 | `+0.00u` | `+0.00u` | **`+0.00u`** | `+0.0%` | `0.0000` |

Full weekly breakdown & calibration weights: [reports/season_unit_ledger.md](reports/season_unit_ledger.md)
<!-- SEASON_LEDGER_END -->
