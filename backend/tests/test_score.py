from app.score import WEIGHTS, band_for, debt_score


def test_weights_sum_to_one():
    assert abs(sum(WEIGHTS.values()) - 1.0) < 1e-9


def test_worked_example_before_is_48():
    factors = {
        "R": 0.60,
        "F": 0.50,
        "C": 0.40,
        "L": 1 - 8 / 12,
        "M": 4 / 9,
    }
    assert debt_score(factors) == 48


def test_worked_example_after_is_17():
    factors = {
        "R": 0.0,
        "F": 0.50,
        "C": 0.0,
        "L": 1 - 8 / 9,
        "M": 2 / 7,
    }
    assert debt_score(factors) == 17


def test_renormalizes_when_targets_unset():
    factors = {"R": 1.0, "F": None, "C": None, "L": None, "M": None}
    assert debt_score(factors) == 100


def test_renormalizes_remaining_weights():
    # Only R (0.30) and M (0.10) are active -> weights renormalize to 0.75 and 0.25.
    assert debt_score({"R": 1.0, "F": None, "C": None, "L": None, "M": 0.0}) == 75


def test_renormalization_partial():
    with_all = debt_score({"R": 0.5, "F": 0.5, "C": 0.5, "L": 0.5, "M": 0.5})
    without_cost_latency = debt_score({"R": 0.5, "F": 0.5, "C": None, "L": None, "M": 0.5})
    assert with_all == 50
    assert without_cost_latency == 50


def test_bands():
    assert band_for(0) == "green"
    assert band_for(30) == "green"
    assert band_for(31) == "yellow"
    assert band_for(60) == "yellow"
    assert band_for(61) == "red"
    assert band_for(100) == "red"
