from __future__ import annotations

import os
import tempfile
import unittest

from kiddoscout_pipeline.http import FetchError, Fetcher, fetch, parse_robots, robots_allows

WHITELIST_ROBOTS = """
User-agent: *
Allow: /core/*.css$
Disallow: /admin/

User-agent: *
Disallow: /
User-agent: Googlebot
User-agent: Bingbot
"""

QUERY_ROBOTS = """
User-agent: *
Allow: /

User-agent: GPTBot
Disallow: /

User-agent: *
Disallow: /wp-admin/
Disallow: /*?*
Allow: /wp-admin/admin-ajax.php
Crawl-delay: 10
"""


class RobotsTests(unittest.TestCase):
    def test_trailing_wildcard_group_is_merged(self):
        rules, _ = parse_robots(WHITELIST_ROBOTS)
        self.assertFalse(robots_allows(rules, "/events/upcoming"))
        self.assertTrue(robots_allows(rules, "/core/site.css"))

    def test_query_rule_and_longest_match(self):
        rules, delay = parse_robots(QUERY_ROBOTS)
        self.assertEqual(delay, 10)
        self.assertTrue(robots_allows(rules, "/wp-json/wp/v2/event"))
        self.assertFalse(robots_allows(rules, "/wp-json/wp/v2/event?per_page=50"))
        self.assertTrue(robots_allows(rules, "/wp-admin/admin-ajax.php"))
        self.assertFalse(robots_allows(rules, "/wp-admin/x"))

    def test_named_group_wins(self):
        rules, _ = parse_robots("User-agent: *\nDisallow: /\n\nUser-agent: KiddoScoutDataBot\nAllow: /\n")
        self.assertTrue(robots_allows(rules, "/anything"))

    def test_empty_disallow_allows_all(self):
        rules, _ = parse_robots("User-agent: *\nDisallow:\n")
        self.assertTrue(robots_allows(rules, "/x"))


class FetcherTests(unittest.TestCase):
    def test_fixture_mode(self):
        with tempfile.TemporaryDirectory() as d:
            with open(os.path.join(d, "a.txt"), "wb") as f:
                f.write(b"hello")
            fx = Fetcher(fixture_dir=d)
            self.assertEqual(fx.get("https://example.org/x", "a.txt"), b"hello")
            with self.assertRaises(FetchError):
                fx.get("https://example.org/x", "missing.txt")
            with self.assertRaises(FetchError):
                fx.get("https://example.org/x")

    def test_offline_mode(self):
        with self.assertRaises(FetchError):
            Fetcher(no_network=True).get("https://example.org/")

    def test_file_url(self):
        with tempfile.NamedTemporaryFile(delete=False) as f:
            f.write(b"data")
        try:
            self.assertEqual(fetch("file://" + f.name), b"data")
        finally:
            os.unlink(f.name)


if __name__ == "__main__":
    unittest.main()
