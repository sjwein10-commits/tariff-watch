"""Offline tests for pipeline.py's filtering steps. No network, database or API calls:
the db and analyze modules are replaced with stubs before pipeline is imported.
Run: venv/bin/python -m unittest -v"""
import sys
import types
import unittest
from unittest import mock

# Stub the modules that would open a Supabase or Anthropic client
fake_db = types.ModuleType("db")
fake_db.supabase = mock.MagicMock()
fake_analyze = types.ModuleType("analyze")
fake_analyze.analyze_event = mock.MagicMock()
fake_analyze.find_duplicates = mock.MagicMock()
fake_analyze.find_irrelevant = mock.MagicMock()
sys.modules["db"] = fake_db
sys.modules["analyze"] = fake_analyze

import pipeline  # noqa: E402


def news(title, url=None):
    return {"title": title, "source_type": "news", "source_url": url or title}


def set_recent(titles):
    query = fake_db.supabase.table.return_value.select.return_value.eq.return_value.gte.return_value
    query.execute.return_value.data = [{"title": t} for t in titles]


class DropSameStoryTest(unittest.TestCase):
    def setUp(self):
        set_recent(["China, US trading partners hit back at Trump’s new tariff plans"])
        self.repeat = news("China and other US trading partners hit back at Trump's new tariff plans")
        self.fresh = news("Brazil weighs rare earth export curbs over Trump tariffs")
        self.notice = {"title": "Certain Aluminum Foil From Oman", "source_type": "federal_register", "source_url": "fr"}

    def test_headline_repeats_skip_the_claude_check(self):
        pipeline.find_duplicates = mock.MagicMock(return_value=set())
        kept = pipeline.drop_same_story([self.repeat, self.fresh, self.notice])
        self.assertEqual(kept, [self.fresh, self.notice])
        # Claude only sees what the free check didn't already catch
        self.assertEqual(pipeline.find_duplicates.call_args[0][0], [self.fresh["title"]])

    def test_claude_duplicates_are_dropped_too(self):
        pipeline.find_duplicates = mock.MagicMock(return_value={0})
        self.assertEqual(pipeline.drop_same_story([self.repeat, self.fresh, self.notice]), [self.notice])

    def test_headline_repeats_dropped_even_if_claude_fails(self):
        pipeline.find_duplicates = mock.MagicMock(side_effect=RuntimeError("API down"))
        self.assertEqual(pipeline.drop_same_story([self.repeat, self.fresh]), [self.fresh])

    def test_no_claude_call_when_nothing_is_left(self):
        pipeline.find_duplicates = mock.MagicMock()
        self.assertEqual(pipeline.drop_same_story([self.repeat]), [])
        pipeline.find_duplicates.assert_not_called()


class DropKnownUrlsTest(unittest.TestCase):
    def test_drops_saved_and_repeated_urls(self):
        a = news("Story A", "https://outlet.com/a")
        a_again = news("Story A, via NewsAPI", "https://outlet.com/a")
        saved = news("Old story", "https://outlet.com/old")
        b = news("Story B", "https://outlet.com/b")
        kept = pipeline.drop_known_urls([a, saved, a_again, b], {"https://outlet.com/old"})
        self.assertEqual(kept, [a, b])

    def test_does_not_modify_existing_urls(self):
        existing = {"x"}
        pipeline.drop_known_urls([news("Story", "y")], existing)
        self.assertEqual(existing, {"x"})


if __name__ == "__main__":
    unittest.main()
