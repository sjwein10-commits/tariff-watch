"""Offline tests for measures.py. No network, database or API calls.
Run: venv/bin/python -m unittest -v"""
import unittest

from measures import (ROUTINE_FILING, candidate_measures, recompute_measure, slugify, verify_authority,
                      verify_deadline, verify_quote, verify_rate)

SOURCE = ("President Trump pledged to raise tariffs on Canadian cars, trucks and auto parts to 50% starting "
          "January 1, 2027, under Section 232. Ford said Canada\u2019s response would be \u201cdollar for dollar.\u201d")


class VerifyQuoteTest(unittest.TestCase):
    def test_exact_quote_passes(self):
        self.assertTrue(verify_quote("raise tariffs on Canadian cars, trucks and auto parts to 50%", SOURCE))

    def test_spacing_and_curly_quotes_ignored(self):
        self.assertTrue(verify_quote("Canada's   response would be \"dollar for dollar.\"", SOURCE))

    def test_paraphrase_fails(self):
        self.assertFalse(verify_quote("Trump will put a 50% tariff on Canadian autos", SOURCE))

    def test_too_short_fails(self):
        self.assertFalse(verify_quote("50%", SOURCE))


class VerifyRateTest(unittest.TestCase):
    QUOTE = "raise tariffs on Canadian cars, trucks and auto parts to 50%"

    def test_stated_rate_passes(self):
        self.assertTrue(verify_rate("50%", self.QUOTE, SOURCE))

    def test_rate_not_in_quote_fails(self):
        self.assertFalse(verify_rate("25%", self.QUOTE, SOURCE))

    def test_rate_change_needs_both_numbers(self):
        self.assertFalse(verify_rate("25% -> 50%", self.QUOTE, SOURCE))

    def test_rate_without_digits_fails(self):
        self.assertFalse(verify_rate("Not stated", self.QUOTE, SOURCE))

    def test_made_up_quote_fails(self):
        self.assertFalse(verify_rate("50%", "a 50% tariff on everything", SOURCE))


class VerifyDeadlineTest(unittest.TestCase):
    QUOTE = "to 50% starting January 1, 2027"

    def test_stated_date_passes(self):
        self.assertTrue(verify_deadline("2027-01-01", self.QUOTE, SOURCE))

    def test_wrong_month_fails(self):
        self.assertFalse(verify_deadline("2027-02-01", self.QUOTE, SOURCE))

    def test_wrong_day_fails(self):
        self.assertFalse(verify_deadline("2027-01-15", self.QUOTE, SOURCE))

    def test_spelled_out_day_passes(self):
        src = "On January First, 2027, Tariffs on all Cars will be increased to 50 per cent."
        self.assertTrue(verify_deadline("2027-01-01", "On January First, 2027, Tariffs on all Cars", src))

    def test_spelled_out_wrong_day_fails(self):
        src = "On January First, 2027, Tariffs on all Cars will be increased to 50 per cent."
        self.assertFalse(verify_deadline("2027-01-21", "On January First, 2027, Tariffs on all Cars", src))

    def test_bad_format_fails(self):
        self.assertFalse(verify_deadline("next January", self.QUOTE, SOURCE))


class VerifyAuthorityTest(unittest.TestCase):
    def test_named_authority_passes(self):
        self.assertTrue(verify_authority("Section 232", SOURCE))

    def test_unnamed_authority_fails(self):
        self.assertFalse(verify_authority("IEEPA", SOURCE))


