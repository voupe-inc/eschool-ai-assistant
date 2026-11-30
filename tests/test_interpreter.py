from app.pipeline.interpreter import _heuristic_interpret
from app.schemas import BudgetMode


def test_interpret_ugx_shorthand_and_class_grade():
    # Ensure 's4' or 'p7' is not mistaken for a UGX fee
    criteria = _heuristic_interpret("boarding secondary schools for s4 under 1.2m")
    assert criteria.max_fees_ugx == 1_200_000
    assert criteria.budget_mode == BudgetMode.STRICT_MAX
    assert criteria.boarding_type == "boarding"
    assert criteria.level == "secondary"


def test_interpret_k_suffix_and_girls():
    criteria = _heuristic_interpret("all girls school around 990k")
    assert criteria.max_fees_ugx == 990_000
    assert criteria.budget_mode == BudgetMode.FLEXIBLE
    assert criteria.gender == "girls"
