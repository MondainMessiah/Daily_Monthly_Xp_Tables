import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import scrape_xp_tab9 as tracker


class TrackerUtilityTests(unittest.TestCase):
    def test_low_level_character_is_resolved_by_direct_lookup(self):
        class FakeResponse:
            def __init__(self, payload):
                self.payload = payload

            def raise_for_status(self):
                pass

            def json(self):
                return self.payload

        class FakeSession:
            def __init__(self):
                self.calls = []

            def get(self, url, timeout):
                self.calls.append(url)
                if "/highscores/" in url:
                    return FakeResponse({"highscores": {"highscore_list": []}})
                return FakeResponse({
                    "character": {
                        "character": {
                            "name": "Zanron The Monk",
                            "experience": 123456,
                        }
                    }
                })

        session = FakeSession()
        result = tracker.fetch_via_tibiadata_highscores(["Zanron The Monk"], session)
        self.assertEqual(result, {"Zanron The Monk": 123456})
        self.assertTrue(any("/v5/character/Zanron%20The%20Monk" in url for url in session.calls))

    def test_parse_xp_value_handles_sign_and_commas(self):
        self.assertEqual(tracker.parse_xp_value("+1,234"), 1234)
        self.assertEqual(tracker.parse_xp_value("-9,876"), -9876)
        self.assertEqual(tracker.parse_xp_value("0"), 0)

    def test_bar_is_bounded(self):
        self.assertEqual(tracker.make_bar(0, 100), "⬛" * 10)
        self.assertEqual(tracker.make_bar(100, 100), "🟩" * 10)
        self.assertEqual(tracker.make_bar(200, 100), "🟩" * 10)
        self.assertEqual(tracker.make_bar(-1, 100), "⬛" * 10)

    def test_load_missing_file_uses_fallback(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "missing.json"
            self.assertEqual(tracker.load_json(path, {"seed": 1}), {"seed": 1})

    def test_malformed_json_fails_closed(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "broken.json"
            path.write_text("{not-json", encoding="utf-8")
            with self.assertRaises(RuntimeError):
                tracker.load_json(path, {})

    def test_atomic_json_round_trip(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "state.json"
            expected = {"alpha": 123, "beta": ["x", "y"]}
            tracker.save_json(path, expected)
            self.assertEqual(tracker.load_json(path), expected)

    def test_streak_transition_and_crown(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            original = tracker.STREAKS_PATH
            tracker.STREAKS_PATH = Path(temp_dir) / "streaks.json"
            try:
                tracker.save_json(
                    tracker.STREAKS_PATH,
                    {
                        "daily": {"last_winner": "A", "count": 2},
                        "weekly": {},
                        "monthly": {},
                        "reigning_king": "A",
                    },
                )
                state, count, broken, king, current_king = tracker.update_period_streak("daily", "A")
                self.assertEqual(count, 3)
                self.assertEqual(broken, "")
                self.assertIn("EXTENDS HIS REIGN", king)
                self.assertEqual(current_king, "A")
                self.assertEqual(state["daily"]["count"], 3)
            finally:
                tracker.STREAKS_PATH = original

    def test_daily_date_uses_previous_local_calendar_day(self):
        now = datetime(2026, 12, 28, 9, 5, tzinfo=ZoneInfo("Europe/London"))
        dates = tracker.get_dates(now)
        self.assertEqual(dates["yesterday_iso"], "2026-12-27")
        self.assertEqual(dates["yesterday_display"], "27-12-26")


if __name__ == "__main__":
    unittest.main()