class RecomputeMeasureTest(unittest.TestCase):
    def row(self, d, stage, rate=None, deadline=None):
        return {"event_date": d, "stage": stage, "reported_rate": rate, "reported_deadline": deadline}

    def test_status_follows_latest_event_not_list_order(self):
        state = recompute_measure([self.row("2026-12-10", "in_effect"), self.row("2026-12-01", "threatened")])
        self.assertEqual(state["status"], "in_effect")
        self.assertEqual(state["first_seen_on"], "2026-12-01")

    def test_mentioned_does_not_change_status(self):
        state = recompute_measure([self.row("2026-12-01", "announced"), self.row("2026-12-05", "mentioned")])
        self.assertEqual(state["status"], "announced")

    def test_later_threat_does_not_undo_in_effect(self):
        # Real case: one article said Canadian steel is "already tariffed at 50%", another quoted the threat
        state = recompute_measure([self.row("2026-12-17", "in_effect"), self.row("2026-12-18", "threatened")])
        self.assertEqual(state["status"], "in_effect")

    def test_dropped_after_in_effect_still_counts(self):
        state = recompute_measure([self.row("2026-12-01", "in_effect"), self.row("2026-12-10", "dropped")])
        self.assertEqual(state["status"], "dropped")

    def test_delays_counted_and_latest_deadline_kept(self):
        state = recompute_measure([
            self.row("2026-11-01", "threatened", deadline="2026-12-01"),
            self.row("2026-11-25", "delayed", deadline="2027-01-01"),
            self.row("2026-12-20", "delayed", deadline="2027-02-01"),
        ])
        self.assertEqual(state["delay_count"], 2)
        self.assertEqual(state["scheduled_for"], "2027-02-01")

    def test_took_effect_is_first_in_effect_date(self):
        state = recompute_measure([
            self.row("2026-10-01", "threatened", rate="25%", deadline="2026-11-01"),
            self.row("2026-11-01", "in_effect"),
            self.row("2026-12-01", "in_effect", rate="50%"),
        ])
        self.assertEqual(state["took_effect_on"], "2026-11-01")
        self.assertEqual(state["current_rate"], "50%")
        self.assertIsNone(state["scheduled_for"])  # no pending deadline once it's in effect


class CandidateTest(unittest.TestCase):
    def m(self, title, issuer, targets, last):
        return {"title": title, "issuer": issuer, "targets": targets, "last_seen_on": last}

    def test_filters_by_country_including_retaliation(self):
        ms = [self.m("US on Canada", "United States", ["Canada"], "2026-12-01"),
              self.m("Canada on US", "Canada", ["United States"], "2026-12-02"),
              self.m("US on China", "United States", ["China"], "2026-12-03")]
        got = [m["title"] for m in candidate_measures(ms, ["Canada", "United States"])]
        self.assertEqual(got, ["Canada on US", "US on Canada"])

    def test_broad_measures_always_shown(self):
        ms = [self.m("Global forced-labor tariffs", "United States", [], "2026-12-01")]
        self.assertEqual(len(candidate_measures(ms, ["India"])), 1)

    def test_no_countries_shows_everything(self):
        ms = [self.m("A", "United States", ["China"], "2026-12-01")]
        self.assertEqual(len(candidate_measures(ms, ["United States"])), 1)


class RoutineFilingTest(unittest.TestCase):
    def test_trade_remedy_paperwork_matches(self):
        for t in ["Mattresses From Mexico: Preliminary Results and Rescission, in Part, of Antidumping Duty Administrative Review; 2024-2025",
                  "Certain Steel Nails From the Socialist Republic of Vietnam: Continuation of Countervailing Duty Order",
                  "Certain Organ Preservation Systems and Components Thereof; Notice of Institution of Investigation"]:
            self.assertTrue(ROUTINE_FILING.search(t), t)

    def test_real_tariff_actions_do_not_match(self):
        for t in ["Adjusting Imports of Pharmaceutical Products Into the United States",
                  "Notice of Action: Section 301 Investigation of Brazil's Trade Practices"]:
            self.assertFalse(ROUTINE_FILING.search(t), t)


class SlugTest(unittest.TestCase):
    def test_unique(self):
        self.assertEqual(slugify("US 50% tariff!", {"us-50-tariff"}), "us-50-tariff-2")




class PipelineHookTest(unittest.TestCase):
    def test_failure_never_reaches_the_pipeline(self):
        # The events are already saved when this runs; a broken measures step must not crash the run
        from unittest import mock
        import measures
        with mock.patch.object(measures, "load_ledger", side_effect=RuntimeError("db down")), \
             mock.patch.dict("sys.modules", {"db": mock.MagicMock()}), \
             mock.patch("builtins.print") as printed:
            measures.classify_new_events([{"id": "x"}])
        self.assertIn("failed", printed.call_args[0][0])


if __name__ == "__main__":
    unittest.main()
