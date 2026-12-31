"""Community sentiment word list and blending."""
import unittest

from ffwaiver import sentiment as s


class ScoreTextTests(unittest.TestCase):
    def test_positive_and_negative(self):
        self.assertGreater(s.score_text("Waiver wire pickups: he's a must add after a breakout game"), 0.5)
        self.assertLess(s.score_text("Fade him, it's a committee and he's a trap"), -0.5)
        self.assertLess(s.score_text("Ruled out Sunday with a hamstring injury"), -0.5)

    def test_negation_flips(self):
        self.assertLess(s.score_text("He is not a must add"), 0)

    def test_no_opinion(self):
        self.assertIsNone(s.score_text("He talked to reporters on Wednesday"))


class FocusTests(unittest.TestCase):
    def test_only_sentences_that_name_the_player(self):
        text = "Jane Doe is a must add. John Roe was ruled out with an ankle injury."
        self.assertEqual(s._focus(text, "Jane Doe", "Doe"), "Jane Doe is a must add.")
        self.assertEqual(s._focus("Nothing about him here", "Jane Doe", "Doe"), "")
        self.assertEqual(s._focus("Mariota and Doe rise", "Jane Doe", "Doe"), "")


class NewsFilterTests(unittest.TestCase):
    def test_comparison_templates_are_skipped(self):
        self.assertTrue(s._TEMPLATE.search("AJ Barner or Anthony Gould: Who Should I Pick Up?"))
        self.assertFalse(s._TEMPLATE.search("Gunnar Helm: Must-Add Waiver Wire Pickup for Week 15?"))


class BlendTests(unittest.TestCase):
    def items(self, texts, source="News"):
        return [{"text": t, "source": source} for t in texts]

    def test_thumbs_up(self):
        r = s.blend(self.items(["must add breakout", "league winner, workhorse role", "smash play, stash him now",
                                "bigger role and upside"]), adds=4000, drops=100)
        self.assertEqual(r["thumb"], s.UP)
        self.assertGreaterEqual(r["score"], s.UP_AT)
        self.assertEqual(r["quotes"][0]["tone"], "up")

    def test_thumbs_down(self):
        r = s.blend(self.items(["bust, fade him", "committee, demoted", "ruled out, placed on IR",
                                "droppable, stay away"]), adds=50, drops=3000)
        self.assertEqual(r["thumb"], s.DOWN)

    def test_one_site_cannot_outvote_everyone(self):
        flood = [{"text": "must add breakout", "source": "SpamSite"}] * 20
        others = [{"text": "bust, fade him", "source": f"Site{i}"} for i in range(4)]
        r = s.blend(flood + others)
        self.assertLess(r["score"], 60)

    def test_quiet_when_little_chatter(self):
        r = s.blend(self.items(["must add"]))
        self.assertEqual(r["thumb"], s.QUIET)
        self.assertIsNone(r["score"])

    def test_sleeper_alone_counts(self):
        r = s.blend([], adds=5000, drops=50)
        self.assertNotEqual(r["thumb"], s.QUIET)
        self.assertGreater(r["score"], 50)


if __name__ == "__main__":
    unittest.main()
