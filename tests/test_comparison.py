from __future__ import annotations

import pytest

from api.main import run_naive_baseline, run_swarm_simulation


@pytest.mark.parametrize("seed", [42, 7, 123])
def test_swarm_beats_or_matches_baseline_and_serves_hospital(seed: int) -> None:
    naive = run_naive_baseline(seed=seed)
    swarm = run_swarm_simulation(seed=seed)

    assert swarm["coverage_pct"] >= naive["coverage_pct"]
    assert swarm["hospital_served"] is True
