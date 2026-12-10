# NFL Weekly Stadium Weather, 3-Book EV & SGP Copula Radar

*Auto-updated via GitHub Actions (`2026-12-10 01:07 UTC`) using open-source `nflverse` data and live keyless NOAA `api.weather.gov` stadium forecasts.*

**Run the Full 6-Tab Excel (`.xlsx`) Engine & Multi-Book Line Shopper on Apify Store:**
[NFL Prop EV, 3-Book Odds & SGP Calculator Excel](https://apify.com/dominic_the_analyst/nfl-odds-prop-sgp-calculator?utm_source=github&utm_medium=weekly_radar&utm_campaign=nfl_quant)

## Executive Weather & Calibration Briefing

At Lumen Field for NYG @ SEA, 15.0 mph winds warrant the slate's sole notable downgrade with a -0.96 point adjustment. Conditions remain neutral across the other venues, with PIT @ JAX at 7.0 mph and ATL @ CLE at 6.0 mph both reflecting a -0.0 point delta.

## Live NFL Stadium Wind & v2.1 Total Adjustments

Fitted out-of-sample across 1,184 historical `nflverse` games (2021-2025 Weeks 4+): every 1 mph of outdoor wind above `12 mph` compresses scoring by **`-0.32 pts`**, and outdoor games with **`>=15 mph`** kickoff wind hit the **Under at `62.65%` (`52-31`)**.

| Matchup | Venue | NOAA Wind & Temp | v2.1 Total Delta | Quantitative Signal |
| :--- | :--- | :--- | ---: | :--- |
| **NYG @ SEA** | Lumen Field | 15 mph, 55F (Chance Light Rain) | `-0.96 pts` | HIGH-WIND UNDER WATCH (62.65% Hist.) |
| **PIT @ JAX** | EverBank Stadium | 7 mph, 63F (Rain Likely) | `-0.00 pts` | NEUTRAL OUTDOOR |
| **ATL @ CLE** | Huntington Bank Field | 6 mph, 42F (Mostly Cloudy) | `-0.00 pts` | NEUTRAL OUTDOOR |
| **CHI @ MIA** | Hard Rock Stadium | 5 mph, 80F (Clear) | `-0.00 pts` | NEUTRAL OUTDOOR |
| **BUF @ GB** | Lambeau Field | 5 mph, 38F (Mostly Clear) | `-0.00 pts` | NEUTRAL OUTDOOR |
| **LA @ SF** | Levi's Stadium | 3 mph, 63F (Sunny) | `-0.00 pts` | NEUTRAL OUTDOOR |
| **MIN @ NE** | Gillette Stadium | 2 mph, 38F (Clear) | `-0.00 pts` | NEUTRAL OUTDOOR |
| **TB @ BAL** | M&T Bank Stadium | 2 mph, 44F (Mostly Cloudy) | `-0.00 pts` | NEUTRAL OUTDOOR |
| **NO @ CAR** | Bank of America Stadium | 2 mph, 50F (Chance Light Rain) | `-0.00 pts` | NEUTRAL OUTDOOR |
| **HOU @ WAS** | Northwest Stadium | 2 mph, 45F (Cloudy) | `-0.00 pts` | NEUTRAL OUTDOOR |
| **DEN @ NYJ** | MetLife Stadium | 1 mph, 42F (Clear) | `-0.00 pts` | NEUTRAL OUTDOOR |
| **KC @ CIN** | Paycor Stadium | Dome (70F) | `-0.00 pts` | NEUTRAL OUTDOOR |
| **TEN @ DET** | DET Dome / Controlled Roof | Dome (70F) | `+0.00 pts` | INDOOR / PASS-FRIENDLY |
| **IND @ PHI** | Lincoln Financial Field | Dome (70F) | `-0.00 pts` | NEUTRAL OUTDOOR |
| **LAC @ LV** | LV Dome / Controlled Roof | Dome (70F) | `+0.00 pts` | INDOOR / PASS-FRIENDLY |
| **SF @ LAC** | LAC Dome / Controlled Roof | Dome (70F) | `+0.00 pts` | INDOOR / PASS-FRIENDLY |

## Direct Use-Case Presets (Google & MCP Ready)

- [NFL Stadium Weather & Wind Totals Excel Model](https://apify.com/dominic_the_analyst/nfl-odds-prop-sgp-calculator/examples/nfl-stadium-weather-wind-totals-excel)
- [Compare FanDuel & DraftKings NFL Odds vs Sharp Pinnacle](https://apify.com/dominic_the_analyst/nfl-odds-prop-sgp-calculator/examples/compare-fanduel-draftkings-pinnacle-nfl-odds)
- [NFL Same Game Parlay (SGP) Student-t Copula Auditor](https://apify.com/dominic_the_analyst/nfl-odds-prop-sgp-calculator/examples/nfl-same-game-parlay-sgp-correlation-auditor)
- [Illinois $0.50 Sportsbook Wager Fee Bet-Sizing Calculator](https://apify.com/dominic_the_analyst/nfl-odds-prop-sgp-calculator/examples/illinois-nfl-50-cent-wager-fee-stake-optimizer)
- [Automated Discord NFL +EV Props & Excel Alert Bot](https://apify.com/dominic_the_analyst/nfl-odds-prop-sgp-calculator/examples/automated-discord-nfl-ev-props-alert-bot)
- [NFL Player Prop Target-Share & Bayesian Shrinkage Sheet](https://apify.com/dominic_the_analyst/nfl-odds-prop-sgp-calculator/examples/nfl-injury-target-share-prop-calculator)
- [NFL Kelly Criterion & Mean-CVaR Bankroll Excel Sheet](https://apify.com/dominic_the_analyst/nfl-odds-prop-sgp-calculator/examples/nfl-kelly-cvar-bankroll-bet-sizing-sheet)
- [MCP AI Agent NFL Odds, Weather & Prop EV Tool](https://apify.com/dominic_the_analyst/nfl-odds-prop-sgp-calculator/examples/mcp-ai-agent-nfl-betting-odds-tool)
