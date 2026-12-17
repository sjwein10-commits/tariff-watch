"""Offline tests for dedupe.py. No network, database or API calls.
Run: venv/bin/python -m unittest -v
The headline pairs are real ones from the database (Nov-Dec 2026)."""
import unittest

from dedupe import clean_title, find_near_duplicates, similarity, title_tokens


class CleanTitleTest(unittest.TestCase):
    def test_strips_outlet_named_by_feed(self):
        self.assertEqual(clean_title("Xi, Trump split on tariffs ahead of G20 - Reuters", "Reuters"),
                         "Xi, Trump split on tariffs ahead of G20")

    def test_strips_outlet_with_hyphen_in_name(self):
        # The old regex stopped at the hyphen inside "Democrat-Gazette" and left the suffix on
        self.assertEqual(
            clean_title("Interim deal eases US-India tariff tension - The Arkansas Democrat-Gazette",
                        "The Arkansas Democrat-Gazette"),
            "Interim deal eases US-India tariff tension")

    def test_strips_repeated_and_piped_suffixes(self):
        self.assertEqual(clean_title("Canada, Brazil to launch free trade talks | Daily Sabah - Daily Sabah", "Daily Sabah"),
                         "Canada, Brazil to launch free trade talks")
        self.assertEqual(clean_title("Mexico and the US push for a deal - ABC News - ABC News", "ABC News"),
                         "Mexico and the US push for a deal")

    def test_keeps_hyphenated_words_in_headline(self):
        self.assertEqual(clean_title("US-China trade truce holds - CNN", "CNN"), "US-China trade truce holds")

    def test_fallback_without_source(self):
        self.assertEqual(clean_title("Deal signed - Bloomberg"), "Deal signed")
        self.assertEqual(clean_title("No suffix here"), "No suffix here")


class SimilarityTest(unittest.TestCase):
    SAME_STORY = [
        ("China and other US trading partners hit back at Trump's new tariff plans",
         "China, US trading partners hit back at Trump’s new tariff plans"),
        ("Trump’s Tariffs Face $31 Billion Refund Lawsuit. Will Americans Benefit?",
         "Trump’s Expired Tariffs Face Lawsuit for $31 Billion in Refunds"),
        ("Several companies are using Trump tariff refunds for corporate bonuses",
         "These Companies Are Using Trump’s Tariff Refunds for Executive Bonuses"),
        ("China and Canada expand tariff relief while Ottawa-Washington relations are strained",
         "China and Canada expand tariff relief while relations with the U.S. are strained"),
        ("Oregon program to offer one-time grants to businesses that faced Trump tariffs",
         "New Oregon grant program offers one-time funding to businesses in wake of Trump tariffs"),
    ]
    # Same topic, different stories: these must never be merged
    DIFFERENT = [
        ("The Trump administration considers 2 new rounds of tariffs", "The Trump Tariffs, Round IV"),
        ("Spillovers of the US-China Trade War", "The Three-Body Trade War: EU, China and the US"),
        ("US solar sector braces for sweeping Section 232 tariffs", "Section 232 explained: Is the US solar sector ready?"),
        ("Mexico and U.S. fail to reach trade deal ahead of G20",
         "Mexico and the US push for an interim trade deal ahead of the G20 summit"),
        ("Opinion | Trump’s Tariffs Don’t Work", "Opinion: Trump’s tariff transgressions"),
        ("US signs trade deals with Vietnam and India", "US signs trade deal with Japan and Korea"),
    ]

    def test_same_story_matches(self):
        for a, b in self.SAME_STORY:
            with self.subTest(a=a):
                self.assertGreaterEqual(similarity(title_tokens(a), title_tokens(b)), 0.6)

    def test_different_stories_do_not_match(self):
        for a, b in self.DIFFERENT:
            with self.subTest(a=a):
                self.assertLess(similarity(title_tokens(a), title_tokens(b)), 0.6)

    def test_normalizes_spellings(self):
        self.assertEqual(title_tokens("U.S. tariffs on steel"), title_tokens("US tariff on steel"))

    def test_short_titles_never_match(self):
        self.assertEqual(similarity(title_tokens("Tariff news"), title_tokens("Tariff news")), 0.0)


class FindNearDuplicatesTest(unittest.TestCase):
    def test_matches_saved_and_earlier_candidates(self):
        recent = ["China, US trading partners hit back at Trump’s new tariff plans"]
        candidates = [
            "China and other US trading partners hit back at Trump's new tariff plans",  # repeats saved
            "Several companies are using Trump tariff refunds for corporate bonuses",    # new
            "These Companies Are Using Trump’s Tariff Refunds for Executive Bonuses",    # repeats #1
            "Brazil weighs rare earth export curbs over Trump tariffs",                  # new
        ]
        dupes = find_near_duplicates(candidates, recent)
        self.assertEqual(sorted(dupes), [0, 2])
        self.assertEqual(dupes[0], recent[0])
        self.assertEqual(dupes[2], candidates[1])

    def test_dropped_titles_are_not_used_as_anchors(self):
        # B matches A and is dropped; C only resembles B, so it must survive
        titles = ["alpha beta gamma delta epsilon", "alpha beta gamma delta zeta", "alpha beta gamma zeta eta"]
        dupes = find_near_duplicates(titles, [], threshold=0.6)
        self.assertEqual(sorted(dupes), [1])

    def test_empty_inputs(self):
        self.assertEqual(find_near_duplicates([], ["anything at all here"]), {})
        self.assertEqual(find_near_duplicates(["US signs trade deals with Vietnam and India"], []), {})


if __name__ == "__main__":
    unittest.main()
