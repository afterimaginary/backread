"""Small synthetic cases, memories and manifest entries for the runner and estimator tests."""

from dataclasses import dataclass

from compactbench.contracts.case import TurnRole

from backread_exp.arms import BIG_BUDGET, SMALL_BUDGET
from backread_exp.dataset import Case, Cycle, Turn
from backread_exp.sample import Entry
from backread_exp.scoring import NOT_STATED, Probe, ProbeCategory, ProbeFormat

QUESTIONS_PER_CYCLE = 3
CYCLES = (0, 1)


def probe(key: str, fmt: ProbeFormat = ProbeFormat.SINGLE) -> Probe:
    choices = fmt in (ProbeFormat.SINGLE, ProbeFormat.MULTI)
    return Probe(
        key=key,
        category=ProbeCategory.FACT_RECALL,
        format=fmt,
        question=f"What is {key}?",
        options=["8443", "8080", NOT_STATED] if choices else [],
        answer=["8443"],
        origin_cycle=0,
        family="numeric_precision",
    )


def case(case_id: str, filler: int = 1) -> Case:
    """A case with two cycles of a few turns each, and three questions after each cycle."""
    formats = (ProbeFormat.LIST, ProbeFormat.SINGLE, ProbeFormat.VALUE)  # a list question first
    return Case(
        case_id=case_id,
        seed=1,
        cycles=tuple(
            Cycle(
                index=cycle,
                turns=(
                    Turn(
                        2 * cycle + 1,
                        TurnRole.USER,
                        f"Staging port is 8443 in {case_id}. {'x' * filler}",
                        None,
                    ),
                    Turn(2 * cycle + 2, TurnRole.ASSISTANT, "Noted.", None),
                ),
                questions=tuple(
                    probe(f"q{n}", formats[n % len(formats)]) for n in range(QUESTIONS_PER_CYCLE)
                ),
            )
            for cycle in CYCLES
        ),
    )


CASES = {c.case_id: c for c in (case("case-a"), case("case-b"))}


def entries(cases: dict[str, Case] = CASES) -> list[Entry]:
    return [
        Entry("main", rank, c.case_id, cycle, q.key, q.family or "")
        for rank, c in enumerate(cases.values())
        for cycle in CYCLES
        for q in c.cycles[cycle].questions
    ]


@dataclass
class Memories:
    """A memory for every case, budget and cycle."""

    def memory(self, case_id: str, budget: int, cycle: int) -> str:
        assert budget in (SMALL_BUDGET, BIG_BUDGET)
        return f"## Decisions ({case_id}, {budget}, {cycle})\n- Staging runs on port 8443."


class NoMemories:
    """No memory produced yet, as `MemoryFiles` reports it."""

    def memory(self, case_id: str, budget: int, cycle: int) -> str:
        raise FileNotFoundError(f"no memory for {case_id}")
