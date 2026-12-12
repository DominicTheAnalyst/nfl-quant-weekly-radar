from array import array
from datetime import datetime, timezone
import json
import math
import sys
import tempfile
import unittest
import wave
from pathlib import Path

from PIL import Image
import numpy as np

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = REPO_ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import primetime_picks_engine as ppe
import render_primetime_short as rps
import tuesday_audit_and_calibrate as tac


class TestSpotlightAndThrottling(unittest.TestCase):
    def test_spotlight_detection_covers_all_special_slates_and_gotw(self):
        games = [
            # Completed Week 13 to seed win pcts
            {"game_id": "2026_13_BUF_MIA", "season": "2026", "game_type": "REG", "week": "13", "gameday": "2026-12-06", "weekday": "Sunday", "gametime": "13:00", "away_team": "BUF", "away_score": "28", "home_team": "MIA", "home_score": "14", "location": "Home", "spread_line": "-3.0"},
            {"game_id": "2026_13_GB_CHI", "season": "2026", "game_type": "REG", "week": "13", "gameday": "2026-12-06", "weekday": "Sunday", "gametime": "13:00", "away_team": "GB", "away_score": "24", "home_team": "CHI", "home_score": "10", "location": "Home", "spread_line": "-2.5"},
            # Week 14: TNF, Sunday International, 2 late-window GOTW candidates, SNF, MNF, Sat, Christmas, Postseason
            {"game_id": "2026_14_MIN_NE", "season": "2026", "game_type": "REG", "week": "14", "gameday": "2026-12-10", "weekday": "Thursday", "gametime": "20:15", "away_team": "MIN", "home_team": "NE", "location": "Home", "spread_line": "-4.5"},
            {"game_id": "2026_14_JAX_TEN", "season": "2026", "game_type": "REG", "week": "14", "gameday": "2026-12-13", "weekday": "Sunday", "gametime": "09:30", "away_team": "JAX", "home_team": "TEN", "location": "Neutral", "spread_line": "1.5"},
            {"game_id": "2026_14_BUF_GB", "season": "2026", "game_type": "REG", "week": "14", "gameday": "2026-12-13", "weekday": "Sunday", "gametime": "16:25", "away_team": "BUF", "home_team": "GB", "location": "Home", "spread_line": "-1.5"},
            {"game_id": "2026_14_NYG_SEA", "season": "2026", "game_type": "REG", "week": "14", "gameday": "2026-12-13", "weekday": "Sunday", "gametime": "16:25", "away_team": "NYG", "home_team": "SEA", "location": "Home", "spread_line": "7.5"},
            {"game_id": "2026_14_KC_CIN", "season": "2026", "game_type": "REG", "week": "14", "gameday": "2026-12-13", "weekday": "Sunday", "gametime": "20:20", "away_team": "KC", "home_team": "CIN", "location": "Home", "spread_line": "-2.5"},
            {"game_id": "2026_14_PIT_JAX", "season": "2026", "game_type": "REG", "week": "14", "gameday": "2026-12-14", "weekday": "Monday", "gametime": "20:15", "away_team": "PIT", "home_team": "JAX", "location": "Home", "spread_line": "3.0"},
            {"game_id": "2026_16_DAL_PHI", "season": "2026", "game_type": "REG", "week": "16", "gameday": "2026-12-25", "weekday": "Friday", "gametime": "16:30", "away_team": "DAL", "home_team": "PHI", "location": "Home", "spread_line": "2.5"},
            {"game_id": "2026_19_BUF_KC", "season": "2026", "game_type": "DIV", "week": "19", "gameday": "2027-01-16", "weekday": "Saturday", "gametime": "16:30", "away_team": "BUF", "home_team": "KC", "location": "Home", "spread_line": "1.5"},
        ]
        spotlights = {g["game_id"]: g for g in ppe.detect_spotlight_games(games)}
        self.assertIn("2026_14_MIN_NE", spotlights)
        self.assertIn("2026_14_JAX_TEN", spotlights)
        self.assertIn("2026_14_BUF_GB", spotlights)
        self.assertNotIn("2026_14_NYG_SEA", spotlights)  # Lost GOTW to BUF @ GB
        self.assertIn("2026_14_KC_CIN", spotlights)
        self.assertIn("2026_14_PIT_JAX", spotlights)
        self.assertIn("2026_16_DAL_PHI", spotlights)
        self.assertIn("2026_19_BUF_KC", spotlights)

    def test_odds_credit_throttling(self):
        self.assertEqual(len(ppe.select_markets_for_checkpoint("open", 300)), 9)
        self.assertEqual(ppe.select_markets_for_checkpoint("open", 120), ["spreads", "totals"])
        self.assertEqual(ppe.select_markets_for_checkpoint("mid", 120), ppe.CORE_MARKETS)
        self.assertEqual(ppe.select_markets_for_checkpoint("open", 50), [])
        self.assertEqual(ppe.select_markets_for_checkpoint("mid", 50), [])
        self.assertEqual(ppe.select_markets_for_checkpoint("lock", 50), ppe.CORE_MARKETS)

    def test_snf_utc_midnight_rollover_and_runner_delay_lock(self):
        # 2026-12-13 20:20 ET (Bills @ Packers SNF) = 2026-12-14 01:20 UTC
        kickoff_utc = ppe.eastern_to_utc("2026-12-13", "20:20")
        self.assertEqual(kickoff_utc, datetime(2026, 12, 14, 1, 20, 0, tzinfo=timezone.utc))

        # Simulate 6:48 PM CT Sunday night (2026-12-14T00:48:00Z): past UTC midnight & 48m runner delay
        now_utc = datetime(2026, 12, 14, 0, 48, 0, tzinfo=timezone.utc)
        self.assertEqual(ppe.determine_checkpoint(kickoff_utc, now_utc), "lock")
        # Also verify T-5m boundary still triggers lock and T-4m does not
        self.assertEqual(ppe.determine_checkpoint(kickoff_utc, datetime(2026, 12, 14, 1, 15, 0, tzinfo=timezone.utc)), "lock")
        self.assertIsNone(ppe.determine_checkpoint(kickoff_utc, datetime(2026, 12, 14, 1, 16, 0, tzinfo=timezone.utc)))

        games = [
            {
                "game_id": "2026_14_BUF_GB", "season": "2026", "game_type": "REG", "week": "14",
                "gameday": "2026-12-13", "weekday": "Sunday", "gametime": "20:20",
                "away_team": "BUF", "home_team": "GB", "location": "Home", "spread_line": "-2.5",
                "away_score": "", "home_score": "",
            },
            *[
                {
                    "game_id": f"2026_{w}_BUF_MIA", "season": "2026", "game_type": "REG", "week": str(w),
                    "gameday": "2026-11-01", "weekday": "Sunday", "gametime": "13:00",
                    "away_team": "BUF", "home_team": "GB", "location": "Home", "spread_line": "-2.5",
                    "away_score": "27", "home_score": "20",
                }
                for w in range(4, 14)
            ],
        ]
        quotes = [
            {
                "market": "player_pass_yds", "entity": "Josh Allen", "side": "Over", "line": 245.5,
                "books": {"FanDuel": -110, "DraftKings": -108}, "book_count": 2,
                "avg_implied_prob": ppe.american_to_implied(-109), "avg_american_odds": -109,
                "best_book": "DraftKings", "best_american_odds": -108,
            },
            {
                "market": "player_reception_yds", "entity": "Khalil Shakir", "side": "Over", "line": 54.5,
                "books": {"FanDuel": -105, "DraftKings": -110}, "book_count": 2,
                "avg_implied_prob": ppe.american_to_implied(-107), "avg_american_odds": -107,
                "best_book": "FanDuel", "best_american_odds": -105,
            },
            {
                "market": "player_receptions", "entity": "Dalton Kincaid", "side": "Over", "line": 4.5,
                "books": {"FanDuel": 105, "DraftKings": 100}, "book_count": 2,
                "avg_implied_prob": ppe.american_to_implied(102), "avg_american_odds": 102,
                "best_book": "FanDuel", "best_american_odds": 105,
            },
            {
                "market": "player_rush_yds", "entity": "Josh Jacobs", "side": "Over", "line": 74.5,
                "books": {"FanDuel": -110, "DraftKings": -105}, "book_count": 2,
                "avg_implied_prob": ppe.american_to_implied(-107), "avg_american_odds": -107,
                "best_book": "DraftKings", "best_american_odds": -105,
            },
            {
                "market": "totals", "entity": "BUF@GB", "side": "Over", "line": 46.5,
                "books": {"FanDuel": -110, "DraftKings": -110}, "book_count": 2,
                "avg_implied_prob": ppe.american_to_implied(-110), "avg_american_odds": -110,
                "best_book": "FanDuel", "best_american_odds": -110,
            },
        ]
        history = {
            "player_games": {
                "josh allen": [{"season": 2026, "week": w, "team": "BUF", "opponent": "GB", "position": "QB", "passing_yards": 275.0, "rushing_yards": 25.0, "receiving_yards": 0.0, "receptions": 0.0, "target_share": 0.0, "carries": 5.0} for w in range(4, 14)],
                "khalil shakir": [{"season": 2026, "week": w, "team": "BUF", "opponent": "GB", "position": "WR", "passing_yards": 0.0, "rushing_yards": 0.0, "receiving_yards": 72.0, "receptions": 6.0, "target_share": 0.25, "carries": 0.0} for w in range(4, 14)],
                "dalton kincaid": [{"season": 2026, "week": w, "team": "BUF", "opponent": "GB", "position": "TE", "passing_yards": 0.0, "rushing_yards": 0.0, "receiving_yards": 55.0, "receptions": 6.0, "target_share": 0.22, "carries": 0.0} for w in range(4, 14)],
                "josh jacobs": [{"season": 2026, "week": w, "team": "GB", "opponent": "BUF", "position": "RB", "passing_yards": 0.0, "rushing_yards": 92.0, "receiving_yards": 15.0, "receptions": 2.0, "target_share": 0.08, "carries": 19.0} for w in range(4, 14)],
            },
            "player_snaps": {"josh allen": [1.0] * 5, "khalil shakir": [0.85] * 5, "dalton kincaid": [0.78] * 5, "josh jacobs": [0.74] * 5},
            "ftn_usage": {"player_first2_read_rate": {"khalil shakir": 0.65, "dalton kincaid": 0.62}, "team_oop_rate": {"BUF": 0.18}, "team_stacked_box_rate": {"BUF": 0.18, "GB": 0.20}},
            "def_tiers": {"pass": {"BUF": "Mid-12", "GB": "Mid-12"}, "rush": {"BUF": "Bottom-10", "GB": "Mid-12"}, "pass_epa_mean": {"BUF": 0.05, "GB": 0.04}, "rush_epa_mean": {"BUF": 0.06, "GB": 0.02}},
            "pfr_def": {"BUF": {"cmp_pct_allowed": 66.0, "yds_per_tgt": 7.5, "passer_rating_allowed": 93.0, "missed_tackle_pct": 11.0}, "GB": {"cmp_pct_allowed": 65.0, "yds_per_tgt": 7.4, "passer_rating_allowed": 92.0, "missed_tackle_pct": 10.0}},
        }
        weather = {"venue": "Lambeau Field", "is_indoor": False, "wind_mph": 4.0, "temp_f": 28, "forecast": "Clear", "wind_adj_pts": 0.0}
        injuries = {"out_players": {}, "questionable_players": {}, "news_headlines": []}

        with tempfile.TemporaryDirectory() as tmp:
            tmp_root = Path(tmp)
            data_dir = tmp_root / "data"
            data_dir.mkdir(parents=True, exist_ok=True)
            (data_dir / "live_calibration.json").write_text(
                (REPO_ROOT / "data" / "live_calibration.json").read_text(encoding="utf-8"), encoding="utf-8"
            )
            (data_dir / "picks_ledger.json").write_text('{"schema_version": "1.0", "entries": []}\n', encoding="utf-8")
            (data_dir / "odds_budget_state.json").write_text('{"requests_remaining": 491, "requests_used": 9}\n', encoding="utf-8")

            # Self-healing lock with zero prior open/mid snapshots
            rc = ppe.run_engine(
                mode="auto",
                now_utc=now_utc,
                base_dir=tmp_root,
                custom_games=games,
                custom_quotes_by_game={"2026_14_BUF_GB": quotes},
                custom_history=history,
                custom_weather=weather,
                custom_injuries=injuries,
            )
            self.assertEqual(rc, 0)
            ledger = json.loads((data_dir / "picks_ledger.json").read_text(encoding="utf-8"))
            self.assertEqual(len(ledger["entries"]), 1)
            self.assertEqual(ledger["entries"][0]["game_id"], "2026_14_BUF_GB")
            self.assertEqual(len(ledger["entries"][0]["singles"]), 5)

            # Verify run_engine automatically wrote data/line_snapshots/index.json
            idx_path = data_dir / "line_snapshots" / "index.json"
            self.assertTrue(idx_path.exists())
            idx_doc = json.loads(idx_path.read_text(encoding="utf-8"))
            self.assertEqual(idx_doc["snapshot_count"], 1)
            self.assertEqual(idx_doc["games"][0]["game_id"], "2026_14_BUF_GB")
            self.assertEqual(idx_doc["games"][0]["slot_label"], "SNF")
            self.assertEqual(idx_doc["games"][0]["latest_checkpoint"], "lock")
            self.assertEqual(idx_doc["games"][0]["quote_count"], len(quotes))

            short_payload = json.loads((tmp_root / "reports" / "primetime_short_payload.json").read_text(encoding="utf-8"))
            self.assertFalse(short_payload["skip_short_upload"])
            self.assertEqual(short_payload["game_id"], "2026_14_BUF_GB")
            ok, reason = ppe.verify_primetime_narration_segments(short_payload["narration_segments"], short_payload)
            self.assertTrue(ok, msg=reason)

            # Subsequent cron tick inside lock window skips already-locked game
            rc2 = ppe.run_engine(
                mode="auto",
                now_utc=datetime(2026, 12, 14, 1, 5, 0, tzinfo=timezone.utc),
                base_dir=tmp_root,
                custom_games=games,
                custom_quotes_by_game={"2026_14_BUF_GB": quotes},
                custom_history=history,
                custom_weather=weather,
                custom_injuries=injuries,
            )
            self.assertEqual(rc2, 0)
            short_payload2 = json.loads((tmp_root / "reports" / "primetime_short_payload.json").read_text(encoding="utf-8"))
            self.assertTrue(short_payload2["skip_short_upload"])


