from array import array
import json
import math
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
import wave

from PIL import Image

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = REPO_ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import generate_weekly_radar as gwr
import primetime_picks_engine as ppe
import render_and_upload_short as raus
import render_hub_video as rhv
import render_primetime_short as rps
import tuesday_audit_and_calibrate as tac


def _assert_shorts_pixel_safe_zones(testcase: unittest.TestCase, png_path: Path) -> None:
    """Verify rendered 1080x1920 PNG has pure #0B132B background in x>=896 (y>=24) and y>=1420."""
    with Image.open(png_path) as im:
        rgb = im.convert("RGB")
        testcase.assertEqual(rgb.size, (1080, 1920))
        bg = raus.SHORTS_BG_RGB  # (11, 19, 43)

        # Right-side engagement column danger zone: x in [896..1079], y in [24..1919]
        right_crop = rgb.crop((896, 24, 1080, 1920))
        right_colors = right_crop.getcolors(maxcolors=256)
        testcase.assertIsNotNone(right_colors, f"{png_path.name}: too many stray colors in right zone x>=896")
        testcase.assertEqual(
            [c[1] for c in right_colors],
            [bg],
            f"{png_path.name}: non-background pixels detected in right engagement zone x>=896: {right_colors}",
        )

        # Bottom title/caption + Related Video chip danger zone: x in [0..1079], y in [1420..1919]
        bottom_crop = rgb.crop((0, 1420, 1080, 1920))
        bottom_colors = bottom_crop.getcolors(maxcolors=256)
        testcase.assertIsNotNone(bottom_colors, f"{png_path.name}: too many stray colors in bottom zone y>=1420")
        testcase.assertEqual(
            [c[1] for c in bottom_colors],
            [bg],
            f"{png_path.name}: non-background pixels detected in bottom danger zone y>=1420: {bottom_colors}",
        )


def _assert_scene1_bounds(testcase: unittest.TestCase, bounds: dict[str, tuple[int, int, int, int]]) -> None:
    testcase.assertIn("primary_stat", bounds)
    testcase.assertIn("cta_banner", bounds)
    for name, (x1, y1, x2, y2) in bounds.items():
        testcase.assertGreaterEqual(x1, raus.SAFE_X_MIN, f"{name} x1={x1} < {raus.SAFE_X_MIN}")
        testcase.assertLessEqual(x2, raus.SAFE_X_MAX, f"{name} x2={x2} > {raus.SAFE_X_MAX}")
        testcase.assertGreaterEqual(y1, raus.SAFE_Y_MIN, f"{name} y1={y1} < {raus.SAFE_Y_MIN}")
        testcase.assertLessEqual(y2, raus.SAFE_Y_MAX, f"{name} y2={y2} > {raus.SAFE_Y_MAX}")
    testcase.assertGreaterEqual(bounds["primary_stat"][1], 220, "hero primary_stat must start at y >= 220")
    testcase.assertLessEqual(bounds["cta_banner"][3], raus.SAFE_CTA_Y_MAX, "cta_banner must end at y <= 1380")


