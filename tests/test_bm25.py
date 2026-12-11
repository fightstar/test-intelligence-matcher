import math
import unittest

from test_intelligence_matcher.bm25 import BM25Index, tokenize


class TokenizeTests(unittest.TestCase):
    def test_unicode_words_casefolded_without_camel_case_split(self):
        self.assertEqual(tokenize("Ünïcode loginPage_error, 14 days!"), ["ünïcode", "loginpage", "error", "14", "days"])

    def test_underscore_and_punctuation_are_separators(self):
        self.assertEqual(tokenize("a_b-c.d"), ["a", "b", "c", "d"])


class BM25Tests(unittest.TestCase):
    def setUp(self):
        # N = 3, lengths 2, 3, 1, avgdl = 2.
        self.index = BM25Index([("d1", "apple banana"), ("d2", "apple apple cherry"), ("d3", "cherry")])

    def test_scores_match_hand_computation(self):
        idf = math.log(1 + (3 - 2 + 0.5) / (2 + 0.5))  # df(apple) = 2
        # d1: f=1, norm = 1.5 * (0.25 + 0.75 * 2/2) = 1.5 -> 1 * 2.5 / (1 + 1.5) = 1.0
        # d2: f=2, norm = 1.5 * (0.25 + 0.75 * 3/2) = 2.0625 -> 2 * 2.5 / (2 + 2.0625)
        expected = [idf * 1.0, idf * (5.0 / 4.0625), 0.0]
        for got, want in zip(self.index.scores("apple"), expected):
            self.assertAlmostEqual(got, want, places=12)

    def test_ranking_and_zero_scores_kept_in_strict_top_k(self):
        self.assertEqual([d for d, _ in self.index.top_k("apple", 3)], ["d2", "d1", "d3"])
        self.assertEqual(len(self.index.top_k("apple", 2)), 2)

    def test_ties_broken_by_document_id(self):
        index = BM25Index([("b", "same text"), ("a", "same text"), ("c", "other")])
        self.assertEqual([d for d, _ in index.top_k("same", 3)], ["a", "b", "c"])

    def test_repeated_query_terms_count_once(self):
        self.assertEqual(self.index.scores("apple apple"), self.index.scores("apple"))

    def test_duplicate_ids_rejected(self):
        with self.assertRaises(ValueError):
            BM25Index([("x", "a"), ("x", "b")])

    def test_empty_index(self):
        self.assertEqual(BM25Index([]).top_k("anything", 5), [])


if __name__ == "__main__":
    unittest.main()