class TestMultiSnapshotAndCopula(unittest.TestCase):
    def test_line_movement_drops_steamed_negative_ev_leg(self):
        cal = json.loads((REPO_ROOT / "data" / "live_calibration.json").read_text(encoding="utf-8"))
        weights = cal["weights"]
        game = {"game_id": "2026_14_MIN_NE", "season": "2026", "week": "14", "away_team": "MIN", "home_team": "NE"}
        all_games = [
            {"season": "2026", "week": str(w), "away_team": "MIN", "home_team": "CHI", "away_score": "17", "home_score": "14"}
            for w in range(4, 14)
        ]
        history = {
            "player_games": {
                "justin jefferson": [
                    {"season": 2026, "week": w, "team": "MIN", "opponent": "NE", "position": "WR", "receiving_yards": (88.0 if w % 3 != 0 else 58.0), "receptions": 7.0, "target_share": 0.28, "carries": 0.0, "rushing_yards": 0.0, "passing_yards": 0.0}
                    for w in range(4, 14)
                ]
            },
            "player_snaps": {"justin jefferson": [0.92] * 5},
            "ftn_usage": {"player_first2_read_rate": {"justin jefferson": 0.65}, "team_oop_rate": {"MIN": 0.16}, "team_stacked_box_rate": {"NE": 0.20}},
            "def_tiers": {"pass": {"NE": "Mid-12"}, "rush": {"NE": "Mid-12"}, "pass_epa_mean": {"NE": 0.04}, "rush_epa_mean": {"NE": 0.0}},
            "pfr_def": {"NE": {"cmp_pct_allowed": 66.0, "yds_per_tgt": 7.6, "passer_rating_allowed": 94.0, "missed_tackle_pct": 10.0}},
        }
        wx = {"venue": "Gillette Stadium", "is_indoor": False, "wind_mph": 3.0, "temp_f": 35, "wind_adj_pts": 0.0}
        inj = {"out_players": {}, "questionable_players": {}, "news_headlines": []}

        # Quote A steamed heavily to -260 (negative EV), Quote B remains +105 (positive EV)
        q_steamed = {
            "market": "player_reception_yds", "entity": "Justin Jefferson", "side": "Over", "line": 74.5,
            "books": {"FanDuel": -260, "DraftKings": -250}, "book_count": 2,
            "avg_implied_prob": ppe.american_to_implied(-255), "avg_american_odds": -255,
            "best_book": "DraftKings", "best_american_odds": -250,
        }
        q_fresh = {
            "market": "player_receptions", "entity": "Justin Jefferson", "side": "Over", "line": 6.5,
            "books": {"FanDuel": 105, "DraftKings": 105}, "book_count": 2,
            "avg_implied_prob": ppe.american_to_implied(105), "avg_american_odds": 105,
            "best_book": "FanDuel", "best_american_odds": 105,
        }
        prior = [{"checkpoint": "open", "quotes": [{"market": "player_reception_yds", "entity": "Justin Jefferson", "side": "Over", "line": 74.5, "avg_american_odds": -115, "avg_implied_prob": 0.535}]}]

        c_steamed = ppe.score_quote_candidate(q_steamed, game, all_games, history, wx, inj, prior, weights)
        c_fresh = ppe.score_quote_candidate(q_fresh, game, all_games, history, wx, inj, prior, weights)
        self.assertLess(c_steamed["ev_pct"], 0.0)
        self.assertGreater(c_fresh["ev_pct"], 0.0)
        top = ppe.select_top_singles([c_steamed, c_fresh], top_n=2)
        self.assertEqual(top[0]["pick_id"], c_fresh["pick_id"])

    def test_student_t_copula_antithetic_and_haircut_bounds(self):
        # Marginal check for 1D and correlated 2D
        p1, p2 = 0.58, 0.56
        corr_pos = np.array([[1.0, 0.55], [0.55, 1.0]])
        corr_ind = np.eye(2)
        jp_pos = ppe.student_t_copula_joint_prob([p1, p2], corr_pos, df=5, n_draws=40000, seed=7)
        jp_ind = ppe.student_t_copula_joint_prob([p1, p2], corr_ind, df=5, n_draws=40000, seed=7)
        self.assertGreater(jp_pos, jp_ind)
        self.assertAlmostEqual(jp_ind, p1 * p2, delta=0.025)

        singles = [
            {
                "pick_id": f"p{i}", "pick_label": f"Leg {i}", "market": m, "entity": e,
                "team": "MIN", "side": "Over", "line": 10.5, "avg_american_odds": -105,
                "books": {"FanDuel": -102, "DraftKings": -108},
                "implied_prob": 0.512, "model_prob": 0.59,
            }
            for i, (m, e) in enumerate([
                ("player_pass_yds", "QB A"),
                ("player_reception_yds", "WR A"),
                ("player_receptions", "TE A"),
                ("totals", "MIN@NE"),
                ("player_rush_yds", "RB A"),
            ])
        ]
        parlay = ppe.build_optimal_sgp_parlay(singles, stake_units=0.25)
        self.assertIsNotNone(parlay)
        self.assertGreaterEqual(parlay["leg_count"], 2)
        self.assertLessEqual(parlay["leg_count"], 3)
        self.assertGreaterEqual(parlay["haircut_pct"], 2.0)
        self.assertLessEqual(parlay["haircut_pct"], 20.0)
        self.assertGreaterEqual(parlay["copula_model_prob"], 0.18)
        self.assertGreaterEqual(parlay["est_ev_pct"], -3.5)
        self.assertEqual(parlay["copula_draws"], 40000)
        self.assertEqual(parlay["pricing_label"], "FanDuel SGP")
        self.assertEqual(parlay["sgp_book"], "FanDuel")

        # Fallback to Est. Avg Book SGP only when no single sportsbook carries all legs
        split_books = [
            {**singles[0], "books": {"FanDuel": -105}},
            {**singles[1], "books": {"DraftKings": -105}},
        ]
        parlay_fb = ppe.build_optimal_sgp_parlay(split_books, stake_units=0.25)
        self.assertIsNotNone(parlay_fb)
        self.assertEqual(parlay_fb["pricing_label"], "Est. Avg Book SGP")
        self.assertEqual(parlay_fb["sgp_book"], "Avg Book")

    def test_zero_target_survivorship_and_40pct_snap_filter(self):
        # Player A played 5 active games (>=1 snap) but only had targets in 2 of them
        player_games = {
            "active zero wr": [
                {"season": 2026, "week": 9, "team": "MIN", "opponent": "NE", "position": "WR", "passing_yards": 0.0, "rushing_yards": 0.0, "receiving_yards": 45.0, "receptions": 3.0, "targets": 4.0, "carries": 0.0, "attempts": 0.0, "target_share": 0.14},
                {"season": 2026, "week": 11, "team": "MIN", "opponent": "NE", "position": "WR", "passing_yards": 0.0, "rushing_yards": 0.0, "receiving_yards": 35.0, "receptions": 3.0, "targets": 4.0, "carries": 0.0, "attempts": 0.0, "target_share": 0.14},
            ],
            "low snap wr": [
                {"season": 2026, "week": w, "team": "MIN", "opponent": "NE", "position": "WR", "passing_yards": 0.0, "rushing_yards": 0.0, "receiving_yards": 30.0, "receptions": 2.0, "targets": 2.0, "carries": 0.0, "attempts": 0.0, "target_share": 0.08}
                for w in range(9, 14)
            ],
        }
        snap_rows = [
            {"season": "2026", "week": str(w), "team": "MIN", "opponent": "NE", "player": "Active Zero WR", "position": "WR", "offense_snaps": "35", "offense_pct": "0.60"}
            for w in range(9, 14)
        ] + [
            {"season": "2026", "week": str(w), "team": "MIN", "opponent": "NE", "player": "Low Snap WR", "position": "WR", "offense_snaps": "12", "offense_pct": "0.22"}
            for w in range(9, 14)
        ]
        joined, snaps = ppe.left_join_snap_counts_to_player_games(player_games, snap_rows, {"MIN", "NE"}, 2026, 14)
        self.assertEqual(len(joined["active zero wr"]), 5)  # 3 zero-target snap games appended!
        self.assertEqual(sum(1 for r in joined["active zero wr"] if r["receiving_yards"] == 0.0), 3)

        cal = json.loads((REPO_ROOT / "data" / "live_calibration.json").read_text(encoding="utf-8"))
        game = {"game_id": "2026_14_MIN_NE", "season": "2026", "week": "14", "away_team": "MIN", "home_team": "NE"}
        history = {
            "player_games": joined,
            "player_snaps": snaps,
            "team_qb1": {},
            "ftn_usage": {},
            "def_tiers": {"pass": {"NE": "Mid-12"}, "rush": {"NE": "Mid-12"}},
            "pfr_def": {},
        }
        wx = {"venue": "Gillette Stadium", "is_indoor": False, "wind_mph": 3.0, "temp_f": 38, "wind_adj_pts": 0.0}
        inj = {"out_players": {}, "questionable_players": {}, "news_headlines": []}
        q_az = {"market": "player_reception_yds", "entity": "Active Zero WR", "side": "Over", "line": 24.5, "books": {"FanDuel": -110, "DraftKings": -110}, "book_count": 2, "avg_implied_prob": 0.524, "devig_implied_prob": 0.50, "avg_american_odds": -110, "best_book": "FanDuel", "best_american_odds": -110}
        q_low = {"market": "player_reception_yds", "entity": "Low Snap WR", "side": "Over", "line": 19.5, "books": {"FanDuel": -110, "DraftKings": -110}, "book_count": 2, "avg_implied_prob": 0.524, "devig_implied_prob": 0.50, "avg_american_odds": -110, "best_book": "FanDuel", "best_american_odds": -110}

        c_az = ppe.score_quote_candidate(q_az, game, [], history, wx, inj, [], cal["weights"])
        c_low = ppe.score_quote_candidate(q_low, game, [], history, wx, inj, [], cal["weights"])
        self.assertIsNotNone(c_az)
        self.assertEqual(c_az["l5_record"], "2/5")
        self.assertEqual(c_az["l5_pct"], 40.0)
        self.assertIsNone(c_low)  # < 40% snap share filtered out!

    def test_qb1_out_penalties_and_both_team_totals_l5_l10(self):
        cal = json.loads((REPO_ROOT / "data" / "live_calibration.json").read_text(encoding="utf-8"))
        game = {"game_id": "2026_14_MIN_NE", "season": "2026", "week": "14", "away_team": "MIN", "home_team": "NE"}
        all_games = (
            [{"season": "2026", "week": str(w), "away_team": "MIN", "home_team": "CHI", "away_score": "24", "home_score": "21"} for w in range(4, 14)]
            + [{"season": "2026", "week": str(w), "away_team": "NE", "home_team": "BUF", "away_score": "14", "home_score": "17"} for w in range(4, 14)]
        )
        history = {
            "player_games": {
                "drake maye": [{"season": 2026, "week": w, "team": "NE", "opponent": "BUF", "position": "QB", "passing_yards": 240.0, "rushing_yards": 20.0, "receiving_yards": 0.0, "receptions": 0.0, "targets": 0.0, "carries": 4.0, "attempts": 32.0, "target_share": 0.0} for w in range(4, 14)],
                "hunter henry": [{"season": 2026, "week": w, "team": "NE", "opponent": "BUF", "position": "TE", "passing_yards": 0.0, "rushing_yards": 0.0, "receiving_yards": 42.0, "receptions": 4.0, "targets": 6.0, "carries": 0.0, "attempts": 0.0, "target_share": 0.18} for w in range(4, 14)],
            },
            "player_snaps": {"hunter henry": [0.78] * 5},
            "team_qb1": {"NE": "drake maye"},
            "team_l1_qb": {"NE": "drake maye"},
            "ftn_usage": {"player_first2_read_rate": {"hunter henry": 0.65}},
            "def_tiers": {"pass": {"MIN": "Mid-12", "BUF": "Mid-12", "CHI": "Mid-12"}, "rush": {"MIN": "Mid-12"}},
            "pfr_def": {},
        }
        wx = {"venue": "Gillette Stadium", "is_indoor": False, "wind_mph": 3.0, "temp_f": 38, "wind_adj_pts": 0.0}
        inj_clean = {"out_players": {}, "questionable_players": {}, "news_headlines": []}
        inj_qb_out = {"out_players": {"drake maye": {"name": "Drake Maye", "team": "NE", "position": "QB", "status": "Out"}}, "questionable_players": {}, "news_headlines": []}

        # No positive target redistribution from QB1 absence
        self.assertEqual(ppe.compute_injury_share_boosts(history["player_games"], inj_qb_out["out_players"], "NE", team_qb1=history["team_qb1"]), {})

        q_tot = {"market": "totals", "entity": "MIN@NE", "side": "Over", "line": 39.5, "books": {"FanDuel": -110, "DraftKings": -110}, "book_count": 2, "avg_implied_prob": 0.524, "devig_implied_prob": 0.50, "avg_american_odds": -110, "best_book": "FanDuel", "best_american_odds": -110}
        q_hh = {"market": "player_reception_yds", "entity": "Hunter Henry", "side": "Over", "line": 29.5, "books": {"FanDuel": -110, "DraftKings": -110}, "book_count": 2, "avg_implied_prob": 0.524, "devig_implied_prob": 0.50, "avg_american_odds": -110, "best_book": "FanDuel", "best_american_odds": -110}

        tot_clean = ppe.score_quote_candidate(q_tot, game, all_games, history, wx, inj_clean, [], cal["weights"])
        tot_qb_out = ppe.score_quote_candidate(q_tot, game, all_games, history, wx, inj_qb_out, [], cal["weights"])
        self.assertEqual(tot_clean["l5_record"], "5/10")  # Combined MIN (5/5) + NE (0/5)!
        self.assertEqual(tot_clean["l10_record"], "10/20")
        self.assertLess(tot_qb_out["model_prob"], tot_clean["model_prob"])
        self.assertIn("New QB1 Out (-1.5 pt)", tot_qb_out["context_note"])

        # If total already dropped >= 2.0 pts from open, skip extra -1.5 pt total penalty
        open_snap = [{"checkpoint": "open", "quotes": [{"market": "totals", "entity": "MIN@NE", "side": "Over", "line": 42.0, "avg_american_odds": -110, "avg_implied_prob": 0.524}]}]
        tot_dropped = ppe.score_quote_candidate(q_tot, game, all_games, history, wx, inj_qb_out, open_snap, cal["weights"])
        self.assertNotIn("New QB1 Out (-1.5 pt)", tot_dropped["context_note"])

        hh_clean = ppe.score_quote_candidate(q_hh, game, all_games, history, wx, inj_clean, [], cal["weights"])
        hh_qb_out = ppe.score_quote_candidate(q_hh, game, all_games, history, wx, inj_qb_out, [], cal["weights"])
        self.assertLess(hh_qb_out["model_prob"], hh_clean["model_prob"])
        self.assertIn("New QB1 Out (-4%)", hh_qb_out["context_note"])

        # Backup QB already started L1 -> 0% additional QB1-out haircut!
        history_backup = {**history, "team_l1_qb": {"NE": "tommy devito"}}
        hh_backup = ppe.score_quote_candidate(q_hh, game, all_games, history_backup, wx, inj_qb_out, [], cal["weights"])
        self.assertEqual(hh_backup["model_prob"], hh_clean["model_prob"])
        self.assertIn("Backup QB Active", hh_backup["context_note"])

    def test_discrete_count_cdf_consistency_gate_and_soft_ev(self):
        # Zero mass below 0 and exact complementary CDF
        self.assertEqual(ppe.discrete_count_cdf([0.0, 1.0, 2.0, 3.0], -0.5, "Under"), 0.0)
        p_u = ppe.discrete_count_cdf([2.0, 2.0, 3.0, 1.0, 2.0], 1.5, "Under")
        p_o = ppe.discrete_count_cdf([2.0, 2.0, 3.0, 1.0, 2.0], 1.5, "Over")
        self.assertAlmostEqual(p_u + p_o, 1.0, places=9)
        self.assertGreater(p_u, 0.0)

        # Smooth soft saturation above 10% (below 14%, strictly increasing)
        s14 = ppe.soft_saturate_ev(14.0)
        s20 = ppe.soft_saturate_ev(20.0)
        self.assertGreater(s14, 10.0)
        self.assertLess(s14, s20)
        self.assertLess(s20, 14.0)

        # Empirical Consistency Gate rejects L5 0/5 & L10 1/8 contradiction
        cal = json.loads((REPO_ROOT / "data" / "live_calibration.json").read_text(encoding="utf-8"))
        game = {"game_id": "2026_14_MIN_NE", "season": "2026", "week": "14", "away_team": "MIN", "home_team": "NE"}
        history = {
            "player_games": {
                "mack hollins": [
                    {"season": 2026, "week": w, "team": "NE", "opponent": "MIN", "position": "WR", "passing_yards": 0.0, "rushing_yards": 0.0, "receiving_yards": 40.0, "receptions": (1.0 if w == 6 else 4.0), "targets": 6.0, "carries": 0.0, "attempts": 0.0, "target_share": 0.17}
                    for w in range(6, 14)
                ]
            },
            "player_snaps": {"mack hollins": [0.75] * 5},
            "team_qb1": {},
            "team_l1_qb": {},
            "ftn_usage": {},
            "def_tiers": {"pass": {"MIN": "Top-10"}},
            "pfr_def": {},
        }
        wx = {"venue": "Gillette Stadium", "is_indoor": False, "wind_mph": 3.0, "temp_f": 38, "wind_adj_pts": 0.0}
        inj = {"out_players": {}, "questionable_players": {}, "news_headlines": []}
        q_bad_under = {"market": "player_receptions", "entity": "Mack Hollins", "side": "Under", "line": 2.5, "books": {"FanDuel": 120, "BetMGM": 130}, "book_count": 2, "avg_implied_prob": ppe.american_to_implied(125), "devig_implied_prob": 0.43, "avg_american_odds": 125, "best_book": "BetMGM", "best_american_odds": 130}
        self.assertIsNone(ppe.score_quote_candidate(q_bad_under, game, [], history, wx, inj, [], cal["weights"]))

    def test_main_line_priority_max_one_alt_and_smarter_sgp(self):
        cands = [
            {"pick_id": "alt1", "market": "player_reception_yds_alternate", "entity": "WR1", "team": "NE", "side": "Over", "line": 49.5, "avg_american_odds": 140, "best_american_odds": 145, "book_count": 2, "books": {"FanDuel": 145, "DraftKings": 135}, "ev_pct": 12.0, "model_prob": 0.48, "implied_prob": 0.416, "l10_pct": 70.0, "l5_pct": 60.0},
            {"pick_id": "alt2", "market": "player_rush_yds_alternate", "entity": "RB1", "team": "NE", "side": "Over", "line": 59.5, "avg_american_odds": 135, "best_american_odds": 140, "book_count": 2, "books": {"FanDuel": 140, "DraftKings": 130}, "ev_pct": 11.5, "model_prob": 0.48, "implied_prob": 0.425, "l10_pct": 70.0, "l5_pct": 60.0},
            {"pick_id": "long", "market": "player_reception_yds_alternate", "entity": "WR9", "team": "NE", "side": "Over", "line": 99.5, "avg_american_odds": 400, "best_american_odds": 420, "book_count": 2, "books": {"FanDuel": 420, "DraftKings": 380}, "ev_pct": 13.0, "model_prob": 0.23, "implied_prob": 0.20, "l10_pct": 70.0, "l5_pct": 60.0},
            {"pick_id": "ne_u1", "market": "player_receptions", "entity": "NE_U1", "team": "NE", "side": "Under", "line": 1.5, "avg_american_odds": 120, "best_american_odds": 125, "book_count": 3, "books": {"FanDuel": 125, "DraftKings": 120, "BetMGM": 115}, "ev_pct": 11.0, "model_prob": 0.52, "implied_prob": 0.45, "l10_pct": 70.0, "l5_pct": 60.0},
            {"pick_id": "ne_u2", "market": "player_receptions", "entity": "NE_U2", "team": "NE", "side": "Under", "line": 2.5, "avg_american_odds": 110, "best_american_odds": 115, "book_count": 3, "books": {"FanDuel": 115, "DraftKings": 110, "BetMGM": 105}, "ev_pct": 10.5, "model_prob": 0.53, "implied_prob": 0.476, "l10_pct": 70.0, "l5_pct": 60.0},
            {"pick_id": "ne_u3", "market": "player_receptions", "entity": "NE_U3", "team": "NE", "side": "Under", "line": 2.5, "avg_american_odds": 105, "best_american_odds": 110, "book_count": 3, "books": {"FanDuel": 110, "DraftKings": 105, "BetMGM": 100}, "ev_pct": 10.2, "model_prob": 0.53, "implied_prob": 0.488, "l10_pct": 70.0, "l5_pct": 60.0},
            {"pick_id": "min_o1", "market": "player_reception_yds", "entity": "MIN_WR", "team": "MIN", "side": "Over", "line": 65.5, "avg_american_odds": -110, "best_american_odds": -105, "book_count": 3, "books": {"FanDuel": -105, "DraftKings": -110, "BetMGM": -115}, "ev_pct": 7.0, "model_prob": 0.56, "implied_prob": 0.524, "l10_pct": 70.0, "l5_pct": 80.0},
            {"pick_id": "m3", "market": "totals", "entity": "MIN@NE", "side": "Under", "line": 39.5, "avg_american_odds": -110, "best_american_odds": -105, "book_count": 4, "books": {"FanDuel": -105, "DraftKings": -110, "BetMGM": -110, "Caesars": -115}, "ev_pct": 5.5, "model_prob": 0.55, "implied_prob": 0.524, "l10_pct": 65.0, "l5_pct": 70.0},
            {"pick_id": "m4", "market": "spreads", "entity": "MIN", "side": "Away", "line": -4.5, "avg_american_odds": -112, "best_american_odds": -108, "book_count": 3, "books": {"FanDuel": -108, "DraftKings": -112, "BetMGM": -115}, "ev_pct": 4.5, "model_prob": 0.55, "implied_prob": 0.528, "l10_pct": 65.0, "l5_pct": 60.0},
        ]
        top5 = ppe.select_top_singles(cands, top_n=5)
        self.assertEqual(len(top5), 5)
        self.assertLessEqual(sum(1 for c in top5 if c["market"].endswith("_alternate")), 1)
        # Diversification caps: <=2 same (team, mkt, side), <=3 same mkt, <=3 same team player props
        self.assertLessEqual(sum(1 for c in top5 if (c.get("team", ""), c["market"].replace("_alternate", ""), c["side"]) == ("NE", "player_receptions", "Under")), 2)
        self.assertLessEqual(sum(1 for c in top5 if c["market"].startswith("player_") and c.get("team", "") == "NE"), 3)
        for c in top5:
            self.assertGreaterEqual(c["avg_american_odds"], -135)
            self.assertLessEqual(c["avg_american_odds"], 155)
            self.assertGreaterEqual(c["book_count"], 2)

        # Positive common-game-script correlation (+0.18) for two same-team player Unders
        rho_under = ppe._pair_correlation(cands[3], cands[4], game_total_line=39.5)
        self.assertEqual(rho_under, 0.18)

        # Low-total < 41.5 negative target-cannibalization for same-team Overs
        ne_over_1 = {**cands[0], "pick_label": "WR1 Over 49.5"}
        ne_over_2 = {"pick_id": "o2", "market": "player_receptions", "entity": "TE1", "team": "NE", "side": "Over", "line": 3.5, "avg_american_odds": -110, "implied_prob": 0.524, "model_prob": 0.56}
        self.assertEqual(ppe._pair_correlation(ne_over_1, ne_over_2, game_total_line=39.5), -0.12)

        # SGP cap: max 1 receiving leg per (team, direction) (blocks both 2 Overs and 2 Unders)
        self.assertIsNone(ppe.build_optimal_sgp_parlay([ne_over_1, ne_over_2], stake_units=0.25, qb1_out_teams={"NE"}, game_total_line=39.5))
        self.assertIsNone(ppe.build_optimal_sgp_parlay([cands[3], cands[4]], stake_units=0.25, game_total_line=39.5))

    def test_conviction_score_ranking_and_ev_guardrails(self):
        # 1. High-hit-rate main line (-1.0% EV) beats lower-prob alt longshot (+3.0% EV)
        main_anchor = {
            "pick_id": "main_anchor", "market": "player_reception_yds", "entity": "Anchor WR",
            "team": "MIN", "side": "Over", "line": 55.5, "avg_american_odds": -115, "best_american_odds": -110,
            "book_count": 4, "books": {"FanDuel": -110, "DraftKings": -115, "BetMGM": -115, "Caesars": -120},
            "implied_prob": 0.535, "open_implied_prob": 0.520, "model_prob": 0.64,
            "ev_pct": -1.0, "l10_pct": 80.0, "l5_pct": 80.0, "sim_def_pct": 75.0, "sim_def_games": 4,
        }
        alt_longshot = {
            "pick_id": "alt_longshot", "market": "player_reception_yds_alternate", "entity": "Alt WR",
            "team": "NE", "side": "Over", "line": 49.5, "avg_american_odds": 125, "best_american_odds": 125,
            "book_count": 2, "books": {"FanDuel": 125, "DraftKings": 125},
            "implied_prob": 0.444, "open_implied_prob": 0.444, "model_prob": 0.47,
            "ev_pct": 3.0, "l10_pct": 60.0, "l5_pct": 60.0, "sim_def_pct": 50.0, "sim_def_games": 2,
        }
        # 2. At equal hit rate, +EV decisively beats -2.0% EV
        eq_pos = {
            "pick_id": "eq_pos", "market": "player_rush_yds", "entity": "RB Pos",
            "team": "MIN", "side": "Over", "line": 60.5, "avg_american_odds": -108, "best_american_odds": -105,
            "book_count": 3, "books": {"FanDuel": -105, "DraftKings": -108, "BetMGM": -110},
            "implied_prob": 0.519, "open_implied_prob": 0.519, "model_prob": 0.58,
            "ev_pct": 1.5, "l10_pct": 70.0, "l5_pct": 60.0, "sim_def_pct": 50.0, "sim_def_games": 1,
        }
        eq_neg = {
            **eq_pos, "pick_id": "eq_neg", "entity": "RB Neg", "ev_pct": -2.0,
        }
        # 3. Rejected traps: EV < -2.5%, main model_prob < 0.50, alt l10 < 60% or model_prob < 0.47
        bad_ev = {**eq_pos, "pick_id": "bad_ev", "entity": "Bad EV", "ev_pct": -3.0}
        bad_main_p = {**eq_pos, "pick_id": "bad_main_p", "entity": "Bad MainP", "model_prob": 0.48}
        bad_alt_l10 = {**alt_longshot, "pick_id": "bad_alt_l10", "entity": "Bad AltL10", "l10_pct": 50.0}
        bad_alt_p = {**alt_longshot, "pick_id": "bad_alt_p", "entity": "Bad AltP", "model_prob": 0.45}

        self.assertGreater(ppe.compute_conviction_score(main_anchor), ppe.compute_conviction_score(alt_longshot))
        self.assertGreater(ppe.compute_conviction_score(eq_pos), ppe.compute_conviction_score(eq_neg))

        picked = ppe.select_top_singles(
            [alt_longshot, eq_neg, eq_pos, main_anchor, bad_ev, bad_main_p, bad_alt_l10, bad_alt_p],
            top_n=5,
        )
        picked_ids = [c["pick_id"] for c in picked]
        self.assertNotIn("bad_ev", picked_ids)
        self.assertNotIn("bad_main_p", picked_ids)
        self.assertNotIn("bad_alt_l10", picked_ids)
        self.assertNotIn("bad_alt_p", picked_ids)
        self.assertLess(picked_ids.index("main_anchor"), picked_ids.index("alt_longshot"))
        self.assertLess(picked_ids.index("eq_pos"), picked_ids.index("eq_neg"))

        # 4. SGP floor rejection: <-3.5% EV and <18% copula hit prob both return None
        low_ev_legs = [
            {"pick_id": "s1", "pick_label": "S1", "market": "player_rush_yds", "entity": "A", "team": "MIN", "side": "Over", "line": 50.5, "avg_american_odds": -125, "books": {"FanDuel": -125}, "implied_prob": 0.556, "model_prob": 0.52},
            {"pick_id": "s2", "pick_label": "S2", "market": "totals", "entity": "MIN@NE", "team": "NE", "side": "Under", "line": 40.5, "avg_american_odds": -125, "books": {"FanDuel": -125}, "implied_prob": 0.556, "model_prob": 0.52},
        ]
        self.assertIsNone(ppe.build_optimal_sgp_parlay(low_ev_legs, stake_units=0.25))

        low_prob_legs = [
            {"pick_id": "lp1", "pick_label": "LP1", "market": "player_rush_yds", "entity": "A", "team": "MIN", "side": "Over", "line": 80.5, "avg_american_odds": 150, "books": {"FanDuel": 150}, "implied_prob": 0.40, "model_prob": 0.35},
            {"pick_id": "lp2", "pick_label": "LP2", "market": "totals", "entity": "MIN@NE", "team": "NE", "side": "Under", "line": 40.5, "avg_american_odds": 150, "books": {"FanDuel": 150}, "implied_prob": 0.40, "model_prob": 0.35},
        ]
        self.assertIsNone(ppe.build_optimal_sgp_parlay(low_prob_legs, stake_units=0.25))

    def test_syllable_expanded_dp_silence_alignment(self):
        # Digit-heavy beat 2 should get far higher syllable weight than plain words
        self.assertGreater(
            rps.estimate_syllables("Hunter Henry Over 29.5 receiving yards, 1.15 units, 8 percent edge."),
            rps.estimate_syllables("Vikings versus Patriots."),
        )
        # Synthesize 7 voiced bursts separated by 0.25s silence valleys at known intervals
        rate = 24000
        burst_durs = [1.8, 3.0, 2.5, 2.5, 2.5, 2.5, 4.5]
        gap = 0.25
        pcm = array("h")
        expected_speech_ends = []
        expected_next_starts = []
        t_cur = 0.0
        for idx, bd in enumerate(burst_durs):
            n_b = int(round(bd * rate))
            for k in range(n_b):
                pcm.append(int(12000 * math.sin(2.0 * math.pi * 220.0 * k / rate)))
            t_cur += bd
            if idx < len(burst_durs) - 1:
                expected_speech_ends.append(t_cur)
                n_g = int(round(gap * rate))
                pcm.extend([0] * n_g)
                t_cur += gap
                expected_next_starts.append(t_cur)
        pcm.extend([0] * int(round(0.20 * rate)))

        segs = [
            "Vikings versus Patriots TNF: 468 lines scanned.",
            "Hunter Henry Over 29.5 receiving yards, 1.15 units, 8 percent edge.",
            "Justin Jefferson Over 74.5 receiving yards, 1.00 units, 7 percent edge.",
            "Jordan Mason Over 58.5 rushing yards, 0.90 units, 6 percent edge.",
            "Game total Under 39.5, 1.10 units, 9 percent edge.",
            "Vikings minus 4.5 spread, 0.85 units, 5 percent edge.",
            "Screenshot the five-leg card and quarter-unit parlay—drop yours in the comments.",
        ]
        with tempfile.TemporaryDirectory() as tmp:
            wav_p = Path(tmp) / "dp_test.wav"
            with wave.open(str(wav_p), "wb") as wf:
                wf.setnchannels(1)
                wf.setsampwidth(2)
                wf.setframerate(rate)
                wf.writeframes(pcm.tobytes())
            durs = rps.compute_n_scene_durations(segs, wav_p, n_scenes=7)

            # Also verify 1.14x pitch-preserving tempo pass compresses duration and preserves DP valley sync
            sped_pcm = rps.clean_pcm_audio(rps.apply_tempo_to_pcm(pcm.tobytes(), tempo=1.14, sample_rate=rate), sample_rate=rate)
            sped_wav = Path(tmp) / "dp_test_114.wav"
            with wave.open(str(sped_wav), "wb") as wf:
                wf.setnchannels(1)
                wf.setsampwidth(2)
                wf.setframerate(rate)
                wf.writeframes(sped_pcm)
            sped_durs = rps.compute_n_scene_durations(segs, sped_wav, n_scenes=7)
            self.assertAlmostEqual(sum(sped_durs), sum(durs) / 1.14, delta=0.45)
            sped_samples = array("h")
            sped_samples.frombytes(sped_pcm)
            valleys, _, _ = rps.detect_silence_valleys(sped_samples, rate, min_ms=140)
            self.assertGreaterEqual(len(valleys), 6)
            cum_s = 0.0
            for i in range(6):
                cum_s += sped_durs[i]
                self.assertTrue(any(v[0] <= cum_s <= v[1] for v in valleys), msg=f"cut {cum_s} not in valleys {valleys}")

        self.assertEqual(len(durs), 7)
        cum = 0.0
        for i in range(6):
            cum += durs[i]
            # Every boundary cut must fall strictly after burst end (+0.12s pad) and before next burst!
            self.assertGreaterEqual(cum, expected_speech_ends[i] + 0.08)
            self.assertLessEqual(cum, expected_next_starts[i] + 0.02)

    def test_clean_pcm_audio_dead_air_pause_compression(self):
        rate = 24000
        pcm = array("h")
        # 1.2s voiced burst + 0.80s silent dead air + 1.2s voiced burst
        for k in range(int(round(1.2 * rate))):
            pcm.append(int(12000 * math.sin(2.0 * math.pi * 220.0 * k / rate)))
        pcm.extend([0] * int(round(0.80 * rate)))
        for k in range(int(round(1.2 * rate))):
            pcm.append(int(12000 * math.sin(2.0 * math.pi * 220.0 * k / rate)))

        cleaned = rps.clean_pcm_audio(pcm.tobytes(), sample_rate=rate)
        out_samples = array("h")
        out_samples.frombytes(cleaned)
        out_dur = len(out_samples) / float(rate)
        # Expected: ~1.2 + 0.24 + 1.2 + 0.20 trailing pad = ~2.84s (compressed ~0.56s from ~3.40s)
        self.assertAlmostEqual(out_dur, 2.84, delta=0.10)

        valleys, _, _ = rps.detect_silence_valleys(out_samples, rate, min_ms=140)
        self.assertEqual(len(valleys), 1)
        v_start, v_end, _, v_cut = valleys[0]
        v_dur = v_end - v_start
        self.assertGreaterEqual(v_dur, 0.18)
        self.assertLessEqual(v_dur, 0.30)
        # Verify exact valley midpoint (~120ms after speech ends and ~120ms before next beat starts)
        self.assertAlmostEqual(v_cut, 0.5 * (v_start + v_end), delta=0.002)
        self.assertGreaterEqual(v_cut - v_start, 0.09)
        self.assertLessEqual(v_cut - v_start, 0.15)
        self.assertGreaterEqual(v_end - v_cut, 0.09)
        self.assertLessEqual(v_end - v_cut, 0.15)

    def test_qb_kneeldown_rush_over_filter_and_staggered_main_fill(self):
        cal = json.loads((REPO_ROOT / "data" / "live_calibration.json").read_text(encoding="utf-8"))
        game = {"game_id": "2026_14_MIN_NE", "season": "2026", "week": "14", "away_team": "MIN", "home_team": "NE"}
        history = {
            "player_games": {
                "kirk cousins": [
                    {"season": 2026, "week": w, "team": "MIN", "opponent": "NE", "position": "QB", "passing_yards": 230.0, "rushing_yards": 4.0, "receiving_yards": 0.0, "receptions": 0.0, "targets": 0.0, "carries": 2.0, "attempts": 30.0, "target_share": 0.0}
                    for w in range(9, 14)
                ],
                "mislabeled qb": [
                    {"season": 2026, "week": w, "team": "NE", "opponent": "MIN", "position": "", "passing_yards": 190.0, "rushing_yards": 5.0, "receiving_yards": 0.0, "receptions": 0.0, "targets": 0.0, "carries": 2.0, "attempts": 25.0, "target_share": 0.0}
                    for w in range(9, 14)
                ],
                "mobile qb": [
                    {"season": 2026, "week": w, "team": "MIN", "opponent": "NE", "position": "QB", "passing_yards": 220.0, "rushing_yards": 32.0, "receiving_yards": 0.0, "receptions": 0.0, "targets": 0.0, "carries": 6.0, "attempts": 28.0, "target_share": 0.0}
                    for w in range(9, 14)
                ],
                "goal rb": [
                    {"season": 2026, "week": w, "team": "MIN", "opponent": "NE", "position": "RB", "passing_yards": 0.0, "rushing_yards": 12.0, "receiving_yards": 5.0, "receptions": 1.0, "targets": 1.0, "carries": 4.0, "attempts": 0.0, "target_share": 0.04}
                    for w in range(9, 14)
                ],
            },
            "player_snaps": {"kirk cousins": [0.98] * 5, "mislabeled qb": [0.95] * 5, "mobile qb": [1.0] * 5, "goal rb": [0.55] * 5},
            "team_qb1": {"MIN": "kirk cousins"},
            "team_l1_qb": {"MIN": "kirk cousins", "NE": "mislabeled qb"},
            "ftn_usage": {},
            "def_tiers": {"pass": {"NE": "Mid-12", "MIN": "Mid-12"}, "rush": {"NE": "Mid-12", "MIN": "Mid-12"}},
            "pfr_def": {},
        }
        wx = {"venue": "Gillette Stadium", "is_indoor": False, "wind_mph": 3.0, "temp_f": 38, "wind_adj_pts": 0.0}
        inj = {"out_players": {}, "questionable_players": {}, "news_headlines": []}

        def _q(mkt: str, ent: str, side: str, line: float) -> dict:
            return {
                "market": mkt, "entity": ent, "side": side, "line": line,
                "books": {"FanDuel": -110, "DraftKings": -110}, "book_count": 2,
                "avg_implied_prob": 0.524, "devig_implied_prob": 0.50,
                "avg_american_odds": -110, "best_book": "FanDuel", "best_american_odds": -110,
            }

        # Excluded: QB player_rush_yds & alternate Overs with line <= 2.5 (by position or team_qb1/team_l1_qb)
        self.assertIsNone(ppe.score_quote_candidate(_q("player_rush_yds", "Kirk Cousins", "Over", 0.5), game, [], history, wx, inj, [], cal["weights"]))
        self.assertIsNone(ppe.score_quote_candidate(_q("player_rush_yds_alternate", "Kirk Cousins", "Over", 2.5), game, [], history, wx, inj, [], cal["weights"]))
        self.assertIsNone(ppe.score_quote_candidate(_q("player_rush_yds", "Mislabeled QB", "Over", 1.5), game, [], history, wx, inj, [], cal["weights"]))

        # Allowed: QB Under (even <= 2.5 or 19.5), mobile QB Over > 2.5, RB Over <= 2.5
        self.assertIsNotNone(ppe.score_quote_candidate(_q("player_rush_yds", "Kirk Cousins", "Under", 19.5), game, [], history, wx, inj, [], cal["weights"]))
        self.assertIsNotNone(ppe.score_quote_candidate(_q("player_rush_yds", "Mobile QB", "Over", 18.5), game, [], history, wx, inj, [], cal["weights"]))
        self.assertIsNotNone(ppe.score_quote_candidate(_q("player_rush_yds", "Goal RB", "Over", 2.5), game, [], history, wx, inj, [], cal["weights"]))

        # Defense-in-depth in select_top_singles + Tier-2 staggered-line main fill
        tier1_pick = {
            "pick_id": "t1", "market": "totals", "entity": "MIN@NE", "team": "NE", "position": "",
            "side": "Over", "line": 39.5, "avg_american_odds": -110, "best_american_odds": -110,
            "book_count": 2, "books": {"FanDuel": -110, "DraftKings": -110},
            "implied_prob": 0.524, "model_prob": 0.56, "ev_pct": 5.0, "l10_pct": 70.0, "l5_pct": 80.0,
        }
        qb_kneel_trap = {
            "pick_id": "qb_kneel", "market": "player_rush_yds", "entity": "Pocket QB", "team": "MIN", "position": "QB",
            "side": "Over", "line": 0.5, "avg_american_odds": -115, "best_american_odds": -110,
            "book_count": 2, "books": {"FanDuel": -110, "DraftKings": -120},
            "implied_prob": 0.535, "model_prob": 0.55, "ev_pct": 4.0, "l10_pct": 60.0, "l5_pct": 60.0,
        }
        staggered_fd = {
            "pick_id": "td_19.5", "market": "player_rush_yds", "entity": "Tommy DeVito", "team": "NE", "position": "QB",
            "side": "Under", "line": 19.5, "avg_american_odds": -113, "best_american_odds": -113,
            "book_count": 1, "books": {"FanDuel": -113},
            "implied_prob": 0.531, "model_prob": 0.546, "ev_pct": 2.88, "l10_pct": 80.0, "l5_pct": 80.0,
        }
        staggered_dk = {
            "pick_id": "td_17.5", "market": "player_rush_yds", "entity": "Tommy DeVito", "team": "NE", "position": "QB",
            "side": "Under", "line": 17.5, "avg_american_odds": -107, "best_american_odds": -107,
            "book_count": 1, "books": {"DraftKings": -107},
            "implied_prob": 0.517, "model_prob": 0.503, "ev_pct": -2.78, "l10_pct": 60.0, "l5_pct": 60.0,
        }
        picked = ppe.select_top_singles([tier1_pick, qb_kneel_trap, staggered_fd, staggered_dk], top_n=2)
        picked_ids = [c["pick_id"] for c in picked]
        self.assertNotIn("qb_kneel", picked_ids)
        self.assertEqual(picked_ids, ["t1", "td_19.5"])

    def test_single_book_pluralization_and_snapshots_index_excludes_self(self):
        cal = json.loads((REPO_ROOT / "data" / "live_calibration.json").read_text(encoding="utf-8"))
        game = {"game_id": "2026_14_MIN_NE", "season": "2026", "week": "14", "away_team": "MIN", "home_team": "NE"}
        history = {
            "player_games": {
                "justin jefferson": [
                    {"season": 2026, "week": w, "team": "MIN", "opponent": "NE", "position": "WR", "passing_yards": 0.0, "rushing_yards": 0.0, "receiving_yards": 85.0, "receptions": 6.0, "targets": 9.0, "carries": 0.0, "attempts": 0.0, "target_share": 0.28}
                    for w in range(9, 14)
                ]
            },
            "player_snaps": {"justin jefferson": [0.92] * 5},
            "team_qb1": {},
            "team_l1_qb": {},
            "ftn_usage": {},
            "def_tiers": {"pass": {"NE": "Mid-12"}, "rush": {"NE": "Mid-12"}},
            "pfr_def": {},
        }
        wx = {"venue": "Gillette Stadium", "is_indoor": False, "wind_mph": 3.0, "temp_f": 38, "wind_adj_pts": 0.0}
        inj = {"out_players": {}, "questionable_players": {}, "news_headlines": []}
        q1 = {
            "market": "player_reception_yds", "entity": "Justin Jefferson", "side": "Over", "line": 74.5,
            "books": {"FanDuel": -110}, "book_count": 1, "avg_implied_prob": 0.524,
            "devig_implied_prob": 0.50, "avg_american_odds": -110, "best_book": "FanDuel", "best_american_odds": -110,
        }
        q2 = {**q1, "books": {"FanDuel": -110, "DraftKings": -108}, "book_count": 2}
        c1 = ppe.score_quote_candidate(q1, game, [], history, wx, inj, [], cal["weights"])
        c2 = ppe.score_quote_candidate(q2, game, [], history, wx, inj, [], cal["weights"])
        self.assertIn("(1 book)", c1["price_trend"])
        self.assertNotIn("(1 books)", c1["price_trend"])
        self.assertIn("(2 books)", c2["price_trend"])

        with tempfile.TemporaryDirectory() as tmp:
            snaps = Path(tmp) / "line_snapshots"
            snaps.mkdir(parents=True, exist_ok=True)
            (snaps / "2026_14_MIN_NE.json").write_text(
                json.dumps({
                    "game_id": "2026_14_MIN_NE", "season": 2026, "week": 14,
                    "away_team": "MIN", "home_team": "NE",
                    "kickoff_utc": "2026-12-11T01:15:00+00:00",
                    "spotlight_reason": "Thursday Night Football",
                    "snapshots": [{"checkpoint": "open", "captured_at_utc": "2026-12-10T16:16:27+00:00", "quote_count": 468, "quotes": []}],
                }),
                encoding="utf-8",
            )
            manifest1 = ppe.write_snapshots_index(snaps, stamp_utc="2026-12-11T10:00:00+00:00")
            manifest2 = ppe.write_snapshots_index(snaps, stamp_utc="2026-12-11T10:05:00+00:00")
            self.assertEqual(manifest1["snapshot_count"], 1)
            self.assertEqual(manifest2["snapshot_count"], 1)  # Excludes index.json itself!
            self.assertEqual(manifest2["games"][0]["file"], "2026_14_MIN_NE.json")
            self.assertEqual(manifest2["games"][0]["slot_label"], "TNF")
            self.assertEqual(manifest2["games"][0]["latest_checkpoint"], "open")
            self.assertEqual(manifest2["games"][0]["quote_count"], 468)


