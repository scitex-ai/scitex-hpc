"""What a batch job will cost at a site that charges points; arithmetic only.

TSUBAME 4.0, "TSUBAME4.0スーパーコンピュータ利用料の課金等に関する取扱い"
(1 October 2024), article 4 and appended tables 2 to 4. For a job on one node::

    points = type x priority x (0.7 x max(seconds run, 300) + 0.1 x seconds booked) / 3600

A fraction below 1/10,000 point is dropped.
"""

from __future__ import annotations

from dataclasses import dataclass
from fractions import Fraction

TSUBAME_RULE = "TSUBAME4.0 charging rules of 2024-10-01, art. 4 and tables 2-4"
TSUBAME_TYPES = {
    "node_f": Fraction("1"),
    "node_h": Fraction("0.5"),
    "node_q": Fraction("0.25"),
    "node_o": Fraction("0.125"),
    "gpu_1": Fraction("0.2"),
    "gpu_h": Fraction("0.1"),
    "cpu_160": Fraction("0.6"),
    "cpu_80": Fraction("0.3"),
    "cpu_40": Fraction("0.15"),
    "cpu_16": Fraction("0.06"),
    "cpu_8": Fraction("0.03"),
    "cpu_4": Fraction("0.015"),
}
# qsub -p; without it a job has the lowest priority.
TSUBAME_PRIORITIES = {-5: 1, -4: 2, -3: 4}
SHORTEST_CHARGED_S = 300


@dataclass(frozen=True)
class Charge:
    """Points for one job: ``most`` if it uses all booked time, ``least`` if it ends at once."""

    most: float
    least: float
    rule: str


def tsubame_points(
    resource_type: str, booked_s: int, ran_s: int, *, priority: int | None = None
) -> float:
    """Points for a job of one ``resource_type`` that booked and ran these seconds."""
    try:
        factor = TSUBAME_TYPES[resource_type] * TSUBAME_PRIORITIES[
            -5 if priority is None else priority
        ]
    except KeyError as unknown:
        raise ValueError(
            f"The charging rules have no factor for {unknown.args[0]!r}"
        ) from None
    seconds = Fraction(7, 10) * max(ran_s, SHORTEST_CHARGED_S) + Fraction(booked_s, 10)
    return int(factor * seconds / 3600 * 10_000) / 10_000


def tsubame_charge(
    resource_type: str, booked_s: int, *, priority: int | None = None
) -> Charge:
    """The range of points a job can cost, known before it is submitted."""
    return Charge(
        most=tsubame_points(resource_type, booked_s, booked_s, priority=priority),
        least=tsubame_points(resource_type, booked_s, 0, priority=priority),
        rule=TSUBAME_RULE,
    )
