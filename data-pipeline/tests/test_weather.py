from __future__ import annotations

import json
import unittest

from kiddoscout_pipeline.http import Fetcher
from kiddoscout_pipeline.weather import condition_for, fetch_forecast, merge_periods

try:
    from .helpers import FIXTURES, read_fixture
except ImportError:  # run via `unittest discover -s tests`
    from helpers import FIXTURES, read_fixture


class WeatherTests(unittest.TestCase):
    def test_conditions(self):
        self.assertEqual(condition_for("Chance Showers And Thunderstorms"), "thunderstorm")
        self.assertEqual(condition_for("Mostly Sunny"), "partlyCloudy")
        self.assertEqual(condition_for("Sunny"), "clear")
        self.assertEqual(condition_for("Areas Of Fog"), "fog")
        self.assertEqual(condition_for("Light Rain Likely"), "rain")
        self.assertEqual(condition_for("Cloudy"), "cloudy")
        self.assertEqual(condition_for("???"), "unknown")

    def test_merge_day_night(self):
        periods = [
            {"startTime": "2026-12-21T06:00:00-06:00", "isDaytime": True, "temperature": 64, "temperatureUnit": "F",
             "probabilityOfPrecipitation": {"value": 20}, "shortForecast": "Partly Sunny"},
            {"startTime": "2026-12-21T18:00:00-06:00", "isDaytime": False, "temperature": 41, "temperatureUnit": "F",
             "probabilityOfPrecipitation": {"value": 60}, "shortForecast": "Rain Likely"},
            {"startTime": "2026-12-22T18:00:00-06:00", "isDaytime": False, "temperature": 5, "temperatureUnit": "C",
             "probabilityOfPrecipitation": {"value": None}, "shortForecast": "Clear"},
        ]
        days = merge_periods(periods)
        self.assertEqual(len(days), 2)
        self.assertEqual((days[0].highF, days[0].lowF, days[0].precipChance), (64, 41, 60))
        self.assertEqual(days[0].condition, "partlyCloudy")
        self.assertEqual(days[1].highF, 41)
        self.assertEqual(days[1].lowF, 41)

    def test_fixture(self):
        days = fetch_forecast(30.44, -97.62, Fetcher(fixture_dir=FIXTURES),
                              {"points": "nws-points.json", "forecast": "nws-forecast.json"})
        self.assertGreaterEqual(len(days), 6)
        self.assertLessEqual(len(days), 7)
        for d in days:
            self.assertGreaterEqual(d.highF, d.lowF)
            json.dumps(d.to_json())


if __name__ == "__main__":
    unittest.main()
