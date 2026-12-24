"""Use small, hand-computable samples to verify heatmap scales."""
import unittest

from bench import heatmap


class HeatmapTests(unittest.TestCase):
    def test_inclusive_quartiles_interpolate_between_samples(self):
        stats = heatmap.fit([7, 1, None, 3, 2])
        self.assertEqual(stats["n"], 4)
        self.assertEqual((stats["q1"], stats["q3"]), (1.75, 4))
        self.assertEqual((stats["low_fence"], stats["high_fence"]), (-1.625, 7.375))
        self.assertEqual(stats["n_outliers"], 0)
        self.assertEqual(heatmap.scale(1, stats), (0, ""))
        self.assertEqual(heatmap.scale(7, stats), (1, ""))
        scaled, flag = heatmap.scale(3, stats)
        self.assertEqual(flag, "")
        self.assertAlmostEqual(scaled, 1 / 3)

    def test_both_fences_are_inclusive(self):
        # Q1 = 11 and Q3 = 17. The two fences are exactly 2 and 26.
        stats = heatmap.fit([1, 2, 10, 11, 12, 13, 14, 15, 16, 17, 18, 26, 27])
        self.assertEqual((stats["low_fence"], stats["high_fence"]), (2, 26))
        self.assertEqual((stats["minimum"], stats["maximum"]), (2, 26))
        self.assertEqual((stats["n"], stats["n_outliers"]), (13, 2))
        self.assertEqual(heatmap.scale(2, stats), (0, ""))
        self.assertEqual(heatmap.scale(26, stats), (1, ""))
        self.assertEqual(heatmap.scale(14, stats), (0.5, ""))
        self.assertEqual(heatmap.scale(1.999, stats), (None, "low"))
        self.assertEqual(heatmap.scale(26.001, stats), (None, "high"))

    def test_linear_range_uses_observed_inliers(self):
        stats = heatmap.fit([0, 10, 12, 13, 14, 15, 16, 17, 99, None])
        self.assertEqual((stats["low_fence"], stats["high_fence"]), (6, 22))
        self.assertEqual((stats["minimum"], stats["maximum"]), (10, 17))
        self.assertEqual(heatmap.scale(0, stats), (None, "low"))
        self.assertEqual(heatmap.scale(99, stats), (None, "high"))
        self.assertEqual(heatmap.scale(None, stats), (None, "missing"))
        self.assertEqual(heatmap.scale(10, stats), (0, ""))
        self.assertEqual(heatmap.scale(17, stats), (1, ""))
        self.assertAlmostEqual(heatmap.scale(12, stats)[0], 2 / 7)

    def test_empty_and_all_missing(self):
        for sample in ([], [None, None]):
            with self.subTest(sample=sample):
                stats = heatmap.fit(sample)
                self.assertEqual((stats["n"], stats["n_outliers"]), (0, 0))
                self.assertIsNone(stats["minimum"])
                self.assertIsNone(stats["maximum"])
                self.assertEqual(heatmap.scale(None, stats), (None, "missing"))

    def test_constant_and_singleton_samples_use_midpoint(self):
        for sample in ([0], [0, None, 0, 0, 0]):
            with self.subTest(sample=sample):
                stats = heatmap.fit(sample)
                self.assertEqual(stats["n"], sample.count(0))
                self.assertEqual((stats["minimum"], stats["maximum"]), (0, 0))
                self.assertEqual(heatmap.scale(0, stats), (0.5, ""))

    def test_zero_iqr_still_flags_both_tails(self):
        stats = heatmap.fit([0, 5, 5, 5, 5, 5, 10])
        self.assertEqual((stats["low_fence"], stats["high_fence"]), (5, 5))
        self.assertEqual(stats["n_outliers"], 2)
        self.assertEqual(heatmap.scale(0, stats), (None, "low"))
        self.assertEqual(heatmap.scale(5, stats), (0.5, ""))
        self.assertEqual(heatmap.scale(10, stats), (None, "high"))

    def test_each_model_and_metric_has_its_own_distribution(self):
        fields = ("reported_input_tokens", "reported_cache_tokens", "reported_output_tokens", "agent_s")
        self.assertEqual(heatmap.FIELDS, fields)
        models = ("lightning-30b", "super-120b")
        rows = []
        for i in range(9):
            rows.append(dict(model=models[0], reported_input_tokens=100 + i if i < 8 else 10000,
                             reported_cache_tokens=0, reported_output_tokens=10 + i, agent_s=i / 10))
            rows.append(dict(model=models[1], reported_input_tokens=10000 + i,
                             reported_cache_tokens=None, reported_output_tokens=500 + i, agent_s=30 + i))
        fitted = heatmap.fit_models(rows)
        self.assertEqual(set(fitted), {(model, field) for model in models for field in fields})
        for model in models:
            for field in fields:
                with self.subTest(model=model, field=field):
                    sample = [r[field] for r in rows if r["model"] == model]
                    self.assertEqual(fitted[model, field], heatmap.fit(sample))
        self.assertEqual(heatmap.scale(10000, fitted[models[0], fields[0]]), (None, "high"))
        self.assertEqual(heatmap.scale(10000, fitted[models[1], fields[0]]), (0, ""))
        self.assertEqual(fitted[models[1], fields[1]]["n"], 0)
        self.assertEqual(fitted[models[0], fields[1]]["n"], 9)
