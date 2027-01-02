import numpy as np
import pytest

from analytics.attribution import block_bootstrap_sums, interval, shapley


def test_parts_add_up_even_when_differences_interact():
    def simulate(on):
        a, b, c = ("a" in on), ("b" in on), ("c" in on)
        return np.array([0.0, 10 + 3 * a - 2 * b + 7 * a * b + c * (1 + a)])
    r = shapley("abc", simulate)
    np.testing.assert_allclose(sum(r.parts.values()), r.full - r.base)
    # a*b is worth 7 and a*c is worth 1, each split evenly between its pair.
    assert [round(r.parts[f][-1], 9) for f in "abc"] == [3 + 3.5 + 0.5, -2 + 3.5, 1 + 0.5]
    assert r.spread["a"] == (3, 11)


def test_a_difference_that_does_nothing_gets_nothing():
    r = shapley(["real", "dummy"], lambda on: np.array([5.0 * ("real" in on)]))
    assert r.parts["dummy"][-1] == 0 and r.parts["real"][-1] == 5


def test_interval_covers_the_truth_about_as_often_as_it_says():
    rng = np.random.default_rng(3)
    days, mean, hits, trials = 200, 0.3, 0, 200
    for t in range(trials):
        noise = rng.normal(0, 1, days)
        ar = np.empty(days)
        ar[0] = noise[0]
        for i in range(1, days):
            ar[i] = 0.3 * ar[i - 1] + noise[i]
        (lo, hi), = interval(block_bootstrap_sums(mean + ar, block=10, samples=400, seed=t))
        hits += lo <= mean * days <= hi
    assert 0.86 <= hits / trials <= 0.98


def test_components_are_resampled_on_the_same_days():
    rng = np.random.default_rng(4)
    a, b = rng.normal(size=(2, 60))
    s = block_bootstrap_sums(np.column_stack([a, b, a + b]), block=5, samples=50)
    np.testing.assert_allclose(s[:, 0] + s[:, 1], s[:, 2])


def test_bad_block_length_is_refused():
    with pytest.raises(ValueError):
        block_bootstrap_sums(np.zeros(5), block=6)
