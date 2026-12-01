import sys
import types
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "plugin" / "guest"))
import detector  # noqa: E402

CALIBRATION = {
    "features": ["desklib", "vanguard"],
    "mean": [-2.6770930795738366, -2.538310759357215],
    "scale": [2.11919575639747, 7.790647778487348],
    "coef": [1.7830213906369046, 1.7830213906369046],
    "intercept": -4.601928185343407,
    "thresholds": {"ai": 0.725901204941852, "human": 0.5321910219530931},
}


class FakeArray(list):
    def reshape(self, *_):
        return self


class FakeNumpy:
    int64 = int

    @staticmethod
    def array(rows, dtype=None):
        return rows

    @staticmethod
    def ones_like(rows):
        return [[1] * len(rows[0])]


class FakeTokenizer:
    def encode(self, text, add_special_tokens=False):
        return types.SimpleNamespace(ids=list(range(len(text.split()))))


class FakeSession:
    """Returns the window's length as its logit, so weighting is visible."""

    def __init__(self):
        self.windows = []

    def run(self, _, inputs):
        window = inputs["input_ids"][0]
        self.windows.append(window)
        return [FakeArray([float(len(window) - 2)])]


def fake_detector(max_len=10):
    instance = detector.Detector.__new__(detector.Detector)
    instance.numpy = FakeNumpy
    instance.calibration = CALIBRATION
    instance.spec = {}
    instance.models = [({"name": name, "max_len": max_len, "cls": 1, "sep": 2},
                        FakeTokenizer(), FakeSession()) for name in ("desklib", "vanguard")]
    return instance


class Windows(unittest.TestCase):
    def test_short_text_is_one_window(self):
        self.assertEqual(detector.windows([5, 6, 7], 10), [[5, 6, 7]])

    def test_long_text_splits_into_near_equal_windows(self):
        chunks = detector.windows(list(range(17)), 10)  # room 8 -> 3 windows of 6, 6, 5
        self.assertEqual([len(c) for c in chunks], [6, 6, 5])
        self.assertEqual(sum(chunks, []), list(range(17)))


class Calibration(unittest.TestCase):
    def test_mean_logits_give_the_intercept(self):
        p = detector.calibrate({"desklib": CALIBRATION["mean"][0], "vanguard": CALIBRATION["mean"][1]},
                               CALIBRATION)
        self.assertAlmostEqual(p, detector.sigmoid(CALIBRATION["intercept"]))

    def test_confident_models_give_ai(self):
        p = detector.calibrate({"desklib": 6.0, "vanguard": 8.0}, CALIBRATION)
        self.assertEqual(detector.verdict(p, CALIBRATION["thresholds"]), "ai")

    def test_negative_models_give_human(self):
        p = detector.calibrate({"desklib": -6.0, "vanguard": -8.0}, CALIBRATION)
        self.assertEqual(detector.verdict(p, CALIBRATION["thresholds"]), "human")

    def test_between_thresholds_is_unclear(self):
        self.assertEqual(detector.verdict(0.6, CALIBRATION["thresholds"]), "unclear")


class Check(unittest.TestCase):
    def test_short_text_gets_no_score(self):
        result = fake_detector().check("too few words here")
        self.assertEqual(result["verdict"], "too_short")
        self.assertIsNone(result["score"])
        self.assertEqual(result["models"], {})

    def test_windows_are_wrapped_and_weighted(self):
        instance = fake_detector(max_len=10)
        result = instance.check(" ".join(["word"] * 80))
        session = instance.models[0][2]
        self.assertTrue(all(w[0] == 1 and w[-1] == 2 for w in session.windows))
        self.assertEqual(result["models"]["desklib"]["windows"], 10)
        self.assertEqual(result["models"]["desklib"]["tokens"], 80)
        self.assertEqual(result["models"]["desklib"]["logit"], 8.0)  # 10 windows of 8 tokens
        self.assertIn(result["verdict"], ("ai", "human", "unclear"))
        self.assertEqual(result["score"], round(result["probability"] * 100))

    def test_rejects_empty_and_huge_text(self):
        with self.assertRaises(ValueError):
            fake_detector().check("   ")
        with self.assertRaises(ValueError):
            fake_detector().check("a" * (detector.MAX_CHARS + 1))


if __name__ == "__main__":
    unittest.main()
