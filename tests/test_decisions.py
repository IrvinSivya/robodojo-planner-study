"""Keep docs/decisions.md in step with the analysis plan's amendments."""

import re
from pathlib import Path

DOCS = Path(__file__).parents[1] / "docs"


def test_every_amendment_has_a_decision_entry():
    plan = (DOCS / "analysis_plan.md").read_text()
    decisions = (DOCS / "decisions.md").read_text()
    amendments = set(re.findall(r"^\*\*(A\d+) \(", plan, flags=re.M))
    assert amendments, "no amendments found in the analysis plan"
    for a in sorted(amendments):
        assert f"amendment {a}" in decisions, f"{a} has no entry in docs/decisions.md"


def test_decision_numbers_are_unique_and_in_order():
    text = (DOCS / "decisions.md").read_text()
    numbers = [int(n) for n in re.findall(r"^### D(\d+)\.", text, re.M)]
    assert numbers == list(range(1, len(numbers) + 1))
