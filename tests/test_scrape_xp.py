import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import scrape_xp_tab9 as tracker


class TrackerUtilityTests(unittest.TestCase):
    def test_low_level_character_is_found_beyond_page_30(self):
        class FakeResponse:
            def __init__(self, payload):
                self.payload = payload

            def raise_for_status(self):
                pass

            def json(self):
                return self.payload

        class FakeSession:
            def __init__(self):
                self.pages_requested = []

            def get(self, url, timeout):
                page = int(url.rsplit("/", 1)[1])
                self.pages_requested.append(page)
                entries = (
                    [{"name": "Zanron The Monk", "value": "123456"}]
                    if page == 31 else []
                )
                return FakeResponse({
                    "highscores": {
                        "highscore_page": {"total_pages": 31},
                        "highscore_list": entries,
                    }
                })

        session = FakeSession()
        result = tracker.fetch_via_tibiadata_highscores(["Zanron The Monk"], session)
        self.assertEqual(result, {"Zanron The Monk": 123456})
        self.assertEqual(session.pages_requested, list(range(1, 32)))

    def test_missing_established_characters_are_detected(self):
        established = {
            "Jay The Pally": 25_000_000_000,
            "Hex Good": 16_000_000_000,
            "Ilumine": 11_000_000_000,
        }
        latest = {
            "Jay The Pally": 25_100_000_000,
            "Ilumine": 11_100_000_000,
        }
        current_names = {name.casefold() for name in latest}
        missing = [name for name in established if name.casefold() not in current_names]
        self.assertEqual(missing, ["Hex Good"])

    def test_new_unbaselined_character_does_not_block_completeness(self):
        established = {"Jay The Pally": 25_000_000_000}
        latest = {"Jay The Pally": 25_100_000_000}
        current_names = {name.casefold() for name in latest}
        missing = [name for name in established if name.casefold() not in current_names]
        self.assertEqual(missing, [])

    def test_highscore_fetch_fails_when_total_pages_is_missing(self):
        class FakeResponse:
            def raise_for_status(self):
                pass

            def json(self):
                return {"highscores": {"highscore_list": []}}

        class FakeSession:
            def get(self, url, timeout):
                return FakeResponse()

        with self.assertRaisesRegex(RuntimeError, "total_pages"):
            tracker.fetch_via_tibiadata_highscores(["Zanron The Monk"], FakeSession())

    def test_unavailable_characters_are_excluded_from_period_rankings(self):
        configured = ["Ilumine", "Jay The Pally", "Zanron The Monk"]
        latest_highscores = {"Ilumine": 4_000_000_000, "Jay The Pally": 5_000_000_000}
        self.assertEqual(
            tracker.get_available_characters(configured, latest_highscores),
            ["Ilumine", "Jay The Pally"],
        )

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
