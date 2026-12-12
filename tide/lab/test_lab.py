from itertools import permutations, product
from unittest import TestCase

from audit import verify
from bench import best_sweep, follow, generate, play, sweep
from policy import solve


class TideTests(TestCase):
    def setUp(self):
        self.pub, self.answer, self.tree, self.depths = generate(0)

    def test_tight_budget_and_branches(self):
        self.assertIsNone(solve(self.pub, 6))
        self.assertEqual((min(self.depths), max(self.depths)), (4, 7))
        i, a, b = self.tree["say"]
        branches = self.tree["then"]
        self.assertEqual(branches[None]["say"], (i, b, a))
        self.assertGreater(len({child["say"] for child in branches.values()
                                if child is not branches[None]}), 1)

    def test_missing_counterfactual(self):
        del self.tree["then"][next(item for item in self.tree["then"] if item)]
        with self.assertRaisesRegex(ValueError, "缺少"):
            verify(self.pub, self.answer, self.tree)

    def test_bad_key(self):
        self.answer[1][0].clear()
        with self.assertRaisesRegex(ValueError, "谜底"):
            verify(self.pub, self.answer, self.tree)

    def test_seventh_counts_but_no_eighth(self):
        self.assertEqual(play(self.pub, self.answer, follow(self.tree)), 7)
        self.assertIsNone(play(self.pub, self.answer, sweep(self.pub)))
        self.pub["limit"] = 6
        self.assertIsNone(play(self.pub, self.answer, follow(self.tree)))
        with self.assertRaisesRegex(ValueError, "涨潮"):
            verify(self.pub, self.answer, self.tree)

    def test_simulator_matches_audit(self):
        for seed in range(10):
            pub, _, tree, depths = generate(seed)
            rings = []
            for s in pub["stalls"]:
                ring = s["items"][::s["step"]]
                rings.append([dict(zip(s["song"], ring[k:] + ring[:k]))
                              for k in range(len(ring))])
            self.assertEqual(depths, [
                play(pub, (pos, (a, b)), follow(tree))
                for pos, a, b in product([0, 1], *rings)])

    def test_optimal_sweep_against_small_exhaustive_case(self):
        def finish_times(n, d):
            for order in permutations(range(n)):
                yield [1 + max(order.index(j), order.index((j+d) % n)) for j in range(n)]

        # 第一摊扫完后按剩余时间挑第二摊顺序。
        for limit in range(4, 9):
            wins = max(sum(max(sum(t + u <= limit for u in second)
                               for second in finish_times(4, 2)) for t in first)
                       for first in finish_times(4, 1))
            self.assertEqual(best_sweep((4, 1), (4, 2), limit), wins / 16)
