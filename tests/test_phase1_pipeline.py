from datetime import datetime, timezone
import json
import sys
import tempfile
import unittest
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
            {"pick_id": f"p{i}", "pick_label": f"Leg {i}", "market": m, "entity": e, "team": "MIN", "side": "Over", "line": 10.5, "avg_american_odds": -105, "implied_prob": 0.512, "model_prob": 0.59}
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
        self.assertLessEqual(parlay["leg_count"], 5)
        self.assertGreaterEqual(parlay["haircut_pct"], 15.0)
        self.assertLessEqual(parlay["haircut_pct"], 22.0)
        self.assertEqual(parlay["copula_draws"], 40000)
        self.assertEqual(parlay["pricing_label"], "Est. Avg Book SGP")


class TestNarrationGateGradingCalibrationAndRender(unittest.TestCase):
    def _sample_payload(self) -> dict:
        singles = [
            {
                "pick_id": f"id_{i}", "market": "player_reception_yds", "entity": f"Player{i} Smith{i}",
                "team": "MIN", "opponent": "NE", "side": "Over", "line": 50.5 + i,
                "pick_label": f"Player{i} Smith{i} Over {50.5 + i} Rec Yds",
                "units": 1.0, "avg_american_odds": -110, "best_book": "FanDuel", "best_american_odds": -105,
                "implied_prob": 0.524, "model_prob": 0.585, "ev_pct": 11.6, "best_ev_pct": 14.2,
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
        self.assertEqual(segs[6], ppe.PRIMETIME_COMMENT_CTA_BEAT)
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
