# NFL Weekly Stadium Weather, 3-Book EV & SGP Copula Radar

*Auto-updated via GitHub Actions (`2026-12-24 00:07 UTC`) using open-source `nflverse` data and live keyless NOAA `api.weather.gov` stadium forecasts.*

**Run Both Production NFL Quant & MCP Actors on Apify Store:**
- **Actor #1 (6-Tab Excel & Full-Slate Weather Engine):** [NFL Prop EV, 3-Book Odds & SGP Calculator Excel](https://apify.com/dominic_the_analyst/nfl-odds-prop-sgp-calculator?utm_source=github&utm_medium=weekly_radar&utm_campaign=nfl_quant)
- **Actor #2 (Zero-Key Primetime Props, FTN Usage & MCP API):** [NFL Player Props Hit Rate, FTN Usage & SGP Picks API](https://apify.com/dominic_the_analyst/nfl-player-props-hit-rate-sgp-picks?utm_source=github&utm_medium=weekly_radar&utm_campaign=nfl_quant)

## Live Apify Actor Previews

### Actor #1 — 6-Tab Excel Engine (`Executive_Summary` & `3Book_Validation_Board`)

![Actor #1 Executive Summary and 3-Book Validation Board Preview](assets/actor1_excel_preview.png)

### Actor #2 — Dark-Mode Primetime Bet Card & Same-Book Copula SGP (`NFL_Primetime_Bet_Card.html`)

![Actor #2 Dark-Mode Primetime Bet Card Preview](assets/actor2_bet_card_preview.png)

## Executive Weather & Calibration Briefing

Top outdoor weather signal: **BUF @ DEN** at Empower Field at Mile High (15 mph wind, 26F, -0.96 pt calibrated v2.1 total adjustment). Run the full 6-tab Excel SGP & 3-book line shopper on Apify Store.

## Live NFL Stadium Wind & v2.1 Total Adjustments

Fitted out-of-sample across 1,184 historical `nflverse` games (2021-2025 Weeks 4+): every 1 mph of outdoor wind above `12 mph` compresses scoring by **`-0.32 pts`**, and outdoor games with **`>=15 mph`** kickoff wind hit the **Under at `62.65%` (`52-31`)**.

| Matchup | Venue | NOAA Wind & Temp | v2.1 Total Delta | Quantitative Signal |
| :--- | :--- | :--- | ---: | :--- |
| **BUF @ DEN** | Empower Field at Mile High | 15 mph, 26F (Partly Sunny) | `-0.96 pts` | UNDER LEAN • 62.7% Hist. Under (15+ mph) |
| **GB @ CHI** | Soldier Field | 15 mph, 55F (Rain Showers) | `-0.96 pts` | UNDER LEAN • 62.7% Hist. Under (15+ mph) |
| **CAR @ PIT** | Acrisure Stadium | 15 mph, 58F (Chance Light Rain) | `-0.96 pts` | UNDER LEAN • 62.7% Hist. Under (15+ mph) |
| **HOU @ PHI** | Lincoln Financial Field | 15 mph, 61F (Cloudy) | `-0.96 pts` | UNDER LEAN • 62.7% Hist. Under (15+ mph) |
| **CLE @ BAL** | M&T Bank Stadium | 14 mph, 58F (Light Rain Likely) | `-0.64 pts` | SLIGHT UNDER DRAG • -0.32 pts/mph > 12 |
| **NE @ NYJ** | MetLife Stadium | 13 mph, 61F (Cloudy) | `-0.32 pts` | SLIGHT UNDER DRAG • -0.32 pts/mph > 12 |
| **SF @ KC** | GEHA Field at Arrowhead | 10 mph, 25F (Mostly Cloudy) | `+0.00 pts` | COLD MYTH TRAP • Calm Wind = 0.0 pt Penalty |
| **LA @ SEA** | Lumen Field | 8 mph, 43F (Light Rain) | `+0.00 pts` | CLEAN AIR • No Weather Penalty (0.0 pt) |
| **CIN @ IND** | IND Dome / Controlled Roof | Dome (70F) | `+0.00 pts` | DOME TRACK • Clean Passing Environment |
| **WAS @ MIN** | MIN Dome / Controlled Roof | Dome (70F) | `+0.00 pts` | INDOOR DOME • Zero Weather Drag (0.0 pt) |
| **TB @ ATL** | ATL Dome / Controlled Roof | Dome (70F) | `+0.00 pts` | INDOOR DOME • Zero Weather Drag (0.0 pt) |
| **ARI @ NO** | NO Dome / Controlled Roof | Dome (70F) | `+0.00 pts` | INDOOR DOME • Zero Weather Drag (0.0 pt) |
| **TEN @ LV** | LV Dome / Controlled Roof | Dome (70F) | `+0.00 pts` | DOME TRACK • Clean Passing Environment |
| **JAX @ DAL** | DAL Dome / Controlled Roof | Dome (70F) | `+0.00 pts` | DOME TRACK • Clean Passing Environment |
| **NYG @ DET** | DET Dome / Controlled Roof | Dome (70F) | `+0.00 pts` | DOME TRACK • Clean Passing Environment |
| **LAC @ MIA** | Hard Rock Stadium | 8 mph, 80F (Mostly Clear) | `+0.00 pts` | CLEAN AIR • No Weather Penalty (0.0 pt) |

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
| 6 | 17-13-0 | `+1.06u` | `-0.60u` | **`+0.46u`** | `+2.8%` | `0.2435` |

Full weekly breakdown & calibration weights: [reports/season_unit_ledger.md](reports/season_unit_ledger.md)
<!-- SEASON_LEDGER_END -->
