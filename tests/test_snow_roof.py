"""
Tests for ASCE 7 Snow and Roof Live load provisions in struct_load.
"""

import pytest
from struct_core import Metadata, Project
from struct_load import (
    LoadGenerator,
    calculate_flat_roof_snow_load,
    calculate_roof_live_load,
)
from helpers import build_3d_frame_model


def test_flat_roof_snow_load_asce7_22():
    # ASCE 7-22 Eq. 7.3-1 has no importance factor: pf = 0.7 * Ce * Ct * pg
    # SI, Risk Category II (pm,max = 1.44 kPa): pg = 3.0 kPa -> pf = 2.1 kPa, pm = 1.44 kPa
    assert calculate_flat_roof_snow_load(pg=3.0, units="kN, m") == pytest.approx(2.1)

    # pg <= pm,max: pm = pg governs (0.7 * 0.5 = 0.35 < 0.5)
    assert calculate_flat_roof_snow_load(pg=0.5, units="kN, m") == pytest.approx(0.5)

    # pg = 1.8 kPa > pm,max: pf = 1.26 kPa < pm = 1.44 kPa (Table 7.3-4, RC II)
    assert calculate_flat_roof_snow_load(pg=1.8, units="kN, m") == pytest.approx(1.44)
    # Risk Category IV raises the minimum to 1.92 kPa -> pm = pg = 1.8 kPa
    assert calculate_flat_roof_snow_load(pg=1.8, risk_category="IV", units="kN, m") == pytest.approx(1.8)


def test_flat_roof_snow_load_returns_active_pressure_unit():
    # 40 psf, RC II: pf = 28 psf < pm,max = 30 psf -> 30 psf
    assert calculate_flat_roof_snow_load(pg=40.0, units="lbf, ft") == pytest.approx(30.0)
    # Same load in a kip-ft model is expressed in ksf
    assert calculate_flat_roof_snow_load(pg=0.040, units="kip, ft") == pytest.approx(0.030)


def test_flat_roof_snow_load_rejects_unknown_risk_category():
    with pytest.raises(ValueError):
        calculate_flat_roof_snow_load(pg=1.0, risk_category="V", units="kN, m")


def test_roof_live_load_bounds():
    # Large area (flat roof): At = 800 sqft (> 600 sqft), pitch = 0
    # R1 = 0.6, R2 = 1.0 -> 20 * 0.6 = 12 psf (code minimum bound)
    lr_us = calculate_roof_live_load(tributary_area=800.0, slope_rise_over_12=0.0, units="lbf, ft")
    assert lr_us == pytest.approx(12.0)

    # Small area: At = 100 sqft (<= 200 sqft)
    # R1 = 1.0, R2 = 1.0 -> 20 psf (code maximum bound)
    lr_small = calculate_roof_live_load(tributary_area=100.0, slope_rise_over_12=0.0, units="lbf, ft")
    assert lr_small == pytest.approx(20.0)

    # kip-ft models receive ksf
    lr_ksf = calculate_roof_live_load(tributary_area=100.0, slope_rise_over_12=0.0, units="kip, ft")
    assert lr_ksf == pytest.approx(0.020)


def test_apply_roof_loads_to_3d_frame():
    model = build_3d_frame_model()
    project = Project(units="kN, m", model=model, metadata=Metadata(title="Test Building"))
    gen = LoadGenerator(units="kN, m")

    created = gen.apply_roof_loads(
        project,
        ground_snow_load=1.2,
        exposure_factor_ce=1.0,
        thermal_factor_ct=1.0,
        risk_category="II",
    )
    assert "snow" in created
    assert "roof_live" in created

    snow_case = created["snow"]
    # Only 4 roof beams on story 2 (Z=7.0: B5, B6, B7, B8) should receive load!
    assert len(snow_case.element_loads) == 4
    roof_beam_ids = {"B5", "B6", "B7", "B8"}
    for el in snow_case.element_loads:
        assert el.element_id in roof_beam_ids
        assert el.wz < 0.0  # downward gravity