class TestZeroPreambleHooksAndCTAs(unittest.TestCase):
    def _sample_weather_games(self, wind0: float = 15.0, adj0: float = -0.96, temp0: int = 55) -> list[dict]:
        return [
            {
                "away_team": "NYG", "home_team": "SEA", "matchup": "NYG @ SEA",
                "matchup_nicknames": "Giants @ Seahawks", "matchup_spoken": "Giants at Seahawks",
                "week": 14, "city": "Seattle", "venue": "Lumen Field", "is_indoor": False,
                "wind_mph": wind0, "temp_f": temp0, "forecast": "Chance Light Rain",
                "wind_adj_pts": adj0, "total_line": 40.5, "spread_line": 7.5,
                "away_rest": 7, "home_rest": 6, "rest_diff": -1, "div_game": False,
                "signal": "UNDER LEAN • 62.7% Hist. Under (15+ mph)" if wind0 >= 15.0 else "COLD MYTH TRAP • Calm Wind = 0.0 pt Penalty",
            },
            {
                "away_team": "BUF", "home_team": "GB", "matchup": "BUF @ GB",
                "matchup_nicknames": "Bills @ Packers", "matchup_spoken": "Bills at Packers",
                "week": 14, "city": "Green Bay", "venue": "Lambeau Field", "is_indoor": False,
                "wind_mph": 3.0, "temp_f": 34, "forecast": "Partly Cloudy",
                "wind_adj_pts": 0.0, "total_line": 49.5, "spread_line": -2.5,
                "away_rest": 7, "home_rest": 7, "rest_diff": 0, "div_game": False,
                "signal": "COLD MYTH TRAP • Calm Wind = 0.0 pt Penalty",
            },
            {
                "away_team": "MIN", "home_team": "NE", "matchup": "MIN @ NE",
                "matchup_nicknames": "Vikings @ Patriots", "matchup_spoken": "Vikings at Patriots",
                "week": 14, "city": "Foxborough", "venue": "Gillette Stadium", "is_indoor": False,
                "wind_mph": 1.0, "temp_f": 34, "forecast": "Clear",
                "wind_adj_pts": 0.0, "total_line": 39.5, "spread_line": -4.5,
                "away_rest": 4, "home_rest": 4, "rest_diff": 0, "div_game": False,
                "signal": "COLD MYTH TRAP • Calm Wind = 0.0 pt Penalty",
            },
        ]

    def _sample_primetime_payload(self, ev_vals: list[float] | None = None) -> dict:
        evs = ev_vals or [11.6, 8.2, 5.4, 3.1, 1.9]
        singles = [
            {
                "pick_id": f"id_{i}", "market": "player_reception_yds", "entity": f"Player{i} Smith{i}",
                "team": "MIN", "opponent": "NE", "side": "Over", "line": 50.5 + i,
                "pick_label": f"Player{i} Smith{i} Over {50.5 + i} Rec Yds",
                "units": 1.0, "avg_american_odds": -110, "best_book": "FanDuel", "best_american_odds": -105,
                "books": {"FanDuel": -105, "DraftKings": -110},
                "implied_prob": 0.524, "model_prob": 0.585, "ev_pct": evs[i - 1], "best_ev_pct": evs[i - 1],
                "ev_vs_avg": evs[i - 1], "conviction_score": 78.5,
                "l5_pct": 80.0, "l5_record": "4/5", "l10_pct": 70.0, "l10_record": "7/10",
                "sim_def_pct": 75.0, "sim_def_record": "3/4", "sim_def_tier": "Mid-12",
                "context_note": "1st/2nd Read 62% | TgtSh 26% | 7.8 YPT",
                "open_american_odds": -115, "open_implied_prob": 0.535, "price_trend": "Open -115 -> Now -110",
            }
            for i in range(1, 6)
        ]
        return {
            "generated_at": "2026-12-10 23:55 UTC",
            "game_id": "2026_14_MIN_NE", "season": 2026, "week": 14,
            "away_team": "MIN", "home_team": "NE",
            "matchup": "MIN @ NE", "matchup_nicknames": "Vikings @ Patriots", "matchup_spoken": "Vikings at Patriots",
            "spotlight_reason": "Thursday Night Football", "slot_label": "TNF", "quote_count": 468,
            "skip_short_upload": False,
            "weather": {"venue": "Gillette Stadium", "is_indoor": False, "wind_mph": 4.0, "temp_f": 34, "forecast": "Clear", "wind_adj_pts": 0.0},
            "out_players_summary": ["Example Player (NE WR)"],
            "singles": singles,
            "parlay": None,
        }

    def test_weather_zero_preamble_hooks_all_regimes_and_rejects_slow_intros(self):
        # 1. >=15 mph wind triggers 62.7% Under signal verbatim
        games_windy = self._sample_weather_games(wind0=15.0, adj0=-0.96, temp0=55)
        segs = gwr.build_fallback_segments(games_windy)
        self.assertTrue(
            segs[0].startswith("15 mph wind in Seattle just triggered our 62.7% Under signal (-0.96 pts)"),
            msg=segs[0],
        )
        ok, reason = gwr.verify_narration_segments(segs, games_windy)
        self.assertTrue(ok, msg=reason)

        # 2. 12..15 mph wind regime
        games_mid = self._sample_weather_games(wind0=14.0, adj0=-0.64, temp0=50)
        segs_mid = gwr.build_fallback_segments(games_mid)
        self.assertTrue(segs_mid[0].startswith("14 mph wind in Seattle just cut -0.64 pts"))
        ok_m, r_m = gwr.verify_narration_segments(segs_mid, games_mid)
        self.assertTrue(ok_m, msg=r_m)

        # 3. Cold-myth regime (<=38F, calm wind)
        games_cold = self._sample_weather_games(wind0=3.0, adj0=0.0, temp0=32)
        segs_cold = gwr.build_fallback_segments(games_cold)
        self.assertTrue(segs_cold[0].startswith("32°F in Seattle with just 3 mph wind means 0.0 pts"))
        ok_c, r_c = gwr.verify_narration_segments(segs_cold, games_cold)
        self.assertTrue(ok_c, msg=r_c)

        # 4. Clean outdoor regime
        games_clean = self._sample_weather_games(wind0=4.0, adj0=0.0, temp0=62)
        segs_clean = gwr.build_fallback_segments(games_clean)
        self.assertTrue(segs_clean[0].startswith("4 mph wind in Seattle leaves 0.0 pts"))
        ok_cl, r_cl = gwr.verify_narration_segments(segs_clean, games_clean)
        self.assertTrue(ok_cl, msg=r_cl)

        # 5. Slow preambles and unclickable description/comment link CTAs are rejected
        for bad_intro in (
            "Here are the top three NFL stadium weather adjustments for Giants at Seahawks at 15 mph.",
            "Wind kills NFL overs, cold weather doesn't: Giants at Seahawks faces 15 mph wind.",
            "Welcome back to our weekly weather breakdown for Giants at Seahawks.",
        ):
            bad = [bad_intro] + segs[1:]
            ok_b, _ = gwr.verify_narration_segments(bad, games_windy)
            self.assertFalse(ok_b, f"Should reject slow preamble: {bad_intro}")

        bad_cta = segs[:3] + ["Click the link in description to get the six-tab Excel model."]
        ok_cta, _ = gwr.verify_narration_segments(bad_cta, games_windy)
        self.assertFalse(ok_cta)

        # 6. Numeric whitelist strictly rejects unverified wind speed
        bad_num = [segs[0].replace("15 mph", "99 mph")] + segs[1:]
        ok_num, _ = gwr.verify_narration_segments(bad_num, games_windy)
        self.assertFalse(ok_num)

    def test_primetime_zero_preamble_hook_no_regex_carveout_and_anchor_fallback(self):
        payload = self._sample_primetime_payload([11.6, 8.2, 5.4, 3.1, 1.9])
        segs = ppe.build_primetime_fallback_segments(payload)
        self.assertEqual(
            segs[0],
            "Books missed a +11.6% edge on Player1 Smith1 tonight — here's the full quant breakdown.",
        )
        ok, reason = ppe.verify_primetime_narration_segments(segs, payload)
        self.assertTrue(ok, msg=reason)
        self.assertIn("related video", segs[6].lower())
        self.assertNotIn("link in description", segs[6].lower())
        self.assertNotIn("link in comments", segs[6].lower())

        # Zero regex carve-out: unverified "60" in any form (60-second, 60 yards) must be rejected
        bad_60 = [segs[0].replace("full quant breakdown", "60-second math")] + segs[1:]
        ok_60, _ = ppe.verify_primetime_narration_segments(bad_60, payload)
        self.assertFalse(ok_60)
        bad_60y = [segs[0] + " 60 yards."] + segs[1:]
        ok_60y, _ = ppe.verify_primetime_narration_segments(bad_60y, payload)
        self.assertFalse(ok_60y)

        # Slow preamble rejected
        bad_pre = ["Here are the top 5 edges for Vikings versus Patriots tonight."] + segs[1:]
        ok_pre, _ = ppe.verify_primetime_narration_segments(bad_pre, payload)
        self.assertFalse(ok_pre)

        # Unclickable CTA rejected
        bad_cta = segs[:6] + ["Screenshot this Vikings versus Patriots card—link in comments below."]
        ok_cta, _ = ppe.verify_primetime_narration_segments(bad_cta, payload)
        self.assertFalse(ok_cta)

        # All <0.5% EV anchor fallback never speaks negative EV
        neg_payload = self._sample_primetime_payload([-1.2, -0.8, -0.5, -1.5, -2.0])
        neg_segs = ppe.build_primetime_fallback_segments(neg_payload)
        self.assertEqual(
            neg_segs[0],
            "58% model win rate on Player4 Smith4 tonight — here's the full quant breakdown."
            if neg_payload["singles"][3]["ev_pct"] > neg_payload["singles"][2]["ev_pct"]
            else "58% model win rate on Player3 Smith3 tonight — here's the full quant breakdown.",
        )
        self.assertNotIn("-", neg_segs[0].replace("—", ""))
        ok_neg, r_neg = ppe.verify_primetime_narration_segments(neg_segs, neg_payload)
        self.assertTrue(ok_neg, msg=r_neg)

    def test_tuesday_audit_zero_preamble_hook_and_whitelist(self):
        cal = json.loads((REPO_ROOT / "data" / "live_calibration.json").read_text(encoding="utf-8"))
        summary = {
            "graded_games": 2, "singles_record": "6-4-0", "singles_voids": 0,
            "singles_pnl": 1.65, "sgp_record": "1-1-0", "sgp_pnl": 0.45,
            "total_pnl": 2.10, "total_risked": 10.50, "roi_pct": 20.0, "brier_score": 0.214,
            "latest_week": {"week": 14, "record": "3-2-0", "pnl_units": 0.90, "roi_pct": 17.1},
        }
        segs = tac.build_audit_fallback_segments(summary, cal)
        self.assertEqual(
            segs[0],
            "3-2-0 (+0.90u) verified last week — here's the audited Tuesday ledger.",
        )
        ok, reason = tac.verify_audit_narration_segments(segs, summary, cal)
        self.assertTrue(ok, msg=reason)

        # Slow preamble rejected
        bad_pre = ["Tuesday model unit audit: Week 14 finished 3-2-0 for +0.90 units."] + segs[1:]
        ok_pre, _ = tac.verify_audit_narration_segments(bad_pre, summary, cal)
        self.assertFalse(ok_pre)

        # Unverified units rejected
        bad_num = ["3-2-0 (+99.50u) verified last week — here's the audited Tuesday ledger."] + segs[1:]
        ok_num, _ = tac.verify_audit_narration_segments(bad_num, summary, cal)
        self.assertFalse(ok_num)

        # Unclickable CTA rejected
        bad_cta = segs[:3] + ["Check the link in description for our Excel model."]
        ok_cta, _ = tac.verify_audit_narration_segments(bad_cta, summary, cal)
        self.assertFalse(ok_cta)


