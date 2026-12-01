import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

from acppool import limits
from acppool.limits import Limit

# a supervisor's ratelimits.json as Claude's adapter fills it today: the share only inside unifiedWindows
REPORTED = {"seven_day": {"status": "allowed", "resetsAt": 1796385600, "rateLimitType": "seven_day",
                          "unifiedWindows": {"seven_day": {"utilization": 0.2, "resetsAt": 1796385600, "status": "allowed"},
                                             "five_hour": {"utilization": 0.55, "resetsAt": 1795900000, "status": "allowed_warning"}},
                          "at": "2026-11-28T23:35:15+01:00"}}
AT = 1795905315.0  # 2026-11-28T23:35:15+01:00

FAKE_CODEX = """
import json, sys
for line in sys.stdin:
    m = json.loads(line)
    if m.get("id") == 1:
        print(json.dumps({"id": 1, "result": {}}), flush=True)
    elif m.get("id") == 2:
        print(json.dumps({"method": "noise"}), flush=True)
        print(json.dumps({"id": 2, "result": {"rateLimits": {
            "primary": {"usedPercent": 12, "windowDurationMins": 300, "resetsAt": 1795900000},
            "secondary": {"usedPercent": 40, "windowDurationMins": 10080, "resetsAt": 1796385600000}}}}), flush=True)
"""


class Limits(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())

    def write(self, name: str, data, mtime: float = 1000.0) -> Path:
        p = self.dir / name
        p.write_text(data if isinstance(data, str) else json.dumps(data))
        os.utime(p, (mtime, mtime))
        return p

    def test_the_agents_report_is_read_from_its_unified_windows(self):
        got = limits.agents(self.write("rates.json", REPORTED))
        self.assertEqual(got["seven_day"], Limit("seven_day", 20.0, 1796385600, AT, "agents", "allowed"))
        self.assertEqual(got["five_hour"], Limit("five_hour", 55.0, 1795900000, AT, "agents", "allowed_warning"))

    def test_an_older_report_with_its_share_at_the_top_is_read_too(self):
        got = limits.agents(self.write("rates.json", {"five_hour": {"utilization": 0.42, "resetsAt": 1795900000000,
                                                                     "rateLimitType": "five_hour", "status": "allowed"}}))
        self.assertEqual(got["five_hour"], Limit("five_hour", 42.0, 1795900000, 1000.0, "agents", "allowed"))

    def test_a_report_without_a_share_gives_no_window(self):
        got = limits.agents(self.write("rates.json", {"seven_day": {"status": "allowed", "resetsAt": 5, "rateLimitType": "seven_day"},
                                                      "x": "junk", "y": {"unifiedWindows": {"w": "junk", "v": {"utilization": True}}}}))
        self.assertEqual(got, {})

    def test_the_status_line_takes_seconds_or_iso_times(self):
        got = limits.statusline(self.write("line.json", {"rate_limits": {
            "seven_day": {"used_percentage": 26, "resets_at": 1796385600},
            "five_hour": {"used_percentage": 3.5, "resets_at": "2026-11-29T05:00:00Z"},
            "spend_limit": {"resets_at": 1}}}, 2000.0))
        self.assertEqual(got, {"seven_day": Limit("seven_day", 26, 1796385600, 2000.0, "statusline"),
                               "five_hour": Limit("five_hour", 3.5, 1795928400, 2000.0, "statusline")})

    def test_a_missing_or_broken_source_gives_nothing(self):
        for p in (self.dir / "none.json", self.write("bad.json", "{oops"), self.write("list.json", [1]),
                  self.write("odd.json", {"rate_limits": [1]})):
            self.assertEqual(limits.agents(p), {})
            self.assertEqual(limits.statusline(p), {})

    def test_codex_windows_are_named_as_claudes(self):
        got = limits.from_codex({"primary": {"usedPercent": 12, "windowDurationMins": 300, "resetsAt": 7},
                                 "secondary": {"usedPercent": 1, "windowDurationMins": 60}, "tertiary": {}}, 50.0)
        self.assertEqual(got, {"five_hour": Limit("five_hour", 12, 7, 50.0, "codex"), "60m": Limit("60m", 1, 0, 50.0, "codex")})

    def test_codex_is_asked_through_its_app_server(self):
        script = self.write("codex.py", FAKE_CODEX)
        got = limits.codex([sys.executable, "-I", str(script)], timeout=10)
        self.assertEqual({k: (v.pct, v.resets) for k, v in got.items()},
                         {"five_hour": (12, 1795900000), "seven_day": (40, 1796385600)})

    def test_codex_that_does_not_answer_gives_nothing(self):
        silent = self.write("silent.py", "import sys, time\nsys.stdin.read()\n")
        self.assertEqual(limits.codex([sys.executable, "-I", str(silent)], timeout=0.5), {})
        self.assertEqual(limits.codex([str(self.dir / "no-such-codex")]), {})

    def test_grok_reports_one_weekly_window(self):
        got = limits.from_grok({"status": "ok", "plan": "Premium", "period": "weekly", "usedPercent": 2.751,
                                "resetsAt": "2026-12-08T16:20:40Z"}, 50.0)
        self.assertEqual(got, {"seven_day": Limit("seven_day", 2.8, 1796746840, 50.0, "grok")})
        self.assertEqual(limits.from_grok({"status": "ok", "period": "weekly", "usedPercent": 0, "resetsAt": 7}, 1),
                         {"seven_day": Limit("seven_day", 0.0, 7, 1.0, "grok")})
        for report in ({"status": "error", "period": "weekly", "usedPercent": 1},
                       {"status": "ok", "period": "daily", "usedPercent": 1},
                       {"status": "ok", "period": "weekly", "usedPercent": True},
                       {"usedPercent": 1}):
            self.assertEqual(limits.from_grok(report, 1), {})

    def test_grok_is_asked_through_its_cli(self):
        script = self.write("grok.py", 'print(\'{"status": "ok", "period": "weekly", "usedPercent": 4, "resetsAt": 1796385600}\')')
        got = limits.grok([sys.executable, "-I", str(script)], timeout=10)
        self.assertEqual({k: (v.pct, v.resets) for k, v in got.items()}, {"seven_day": (4.0, 1796385600)})
        self.assertEqual(limits.grok([str(self.dir / "no-such-grok")]), {})
        self.assertEqual(limits.grok([sys.executable, "-I", "-c", "import sys; sys.exit(1)"]), {})

    def test_current_takes_each_windows_latest_and_drops_one_that_reset(self):
        line = {"seven_day": Limit("seven_day", 26, 900, 300.0, "statusline"),
                "five_hour": Limit("five_hour", 9, 400, 300.0, "statusline")}
        agents = {"seven_day": Limit("seven_day", 20, 900, 200.0, "agents"),
                  "seven_day_opus": Limit("seven_day_opus", 5, 900, 100.0, "agents")}
        got = limits.current(line, agents, now=500)
        self.assertEqual(got, {"seven_day": line["seven_day"], "seven_day_opus": agents["seven_day_opus"]})
        self.assertEqual(limits.current(agents, line, now=500), got)