class TestNarrationGateGradingCalibrationAndRender(unittest.TestCase):
    def _sample_payload(self) -> dict:
        singles = [
            {
                "pick_id": f"id_{i}", "market": "player_reception_yds", "entity": f"Player{i} Smith{i}",
                "team": "MIN", "opponent": "NE", "side": "Over", "line": 50.5 + i,
                "pick_label": f"Player{i} Smith{i} Over {50.5 + i} Rec Yds",
                "units": 1.0, "avg_american_odds": -110, "best_book": "FanDuel", "best_american_odds": -105,
                "books": {"FanDuel": -105, "DraftKings": -110},
                "implied_prob": 0.524, "model_prob": 0.585, "ev_pct": 11.6, "best_ev_pct": 11.6, "ev_vs_avg": 11.6,
                "conviction_score": 78.5,
                "l5_pct": 80.0, "l5_record": "4/5", "l10_pct": 70.0, "l10_record": "7/10",
                "sim_def_pct": 75.0, "sim_def_record": "3/4", "sim_def_tier": "Mid-12",
                "context_note": "1st/2nd Read 62% | TgtSh 26% | 7.8 YPT",
                "open_american_odds": -115, "open_implied_prob": 0.535, "price_trend": "Open -115 -> Now -110",
            }
            for i in range(1, 6)
        ]
        parlay = ppe.build_optimal_sgp_parlay(
            [{**s, "market": ["player_pass_yds", "player_reception_yds", "player_receptions", "totals", "player_rush_yds"][idx]} for idx, s in enumerate(singles)],
            stake_units=0.25,
        )
        payload = {
            "generated_at": "2026-12-10 23:55 UTC",
            "game_id": "2026_14_MIN_NE", "season": 2026, "week": 14,
            "away_team": "MIN", "home_team": "NE",
            "matchup": "MIN @ NE", "matchup_nicknames": "Vikings @ Patriots", "matchup_spoken": "Vikings at Patriots",
            "spotlight_reason": "Thursday Night Football",
            "slot_label": "TNF",
            "quote_count": 468,
            "skip_short_upload": False,
            "weather": {"venue": "Gillette Stadium", "is_indoor": False, "wind_mph": 4.0, "temp_f": 34, "forecast": "Clear", "wind_adj_pts": 0.0},
            "out_players_summary": ["Example Player (NE WR)"],
            "singles": singles,
            "parlay": parlay,
        }
        segs = ppe.build_primetime_fallback_segments(payload)
        payload["narration_segments"] = segs
        payload["narration"] = " ".join(segs)
        return payload

    def test_zero_hallucination_7_beat_gate(self):
        payload = self._sample_payload()
        segs = payload["narration_segments"]
        ok, reason = ppe.verify_primetime_narration_segments(segs, payload)
        self.assertTrue(ok, msg=reason)
        wc = len(" ".join(segs).split())
        self.assertGreaterEqual(wc, 55)
        self.assertLessEqual(wc, 115)
        self.assertEqual(segs[6], ppe.build_primetime_cta_beat(payload))
        self.assertEqual(
            rps.build_youtube_short_title(payload),
            "Vikings vs Patriots TNF: Top 5 +EV Props & Parlay #NFLBetting #Shorts",
        )

        bad_num = list(segs)
        bad_num[1] = bad_num[1] + " plus 999 yards."
        ok_bad, _ = ppe.verify_primetime_narration_segments(bad_num, payload)
        self.assertFalse(ok_bad)

        ok_len, _ = ppe.verify_primetime_narration_segments(segs[:6], payload)
        self.assertFalse(ok_len)

        bad_ent = list(segs)
        bad_ent[2] = bad_ent[2].replace("Smith2", "Unknown")
        ok_ent, _ = ppe.verify_primetime_narration_segments(bad_ent, payload)
        self.assertFalse(ok_ent)

        bad_hook = list(segs)
        bad_hook[6] = "Tap the link on my channel."
        ok_hook, _ = ppe.verify_primetime_narration_segments(bad_hook, payload)
        self.assertFalse(ok_hook)

        bloated = list(segs)
        bloated[1] = bloated[1] + (" extra verified word" * 30)
        ok_bloat, _ = ppe.verify_primetime_narration_segments(bloated, payload)
        self.assertFalse(ok_bloat)

    def test_card_value_badge_formatting_and_anchor_narration(self):
        self.assertEqual(rps.format_pick_value_badge(0.614, 4.2, "FanDuel"), "61% Win • +4.2% EV")
        self.assertEqual(rps.format_pick_value_badge(0.582, -1.2, "DraftKings"), "58% Win • Best Line DraftKings")
        self.assertEqual(rps.format_sgp_value_badge(0.24, -2.1, "FanDuel"), "24% Win • Best Line FanDuel")
        self.assertEqual(rps.format_sgp_value_badge(0.29, 3.4, "DraftKings"), "29% Win • +3.4% EV")

        payload = self._sample_payload()
        payload["singles"][0]["ev_pct"] = -1.2
        payload["singles"][0]["best_ev_pct"] = -1.2
        payload["singles"][0]["best_book"] = "DraftKings"
        segs = ppe.build_primetime_fallback_segments(payload)
        self.assertIn("DraftKings", segs[1])
        self.assertNotIn("-1.2", segs[1])
        self.assertNotIn("edge", segs[1])
        ok, reason = ppe.verify_primetime_narration_segments(segs, payload)
        self.assertTrue(ok, msg=reason)

    def test_tuesday_grader_and_bounded_calibration(self):
        game_row = {"season": "2026", "week": "14", "away_team": "MIN", "home_team": "NE", "away_score": "20", "home_score": "17"}
        stats = {
            (2026, 14, "justin jefferson"): {"receiving_yards": 95.0, "receptions": 7.0, "passing_yards": 0.0, "rushing_yards": 0.0},
            (2026, 14, "rhamondre stevenson"): {"receiving_yards": 10.0, "receptions": 2.0, "passing_yards": 0.0, "rushing_yards": 50.0},
        }
        snaps = {(2026, 14, "justin jefferson"): 0.90, (2026, 14, "rhamondre stevenson"): 0.70, (2026, 14, "dnp player"): 0.0}

        p_win = {"pick_id": "1", "pick_label": "JJ Over 75.5", "market": "player_reception_yds", "entity": "Justin Jefferson", "side": "Over", "line": 75.5, "units": 1.0, "avg_american_odds": 100}
        p_loss = {"pick_id": "2", "pick_label": "RS Over 60.5", "market": "player_rush_yds", "entity": "Rhamondre Stevenson", "side": "Over", "line": 60.5, "units": 1.0, "avg_american_odds": -110}
        p_push = {"pick_id": "3", "pick_label": "Total Over 37", "market": "totals", "entity": "MIN@NE", "side": "Over", "line": 37.0, "units": 1.0, "avg_american_odds": -110}
        p_void = {"pick_id": "4", "pick_label": "DNP Over 20.5", "market": "player_reception_yds", "entity": "DNP Player", "side": "Over", "line": 20.5, "units": 1.0, "avg_american_odds": -110}

        r_win = tac.grade_single_pick(p_win, game_row, stats, snaps)
        r_loss = tac.grade_single_pick(p_loss, game_row, stats, snaps)
        r_push = tac.grade_single_pick(p_push, game_row, stats, snaps)
        r_void = tac.grade_single_pick(p_void, game_row, stats, snaps)

        self.assertEqual((r_win["status"], r_win["pnl_units"]), ("WIN", 1.0))
        self.assertEqual((r_loss["status"], r_loss["pnl_units"]), ("LOSS", -1.0))
        self.assertEqual((r_push["status"], r_push["pnl_units"]), ("PUSH", 0.0))
        self.assertEqual((r_void["status"], r_void["pnl_units"]), ("VOID-DNP", 0.0))

        # Parlay with 1 WIN + 1 VOID reprices and wins
        parlay = {"units": 0.25, "est_book_decimal": 3.0, "legs": [{"pick_id": "1", "avg_american_odds": 100}, {"pick_id": "4", "avg_american_odds": -110}]}
        pr = tac.grade_sgp_parlay(parlay, [r_win, r_void])
        self.assertEqual(pr["status"], "WIN")
        self.assertGreater(pr["pnl_units"], 0.0)

        # Bounded calibration check
        cal = json.loads((REPO_ROOT / "data" / "live_calibration.json").read_text(encoding="utf-8"))
        # l5_hit predicts accurately, weather_adj predicts poorly
        samples = [
            (
                {"model_prob": 0.65, "feature_scores": {"l5_hit": 0.90, "l10_hit": 0.5, "sim_def_hit": 0.5, "usage_ftn": 0.5, "def_matchup_pfr": 0.5, "line_movement_clv": 0.5, "weather_adj": 0.10}},
                {"status": "WIN"},
            ),
            (
                {"model_prob": 0.40, "feature_scores": {"l5_hit": 0.10, "l10_hit": 0.5, "sim_def_hit": 0.5, "usage_ftn": 0.5, "def_matchup_pfr": 0.5, "line_movement_clv": 0.5, "weather_adj": 0.90}},
                {"status": "LOSS"},
            ),
        ]
        new_cal = tac.update_calibration_weights(cal, samples)
        new_w = new_cal["weights"]
        self.assertAlmostEqual(sum(new_w.values()), 1.0, places=3)
        for v in new_w.values():
            self.assertGreaterEqual(v, 0.03)
            self.assertLessEqual(v, 0.35)
        self.assertGreater(new_w["l5_hit"], cal["weights"]["l5_hit"])
        self.assertLess(new_w["weather_adj"], cal["weights"]["weather_adj"])

    def test_7_scene_and_4_scene_short_render_smoke(self):
        payload = self._sample_payload()
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            scenes = rps.render_primetime_scenes(payload, tmp_dir)
            self.assertEqual(len(scenes), 7)
            for p in scenes:
                self.assertTrue(p.exists())
                with Image.open(p) as im:
                    self.assertEqual(im.size, (1080, 1920))
            mp4 = tmp_dir / "primetime_test.mp4"
            durs = rps.build_n_scene_mp4(scenes, payload["narration_segments"], None, mp4, default_duration=26.0)
            self.assertEqual(len(durs), 7)
            self.assertLessEqual(durs[0], 3.5)
            self.assertAlmostEqual(sum(durs), 26.0, delta=0.1)
            self.assertTrue(mp4.exists() and mp4.stat().st_size > 1000)

            cal = json.loads((REPO_ROOT / "data" / "live_calibration.json").read_text(encoding="utf-8"))
            audit_payload = {
                "summary": {
                    "graded_games": 1, "singles_record": "3-2-0", "singles_voids": 0,
                    "singles_pnl": 1.15, "sgp_record": "0-1-0", "sgp_pnl": -0.25,
                    "total_pnl": 0.90, "total_risked": 5.25, "roi_pct": 17.1, "brier_score": 0.215,
                    "latest_week": {"week": 14, "record": "3-2-0", "pnl_units": 0.90, "roi_pct": 17.1},
                },
                "weights": cal["weights"],
            }
            a_scenes = tac.render_audit_scenes(audit_payload, tmp_dir)
            self.assertEqual(len(a_scenes), 4)
            a_mp4 = tmp_dir / "audit_test.mp4"
            a_durs = rps.build_n_scene_mp4(a_scenes, ["b1", "b2", "b3", "b4"], None, a_mp4, default_duration=16.0)
            self.assertEqual(len(a_durs), 4)
            self.assertTrue(a_mp4.exists() and a_mp4.stat().st_size > 1000)


if __name__ == "__main__":
    unittest.main()
