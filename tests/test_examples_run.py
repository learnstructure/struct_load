"""
The examples that use the load generators run against the current API (CLAUDE.md: runnable examples).

Regression: 05 called calculate_wind_forces without the required base_elevation (and applied wind to a model
without supports), and 07 read total_weight from the per-direction ELF result of direction="both".
"""

import runpy
from pathlib import Path

import pytest

_EXAMPLES = Path(__file__).resolve().parent.parent / "examples"


@pytest.mark.parametrize("name", ["05_wind_mwfrs_procedure.py", "07_end_to_end_building_loading.py"])
def test_example_runs(name, capsys):
    runpy.run_path(str(_EXAMPLES / name), run_name="__main__")
    assert "completed successfully" in capsys.readouterr().out