def test_apply_roof_loads_records_snow_record_reads_seismic_criteria_and_refuses_mismatch():
    from helpers import make_seismic_criteria
    from struct_core import SnowRecord

    crit = make_seismic_criteria(risk_category="IV", importance_factor=1.5)
    project = Project(units="kN, m", model=build_3d_frame_model(), metadata=Metadata(title="Test Building"), seismic_criteria=crit)
    gen = LoadGenerator(units="kN, m")

    # pg = 1.8 kPa, Ce=1.0, Ct=1.0 -> 0.7*1.8 = 1.26 kPa < pm; RC IV pm,max=1.92 -> pm = 1.8 kPa governs
    created = gen.apply_roof_loads(project, ground_snow_load=1.8, exposure_factor_ce=1.0, thermal_factor_ct=1.0)
    rec = created["snow"].snow_record
    assert isinstance(rec, SnowRecord)
    assert rec == SnowRecord(
        flat_roof_snow_load=1.8,
        ground_snow_load=1.8,
        exposure_factor_ce=1.0,
        thermal_factor_ct=1.0,
        risk_category="IV",
    )

    # Mismatched stated risk_category vs Project.seismic_criteria is refused
    with pytest.raises(ValueError, match="differs from Project.seismic_criteria.risk_category='IV'"):
        gen.apply_roof_loads(project, ground_snow_load=1.8, exposure_factor_ce=1.0, thermal_factor_ct=1.0,
                             risk_category="II")

    # Missing Ce/Ct or missing risk_category without seismic_criteria is refused by the library (no silent default)
    plain = Project(units="kN, m", model=build_3d_frame_model(), metadata=Metadata(title="Plain"))
    with pytest.raises(ValueError, match="risk_category is required"):
        gen.apply_roof_loads(plain, ground_snow_load=1.8, exposure_factor_ce=1.0, thermal_factor_ct=1.0)
    with pytest.raises(ValueError, match="exposure_factor_ce"):
        gen.apply_roof_loads(plain, ground_snow_load=1.8, thermal_factor_ct=1.0, risk_category="II")
    with pytest.raises(ValueError, match="thermal_condition.*or an explicit thermal_factor_ct"):
        gen.apply_roof_loads(plain, ground_snow_load=1.8, exposure_factor_ce=1.0, risk_category="II")


