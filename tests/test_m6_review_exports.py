"""M6 review exports: public Table 4.3-1 occupancy mapping, Table 7.3-4 p_m lookup, and dead parameter removal."""

from __future__ import annotations

import inspect
from collections.abc import Mapping

import pytest

from struct_load import (
    OCCUPANCY_LIVE_LOADS,
    LoadGenerator,
    calculate_flat_roof_snow_load,
    calculate_minimum_roof_snow_load,
    distribute_area_loads_to_beams,
    distribute_area_loads_with_report,
)


def test_occupancy_live_loads_public_mapping_is_read_only() -> None:
    assert isinstance(OCCUPANCY_LIVE_LOADS, Mapping)
    assert list(OCCUPANCY_LIVE_LOADS) == [
        "office", "residential", "classroom", "corridor_first_floor", "corridor_upper",
        "retail_first_floor", "retail_upper", "storage_light", "storage_heavy",
        "assembly_fixed", "assembly_movable", "parking", "roof_ordinary",
    ]
    assert OCCUPANCY_LIVE_LOADS["office"].uniform_psf == 50.0
    assert OCCUPANCY_LIVE_LOADS["office"].partition_psf == 15.0
    with pytest.raises(TypeError):
        OCCUPANCY_LIVE_LOADS["custom"] = OCCUPANCY_LIVE_LOADS["office"]  # type: ignore[index]


def test_calculate_minimum_roof_snow_load_governs_and_matches_flat_roof_snow_load() -> None:
    gov = calculate_minimum_roof_snow_load(pg=25.0, ce=1.0, ct=1.0, risk_category="II", units="lbf, ft")
    assert gov.value == pytest.approx(25.0)
    assert gov.pf_basic == pytest.approx(17.5)
    assert gov.governs is True
    assert gov.pm_max == pytest.approx(30.0)
    assert gov.table == "ASCE 7-22 Table 7.3-4"
    assert calculate_flat_roof_snow_load(25.0, ce=1.0, ct=1.0, risk_category="II", units="lbf, ft") == pytest.approx(25.0)

    non_gov = calculate_minimum_roof_snow_load(pg=50.0, ce=1.0, ct=1.0, risk_category="II", units="lbf, ft")
    assert non_gov.value == pytest.approx(30.0)
    assert non_gov.pf_basic == pytest.approx(35.0)
    assert non_gov.governs is False
    assert calculate_flat_roof_snow_load(50.0, ce=1.0, ct=1.0, risk_category="II", units="lbf, ft") == pytest.approx(35.0)


def test_area_load_distribution_has_no_use_equivalent_uniform_argument() -> None:
    for fn in (
        LoadGenerator.distribute_area_loads,
        distribute_area_loads_with_report,
        distribute_area_loads_to_beams,
    ):
        assert "use_equivalent_uniform" not in inspect.signature(fn).parameters