class Forecast(unittest.TestCase):
    R = 1_000_000  # a five-hour window's reset; it started at R - 5 h

    def test_the_windows_pace_projects_from_zero_at_its_start(self):
        now = self.R - 2.5 * 3600  # halfway, at 50%: 20 %/h reaches 100% right at the reset
        f = limits.forecast("five_hour", 50, self.R, [], now)
        self.assertEqual(f["window"], {"rate": 20.0, "atReset": 100.0, "full": self.R})
        self.assertEqual((f["start"], f["resets"], f["now"], f["points"]), (self.R - 5 * 3600, self.R, int(now), []))
        self.assertNotIn("day", f)
        self.assertEqual(limits.forecast("five_hour", 20, self.R, [], now)["window"],
                         {"rate": 8.0, "atReset": 40.0, "full": None})

    def test_the_last_hours_pace_needs_three_hours_of_samples(self):
        now, start = self.R - 3600, self.R - 5 * 3600
        hist = [{"t": start + 100, "five_hour": [10, self.R]}, {"t": int(now) - 600, "five_hour": [30, self.R]}]
        f = limits.forecast("five_hour", 40, self.R, hist, now)
        self.assertEqual(f["day"]["rate"], round(30 / ((now - start - 100) / 3600), 2))
        self.assertEqual(f["points"], [[start + 100, 10], [int(now) - 600, 30]])
        self.assertNotIn("day", limits.forecast("five_hour", 40, self.R, hist[1:], now))

    def test_a_reset_that_drifts_keeps_its_samples_and_a_past_window_is_left_out(self):
        now = self.R - 3600
        hist = [{"t": self.R - 7 * 3600, "five_hour": [80, self.R - 5 * 3600]},  # the window before
                {"t": self.R - 4 * 3600, "five_hour": [5, self.R - 600]},  # Codex: the same window, its reset drifting
                {"t": self.R - 2 * 3600, "five_hour": [9, self.R - 300]},
                {"t": self.R - 2 * 3600, "seven_day": [1, 5]}]
        f = limits.forecast("five_hour", 12, self.R, hist, now)
        self.assertEqual(f["points"], [[self.R - 4 * 3600, 5], [self.R - 2 * 3600, 9]])
        self.assertEqual(f["day"]["rate"], round(7 / 3, 2))

    def test_no_forecast_without_a_known_window_or_reset(self):
        self.assertEqual(limits.forecast("spend_limit", 5, self.R, [], 0), {})
        self.assertEqual(limits.forecast("five_hour", 5, 0, [], 0), {})
        self.assertEqual(limits.forecast("five_hour", None, self.R, [], 0), {})
        self.assertEqual(limits.hours("90m"), 1.5)
        self.assertEqual(limits.forecast("five_hour", 100, self.R, [], self.R - 3600)["window"]["full"], self.R - 3600)

    def test_a_row_is_kept_when_a_share_or_a_window_moves_or_an_hour_passed(self):
        a = limits.row({"five_hour": Limit("five_hour", 5, 10_000, 1000.5, "codex")})
        self.assertEqual(a, {"t": 1000, "five_hour": [5, 10_000]})
        self.assertTrue(limits.keep(a, None))
        self.assertFalse(limits.keep({}, a))
        self.assertFalse(limits.keep({**a, "five_hour": [5, 10_300]}, a))  # the same at a later time: no row
        self.assertFalse(limits.keep({**a, "t": 1300, "five_hour": [5, 10_300]}, a))  # its reset drifted
        self.assertTrue(limits.keep({**a, "t": 1300, "five_hour": [6, 10_300]}, a))
        self.assertTrue(limits.keep({**a, "t": 1300, "five_hour": [5, 30_000]}, a))  # a new window
        self.assertTrue(limits.keep({**a, "t": 1300, "seven_day": [1, 5]}, a))
        self.assertTrue(limits.keep({**a, "t": 1000 + 3600}, a))
        self.assertEqual(limits.row({}), {})


if __name__ == "__main__":
    unittest.main()