def test_calculate_thermal_factor_tables_7_3_2_and_7_3_3_hand_values():
    """ASCE 7-22 Table 7.3-2 (p. 61) and Table 7.3-3 (p. 62) exact and bilinearly interpolated C_t values."""
    from struct_load import calculate_thermal_factor

    # Table 7.3-3 US customaries (R in h·ft²·°F/Btu, pg in psf or ksf)
    r30_p25 = calculate_thermal_factor("heated_unventilated", pg=25.0, roof_r_value=30.0, units="lbf, ft")
    assert r30_p25.ct == pytest.approx(1.155)  # 0.5*(1.17 + 1.14)
    assert "Table 7.3-3" in r30_p25.table and "30" in r30_p25.row and "25" in r30_p25.column

    r25_p40 = calculate_thermal_factor("heated_unventilated", pg=40.0, roof_r_value=25.0, units="lbf, ft")
    assert r25_p40.ct == pytest.approx(1.07)  # 0.5*(1.01 + 1.13)

    # Same US case in kip-ft units (pg in ksf, R still h·ft²·°F/Btu)
    r30_ksf = calculate_thermal_factor("heated_unventilated", pg=0.025, roof_r_value=30.0, units="kip, ft")
    assert r30_ksf.ct == pytest.approx(1.155)

    # Bilinear in both R and pg: R=25, pg=25 psf -> 0.25*(1.11 + 1.05 + 1.17 + 1.14) = 1.1175
    r25_p25 = calculate_thermal_factor("heated_unventilated", pg=25.0, roof_r_value=25.0, units="lbf, ft")
    assert r25_p25.ct == pytest.approx(1.1175)

    # Note b (R > 50 -> 1.2) and first/last column clamps (pg <= 10 -> 1.20, pg >= 70 -> last col)
    assert calculate_thermal_factor("heated_unventilated", pg=40.0, roof_r_value=60.0, units="lbf, ft").ct == pytest.approx(1.2)
    assert calculate_thermal_factor("heated_unventilated", pg=5.0, roof_r_value=20.0, units="lbf, ft").ct == pytest.approx(1.20)
    assert calculate_thermal_factor("heated_unventilated", pg=80.0, roof_r_value=20.0, units="lbf, ft").ct == pytest.approx(1.00)

    # Table 7.3-3 SI (R in m²·K/W, pg in kPa): R=5.28, pg=1.44 -> 1.14; R=10.0 -> 1.2
    si = calculate_thermal_factor("heated_unventilated", pg=1.44, roof_r_value=5.28, units="kN, m")
    assert si.ct == pytest.approx(1.14) and "5.28" in si.row and "1.44" in si.column
    assert calculate_thermal_factor("heated_unventilated", pg=2.40, roof_r_value=10.0, units="kN, m").ct == pytest.approx(1.2)

    # Table 7.3-2 (p. 61)
    assert calculate_thermal_factor("unheated").ct == pytest.approx(1.2)
    assert calculate_thermal_factor("freezer").ct == pytest.approx(1.3)
    assert calculate_thermal_factor("greenhouse").ct == pytest.approx(0.85)

    with pytest.raises(ValueError, match="roof_r_value is required"):
        calculate_thermal_factor("heated_unventilated", pg=25.0, units="lbf, ft")
    with pytest.raises(ValueError, match="roof_r_value applies only"):
        calculate_thermal_factor("unheated", roof_r_value=30.0)


def test_load_generator_apply_roof_loads_computes_ct_records_inputs_and_enforces_rules():
    """LoadGenerator computes C_t, sets pf = 0.7 * Ce * Ct * pg (Eq. 7.3-1), saves SnowRecord, and refuses bad pairs."""
    gen = LoadGenerator(units="kN, m")
    proj = Project(units="kN, m", model=build_3d_frame_model(), metadata=Metadata(title="SI Roof"))
    # R = 5.28 m^2*K/W, pg = 3.0 kPa (> 2.88 kPa): row 5.28 [1.11 at 2.88, 1.10 at >=3.36] -> 1.11 - 0.12/0.48 * 0.01 = 1.1075
    # Test exact SI table value with pg = 3.36 kPa (>=3.36 -> Ct = 1.10): pf = 0.7 * 1.0 * 1.10 * 3.36 = 2.5872 kPa
    created = gen.apply_roof_loads(
        proj,
        ground_snow_load=3.36,
        exposure_factor_ce=1.0,
        thermal_condition="heated_unventilated",
        roof_r_value=5.28,
        risk_category="II",
    )
    rec = created["snow"].snow_record
    assert rec.thermal_condition == "heated_unventilated" and rec.roof_r_value == 5.28
    assert rec.thermal_factor_ct == pytest.approx(1.10)
    assert rec.flat_roof_snow_load == pytest.approx(0.7 * 1.0 * 1.10 * 3.36)
    assert gen.snow_thermal_result is not None and "Table 7.3-3" in gen.snow_thermal_result.table

    # Both thermal_condition and thermal_factor_ct stated -> refused
    with pytest.raises(ValueError, match="not both"):
        gen.apply_roof_loads(
            proj, ground_snow_load=3.36, exposure_factor_ce=1.0,
            thermal_condition="unheated", thermal_factor_ct=1.0, risk_category="II",
        )
    # Neither stated -> refused
    with pytest.raises(ValueError, match="no default for C_t"):
        gen.apply_roof_loads(proj, ground_snow_load=3.36, exposure_factor_ce=1.0, risk_category="II")