class TestSafeZonesSyncAndHubVideo(unittest.TestCase):
    def test_all_three_shorts_scene1_and_cta_safe_zones_and_zero_pixel_bleed(self):
        cal = json.loads((REPO_ROOT / "data" / "live_calibration.json").read_text(encoding="utf-8"))
        weather_payload = {
            "week": 14,
            "headline": "15 MPH WIND IN SEATTLE",
            "subhead": "1,184-Game Model: 15+ mph Wind Hits UNDER 62.7% (Cold Alone Doesn't)",
            "top_games": [
                {
                    "away_team": "NYG", "home_team": "SEA", "matchup": "NYG @ SEA",
                    "matchup_nicknames": "Giants @ Seahawks", "city": "Seattle", "venue": "Lumen Field",
                    "is_indoor": False, "wind_mph": 15.0, "temp_f": 55, "forecast": "Chance Light Rain",
                    "wind_adj_pts": -0.96, "total_line": 40.5,
                    "signal": "UNDER LEAN • 62.7% Hist. Under (15+ mph)",
                },
                {
                    "away_team": "BUF", "home_team": "GB", "matchup": "BUF @ GB",
                    "matchup_nicknames": "Bills @ Packers", "city": "Green Bay", "venue": "Lambeau Field",
                    "is_indoor": False, "wind_mph": 3.0, "temp_f": 34, "forecast": "Partly Cloudy",
                    "wind_adj_pts": 0.0, "total_line": 49.5,
                    "signal": "COLD MYTH TRAP • Calm Wind = 0.0 pt Penalty",
                },
                {
                    "away_team": "MIN", "home_team": "NE", "matchup": "MIN @ NE",
                    "matchup_nicknames": "Vikings @ Patriots", "city": "Foxborough", "venue": "Gillette Stadium",
                    "is_indoor": False, "wind_mph": 1.0, "temp_f": 34, "forecast": "Clear",
                    "wind_adj_pts": 0.0, "total_line": 39.5,
                    "signal": "COLD MYTH TRAP • Calm Wind = 0.0 pt Penalty",
                },
                {
                    "away_team": "DEN", "home_team": "NYJ", "matchup": "DEN @ NYJ",
                    "matchup_nicknames": "Broncos @ Jets", "city": "New York", "venue": "MetLife Stadium",
                    "is_indoor": False, "wind_mph": 1.0, "temp_f": 39, "forecast": "Partly Cloudy",
                    "wind_adj_pts": 0.0, "total_line": 42.5,
                    "signal": "CLEAN AIR • No Weather Penalty (0.0 pt)",
                },
            ],
        }
        primetime_payload = TestZeroPreambleHooksAndCTAs()._sample_primetime_payload()
        audit_payload = {
            "summary": {
                "graded_games": 2, "singles_record": "6-4-0", "singles_voids": 0,
                "singles_pnl": 1.65, "sgp_record": "1-1-0", "sgp_pnl": 0.45,
                "total_pnl": 2.10, "total_risked": 10.50, "roi_pct": 20.0, "brier_score": 0.214,
                "latest_week": {"week": 14, "record": "3-2-0", "pnl_units": 0.90, "roi_pct": 17.1},
            },
            "weights": cal["weights"],
        }

        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)

            # 1. Weather Short: Scene 1 bounds + all 4 scenes pixel safe-zone audit
            w_s1 = tmp_dir / "weather_s1.png"
            w_bounds = raus.render_weather_hook_scene(weather_payload, w_s1)
            _assert_scene1_bounds(self, w_bounds)
            w_scenes = raus.render_scenes(weather_payload, tmp_dir)
            for p in w_scenes:
                _assert_shorts_pixel_safe_zones(self, p)

            # 2. Primetime Short: Scene 1 bounds + all 7 scenes pixel safe-zone audit
            pt_s1 = tmp_dir / "pt_s1.png"
            pt_bounds = rps.render_cover_scene(primetime_payload, pt_s1)
            _assert_scene1_bounds(self, pt_bounds)
            pt_scenes = rps.render_primetime_scenes(primetime_payload, tmp_dir)
            for p in pt_scenes:
                _assert_shorts_pixel_safe_zones(self, p)

            # 3. Tuesday Audit Short: Scene 1 bounds + all 4 scenes pixel safe-zone audit
            au_s1 = tmp_dir / "au_s1.png"
            au_bounds = tac.render_audit_hook_scene(audit_payload, au_s1)
            _assert_scene1_bounds(self, au_bounds)
            au_scenes = tac.render_audit_scenes(audit_payload, tmp_dir)
            for p in au_scenes:
                _assert_shorts_pixel_safe_zones(self, p)

    def test_tts_pronunciation_and_silence_valley_sync_across_4_and_6_scenes(self):
        spoken = raus.tts_pronunciation_text("15 mph wind (-0.96 pts) and 3-2-0 (+0.90u) at 34°F.")
        self.assertIn("miles per hour", spoken)
        self.assertIn("points", spoken)
        self.assertIn("+0.90 units", spoken)
        self.assertIn("34 degrees", spoken)

        # Synthesize 6-burst WAV with 250ms silence valleys and confirm 6-scene DP midpoint sync
        rate = 24000
        burst_durs = [2.0, 2.6, 2.6, 2.8, 2.8, 2.2]
        gap = 0.25
        pcm = array("h")
        expected_ends: list[float] = []
        expected_nexts: list[float] = []
        t_cur = 0.0
        for idx, bd in enumerate(burst_durs):
            for k in range(int(round(bd * rate))):
                pcm.append(int(12000 * math.sin(2.0 * math.pi * 220.0 * k / rate)))
            t_cur += bd
            if idx < len(burst_durs) - 1:
                expected_ends.append(t_cur)
                pcm.extend([0] * int(round(gap * rate)))
                t_cur += gap
                expected_nexts.append(t_cur)
        pcm.extend([0] * int(round(0.20 * rate)))

        segs = rhv.build_hub_narration_segments()
        with tempfile.TemporaryDirectory() as tmp:
            wav_p = Path(tmp) / "hub_sync.wav"
            with wave.open(str(wav_p), "wb") as wf:
                wf.setnchannels(1)
                wf.setsampwidth(2)
                wf.setframerate(rate)
                wf.writeframes(pcm.tobytes())
            durs = raus.compute_n_scene_durations(segs, wav_p, n_scenes=6)
        self.assertEqual(len(durs), 6)
        cum = 0.0
        for i in range(5):
            cum += durs[i]
            self.assertGreaterEqual(cum, expected_ends[i] + 0.05)
            self.assertLessEqual(cum, expected_nexts[i] + 0.02)

    def test_hub_video_key_priority_whitelist_and_dry_run_render(self):
        # 1. Key resolution priority: HUB_VIDEO_GEMINI_API_KEY > GEMINI_API_KEY > none
        with patch.dict(os.environ, {"HUB_VIDEO_GEMINI_API_KEY": "local_override_val", "GEMINI_API_KEY": "free_val"}, clear=True):
            k, src = rhv.resolve_hub_tts_key()
            self.assertEqual((k, src), ("local_override_val", "HUB_VIDEO_GEMINI_API_KEY"))
        with patch.dict(os.environ, {"GEMINI_API_KEY": "free_val"}, clear=True):
            k, src = rhv.resolve_hub_tts_key()
            self.assertEqual((k, src), ("free_val", "GEMINI_API_KEY"))
        with patch.dict(os.environ, {}, clear=True):
            k, src = rhv.resolve_hub_tts_key()
            self.assertEqual((k, src), ("", "none"))

        # 2. Narration numeric whitelist integrity
        segs = rhv.build_hub_narration_segments()
        ok, reason = rhv.verify_hub_narration_segments(segs)
        self.assertTrue(ok, msg=reason)
        bad_hub = [segs[0] + " 777% guaranteed."] + segs[1:]
        ok_bad, _ = rhv.verify_hub_narration_segments(bad_hub)
        self.assertFalse(ok_bad)

        # 3. Offline dry-run 1920x1080 render using real preview PNGs (0 API calls)
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            out_mp4 = tmp_dir / "hub_video_nfl_quant_explainer.mp4"
            out_md = tmp_dir / "hub_video_upload_metadata.md"
            res = rhv.run_hub_video_pipeline(
                assets_dir=REPO_ROOT / "assets",
                scenes_dir=tmp_dir / "scenes",
                out_mp4=out_mp4,
                out_metadata=out_md,
                dry_run_video=True,
                use_chrome=False,
            )
            self.assertEqual(res["renderer"], "pillow")
            self.assertFalse(res["has_tts"])
            self.assertEqual(len(res["scene_paths"]), 6)
            for p in res["scene_paths"]:
                with Image.open(p) as im:
                    self.assertEqual(im.size, (1920, 1080))
            self.assertTrue(out_mp4.exists() and out_mp4.stat().st_size > 10_000)
            self.assertGreaterEqual(res["total_duration"], 55.0)
            self.assertLessEqual(res["total_duration"], 60.0)

            md_txt = out_md.read_text(encoding="utf-8")
            self.assertIn(rhv.HUB_VIDEO_TITLE, md_txt)
            self.assertIn(rhv.ACTOR2_HUB_URL, md_txt)
            self.assertIn(rhv.ACTOR1_HUB_URL, md_txt)
            self.assertIn(rhv.GITHUB_LEDGER_URL, md_txt)
            self.assertIn("Pinned Comment Copy", md_txt)
            # Every YouTube chapter must be >= 10.0s
            self.assertGreaterEqual(len(res["chapters"]), 3)
            for st_sec, _title, ch_dur in res["chapters"]:
                self.assertGreaterEqual(ch_dur, 10.0, f"Chapter at {st_sec}s shorter than 10s: {ch_dur}s")

    def test_hub_guided_cuts_reuse_audio_chapters_and_opt_in_youtube_upload(self):
        # 1. Valid >=10s chapter grouping & short-chapter merge guard
        synced_durs = [7.07, 11.05, 10.12, 11.68, 6.52, 8.357]
        ch = rhv.build_valid_youtube_chapters(synced_durs)
        self.assertEqual([c[0] for c in ch], [0, 18, 28, 40])
        for _, _, dur in ch:
            self.assertGreaterEqual(dur, 10.0)

        short_ch = rhv.build_valid_youtube_chapters([4.0, 4.0, 5.0, 12.0, 6.0, 6.0])
        for _, _, dur in short_ch:
            self.assertGreaterEqual(dur, 10.0)

        # 2. Guided valley snapping + in-place MP4/WAV reuse_audio (0 TTS calls)
        rate = 24000
        burst_durs = [2.0, 2.2, 2.2, 2.4, 2.0, 2.2]
        gap = 0.25
        pcm = array("h")
        val_mids: list[float] = []
        t_cur = 0.0
        for idx, bd in enumerate(burst_durs):
            for k in range(int(round(bd * rate))):
                pcm.append(int(12000 * math.sin(2.0 * math.pi * 220.0 * k / rate)))
            t_cur += bd
            if idx < len(burst_durs) - 1:
                val_mids.append(round(t_cur + gap / 2.0, 3))
                pcm.extend([0] * int(round(gap * rate)))
                t_cur += gap
        pcm.extend([0] * int(round(0.20 * rate)))

        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            src_wav = tmp_dir / "src.wav"
            with wave.open(str(src_wav), "wb") as wf:
                wf.setnchannels(1)
                wf.setsampwidth(2)
                wf.setframerate(rate)
                wf.writeframes(pcm.tobytes())

            targets = [round(m + 0.08, 2) for m in val_mids]
            guided = rhv.compute_guided_scene_durations(src_wav, targets, n_scenes=6)
            self.assertEqual(len(guided), 6)
            cum = 0.0
            for i, expected_mid in enumerate(val_mids):
                cum = round(cum + guided[i], 3)
                self.assertAlmostEqual(cum, expected_mid, delta=0.03)

            # Reuse WAV -> MP4, then reuse that MP4 in-place -> same MP4
            out_mp4 = tmp_dir / "hub.mp4"
            out_md = tmp_dir / "hub_meta.md"
            r1 = rhv.run_hub_video_pipeline(
                assets_dir=REPO_ROOT / "assets",
                scenes_dir=tmp_dir / "scenes",
                out_mp4=out_mp4,
                out_metadata=out_md,
                use_chrome=False,
                reuse_audio=src_wav,
                cut_targets=targets,
            )
            self.assertTrue(r1["has_tts"])
            self.assertTrue(out_mp4.exists() and out_mp4.stat().st_size > 10_000)

            r2 = rhv.run_hub_video_pipeline(
                assets_dir=REPO_ROOT / "assets",
                scenes_dir=tmp_dir / "scenes",
                out_mp4=out_mp4,
                out_metadata=out_md,
                use_chrome=False,
                reuse_audio=out_mp4,  # In-place MP4 audio reuse must not clobber input
                cut_targets=targets,
            )
            self.assertTrue(r2["has_tts"])
            self.assertTrue(out_mp4.exists() and out_mp4.stat().st_size > 10_000)

            # 3. Parse metadata + mocked opt-in YouTube upload
            meta = rhv.parse_hub_metadata_for_upload(out_md)
            self.assertEqual(meta["title"], rhv.HUB_VIDEO_TITLE)
            self.assertEqual(meta["category_id"], "17")
            self.assertIn(rhv.ACTOR2_HUB_URL, meta["description"].splitlines()[0])
            self.assertIn(rhv.ACTOR1_HUB_URL, meta["description"].splitlines()[1])
            self.assertGreaterEqual(len(meta["tags"]), 5)

            # Skips cleanly when YOUTUBE_* env vars are absent
            with patch.dict(os.environ, {}, clear=True):
                self.assertIsNone(rhv.upload_hub_video_youtube(out_mp4, out_md, privacy="public"))

            # Mocked OAuth + resumable upload + playlist routing
            captured_bodies: list[dict] = []

            class _FakeResp:
                def __init__(self, payload: dict, headers: dict | None = None):
                    self._raw = json.dumps(payload).encode("utf-8")
                    self.headers = headers or {}

                def read(self) -> bytes:
                    return self._raw

                def __enter__(self):
                    return self

                def __exit__(self, *args):
                    return False

            def _fake_urlopen(req, timeout=30):
                url = req.full_url
                if "oauth2.googleapis.com/token" in url:
                    return _FakeResp({"access_token": "tok_test"})
                if "uploadType=resumable" in url:
                    captured_bodies.append(json.loads(req.data.decode("utf-8")))
                    return _FakeResp({}, headers={"Location": "https://upload.example.invalid/session1"})
                if "upload.example.invalid/session1" in url:
                    return _FakeResp({"id": "hubVid123"})
                raise AssertionError(f"Unexpected URL: {url}")

            with patch.dict(
                os.environ,
                {"YOUTUBE_CLIENT_ID": "cid", "YOUTUBE_CLIENT_SECRET": "csec", "YOUTUBE_REFRESH_TOKEN": "rtok"},
                clear=True,
            ), patch("render_hub_video.urllib.request.urlopen", side_effect=_fake_urlopen), patch(
                "render_hub_video.ensure_playlist_and_add_video"
            ) as mock_pl:
                vid = rhv.upload_hub_video_youtube(out_mp4, out_md, privacy="unlisted")
            self.assertEqual(vid, "hubVid123")
            self.assertEqual(len(captured_bodies), 1)
            self.assertEqual(captured_bodies[0]["snippet"]["categoryId"], "17")
            self.assertEqual(captured_bodies[0]["status"]["privacyStatus"], "unlisted")
            self.assertFalse(captured_bodies[0]["status"]["selfDeclaredMadeForKids"])
            self.assertTrue(captured_bodies[0]["status"]["containsSyntheticMedia"])
            mock_pl.assert_called_once()

    def test_workflows_never_reference_local_hub_override_or_personal_email(self):
        import re
        wf_dir = REPO_ROOT / ".github" / "workflows"
        wf_files = list(wf_dir.glob("*.yml"))
        self.assertGreaterEqual(len(wf_files), 2)
        for wf in wf_files:
            txt = wf.read_text(encoding="utf-8")
            self.assertNotIn("HUB_VIDEO_GEMINI_API_KEY", txt, f"Paid override key leaked into {wf.name}")
            self.assertNotIn("render_hub_video.py", txt, f"Hub video script should never be wired into {wf.name}")
            self.assertNotIn("--upload-youtube", txt, f"Opt-in upload flag should never be wired into {wf.name}")
            for email in re.findall(r"[\w.+-]+@[\w.-]+\.\w+", txt):
                self.assertIn(
                    "dominictheanalyst",
                    email.lower(),
                    f"Non-brand email '{email}' leaked into {wf.name}",
                )


if __name__ == "__main__":
    unittest.main()
