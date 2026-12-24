"""
Unit tests for struct_load codes subpackage (ASCE 7 tables, combinations, seismic, wind).
"""

import pytest
from struct_core import Story
from struct_load.codes.asce7_tables import (
    lookup_occupancy,
    get_occupancy_live_load,
    calculate_live_load_reduction,
)
from struct_load.codes.asce7_combinations import generate_asce7_combinations
from struct_load.codes.asce7_seismic import (
    SeismicParameters,
    calculate_seismic_elf,
    approximate_fundamental_period,
    calculate_seismic_response_coefficient,
)
from struct_load.codes.asce7_wind import (
    WindParameters,
    calculate_kz,
    calculate_wind_forces,
)


def test_asce7_occupancy_lookups():
    occ_office = lookup_occupancy("office")
    assert occ_office.key == "office"
    assert occ_office.uniform_psf == 50.0
    assert occ_office.uniform_kpa == 2.40
    assert occ_office.partition_psf == 15.0

    # Test alias
    occ_apartment = lookup_occupancy("apartment")
    assert occ_apartment.key == "residential"

    # Test pressure values
    ll_si = get_occupancy_live_load("office", include_partitions=True, units="kN, m")
    assert ll_si == pytest.approx(2.40 + 0.72, rel=1e-2)

    # 50 + 15 psf, returned in the active pressure unit
    assert get_occupancy_live_load("office", include_partitions=True, units="lbf, ft") == pytest.approx(65.0)
    assert get_occupancy_live_load("office", include_partitions=True, units="kip, ft") == pytest.approx(0.065)
    assert get_occupancy_live_load("office", include_partitions=True, units="kip, in") == pytest.approx(65.0 / 144000.0)


def test_live_load_reduction():
    # Small area (<400 ft2): no reduction
    l_small = calculate_live_load_reduction(L0=50.0, tributary_area=100.0, k_ll=2.0, units="kip, ft")
    assert l_small == 50.0

    # Large area (e.g. 500 ft2, influence area = 1000 ft2) in ft and in^2
    l_red = calculate_live_load_reduction(L0=50.0, tributary_area=500.0, k_ll=2.0, units="kip, ft")
    assert l_red < 50.0
    assert l_red >= 50.0 * 0.50  # Single story min factor 0.50
    l_red_in2 = calculate_live_load_reduction(L0=50.0, tributary_area=500.0 * 144.0, k_ll=2.0, units="kip, in")
    assert l_red_in2 == pytest.approx(l_red)


def test_asce7_combinations_lrfd():
    combs = generate_asce7_combinations(
        dead_case_id="D",
        live_case_id="L",
        wind_case_id="W",
        seismic_case_id="E",
        design_method="LRFD",
        rho=1.0,
        vertical_seismic_effect="omit",
    )
    comb_ids = [c.id for c in combs]
    assert "COMB_1.4D" in comb_ids
    assert "COMB_1.2D+1.6L" in comb_ids
    assert "COMB_1.2D+1.0L+1.0W" in comb_ids
    assert "COMB_1.2D+1.0L+1.0E" in comb_ids
    assert "COMB_0.9D+1.0E" in comb_ids
    assert "COMB_0.9D-1.0E" in comb_ids

    # Check factors on 1.2D + 1.6L
    comb_12_16 = next(c for c in combs if c.id == "COMB_1.2D+1.6L")
    factors_map = {f.case_id: f.factor for f in comb_12_16.factors}
    assert factors_map["D"] == 1.2
    assert factors_map["L"] == 1.6


def test_asce7_seismic_elf():
    params = SeismicParameters(
        sds=0.75,
        sd1=0.40, s1=0.4,
        site_class="D",
        risk_category="II",
        r_factor=8.0,
        importance_factor=1.0,
        system_type="rc_smf",
        method=2,
    )
    from struct_core import Story
    stories = [Story(name="Story1", elevation=3.5), Story(name="Story2", elevation=7.0)]  # 2 stories, 3.5m each
    story_weights = [150.0, 150.0]  # 150 kN per floor

    res = calculate_seismic_elf(stories, story_weights, params, base_elevation=0.0, units="kN, m")
    assert res.base_shear > 0.0
    assert len(res.story_forces) == 2
    # Upper floor force should be greater than or equal to lower floor force
    assert res.story_forces[2] >= res.story_forces[1]
    assert pytest.approx(sum(res.story_forces.values()), rel=1e-2) == res.base_shear

    # Check story shears Vx = sum_{i=x}^n Fi (ASCE 7-22 Eq. 12.8-14)
    assert res.story_shears is not None
    assert pytest.approx(res.story_shears[1], rel=1e-2) == res.base_shear
    assert pytest.approx(res.story_shears[2], rel=1e-2) == res.story_forces[2]


def test_asce7_22_elf_method1_and_method2():
    from struct_load.codes.asce7_seismic import calculate_seismic_response_coefficient

    # Method 2: Short period T = 0.2s <= Ts (0.4 / 1.0 = 0.4s) -> Cs = SDS / (R/Ie) = 1.0 / 8.0 = 0.125
    params_m2 = SeismicParameters(sds=1.00, sd1=0.40, s1=0.4, site_class="D", risk_category="II", r_factor=8.0, importance_factor=1.0, tl=8.0, method=2)
    cs_m2_short = calculate_seismic_response_coefficient(params_m2, 0.2)
    assert cs_m2_short == 0.125

    # Method 2: Moderate period T = 0.8s (Ts < T <= TL) -> Cs = SD1 / (T * (R/Ie)) = 0.40 / (0.8 * 8.0) = 0.0625
    cs_m2_mid = calculate_seismic_response_coefficient(params_m2, 0.8)
    assert cs_m2_mid == 0.0625

    # Method 2: Long period T = 10.0s > TL (8.0s) -> Cs = SD1 * TL / (T^2 * (R/Ie)) = (0.40 * 8.0) / (100 * 8.0) = 0.004
    # But minimum Cs per Eq. (12.8-6) = max(0.044 * 1.0 * 1.0, 0.01) = 0.044
    cs_m2_long = calculate_seismic_response_coefficient(params_m2, 10.0)
    assert cs_m2_long == 0.044
    # TL is a mapped site value: a period above the smallest mapped TL (4 s) needs it
    with pytest.raises(ValueError, match="long-period transition period TL"):
        calculate_seismic_response_coefficient(SeismicParameters(sds=1.00, sd1=0.40, s1=0.4, site_class="D", risk_category="II", system_type="rc_smf", method=2), 10.0)

    # Method 1 (Eq. 12.8-2) needs the multi-period spectrum of Sec 11.4.5.1
    params_m1 = SeismicParameters(sds=1.00, sd1=0.40, s1=0.4, site_class="D", risk_category="II", r_factor=8.0, importance_factor=1.0, method=1)
    with pytest.raises(ValueError, match="multi-period"):
        calculate_seismic_response_coefficient(params_m1, 0.2)

    # Method 1 with custom Sa spectrum dictionary
    custom_spec = {0.0: 0.40, 0.2: 1.20, 0.5: 1.20, 1.0: 0.60, 2.0: 0.30}
    # Sec 12.8.1.1 exception: T = 0.1 s is below the period of maximum Sa -> Sa = 1.20, Cs = 0.15
    params_m1_short = SeismicParameters(
        sds=1.00, sd1=0.40, s1=0.4, site_class="D", risk_category="II", r_factor=8.0, importance_factor=1.0, method=1, sa_spectrum=custom_spec
    )
    assert calculate_seismic_response_coefficient(params_m1_short, 0.1) == pytest.approx(0.15)
    params_m1_spec = SeismicParameters(
        sds=1.00, sd1=0.40, s1=0.4, site_class="D", risk_category="II", r_factor=8.0, importance_factor=1.0, method=1, sa_spectrum=custom_spec
    )
    # At T=1.0s, Sa=0.60 -> Cs = 0.60 / 8.0 = 0.075
    cs_m1_spec = calculate_seismic_response_coefficient(params_m1_spec, 1.0)
    assert cs_m1_spec == 0.075


def test_asce7_22_s1_minimum_and_sds_cap():
    from struct_load.codes.asce7_seismic import (
        calculate_seismic_response_coefficient,
        check_sds_cap_eligibility,
        calculate_cw,
        approximate_fundamental_period,
    )

    # Eq. (12.8-7): When S1 >= 0.6g, Cs >= 0.5 * S1 / (R/Ie)
    # S1 = 0.70g, R = 8.0, Ie = 1.0 -> Cs_min = 0.5 * 0.70 / 8.0 = 0.04375
    params_s1 = SeismicParameters(sds=1.20, sd1=0.50, site_class="D", risk_category="II", s1=0.70, r_factor=8.0, importance_factor=1.0)
    cs_s1 = calculate_seismic_response_coefficient(params_s1, 2.0)
    # Cs basic = 0.50 / (2.0 * 8.0) = 0.03125 < 0.04375
    # Eq. 12.8-6 gives 0.044 * 1.2 * 1 = 0.0528
    assert cs_s1 == pytest.approx(0.0528, rel=1e-12)

    # High S1 scenario where Eq. 12.8-7 governs
    params_s1_gov = SeismicParameters(sds=0.80, sd1=0.40, site_class="D", risk_category="II", s1=0.80, r_factor=5.0, importance_factor=1.0)
    # Eq. 12.8-6: 0.044 * 0.8 * 1.0 = 0.0352
    # Eq. 12.8-7: 0.5 * 0.8 / 5.0 = 0.080
    cs_gov = calculate_seismic_response_coefficient(params_s1_gov, 2.0)
    assert cs_gov == 0.080

    # Section 12.8.1.3 SDS cap test:
    # 3-story building, T = 0.30s <= 0.5s, Site Class C, Risk Cat II, R = 8.0 >= 3.0, rho = 1.0, no irregularities
    params_cap = SeismicParameters(
        sds=1.80,
        sd1=0.40, s1=0.4,
        r_factor=8.0,
        site_class="C",
        risk_category="II",
        apply_sds_cap=True,
        has_irregularities=False,
        redundancy_factor=1.0,
        num_stories=3,
    )
    eligible, reason = check_sds_cap_eligibility(params_cap, period=0.30, num_stories=3)
    assert eligible is True

    # Capped SDS = max(1.0, 0.70 * 1.80) = 1.26
    # Cs = 1.26 / 8.0 = 0.1575
    cs_capped = calculate_seismic_response_coefficient(params_cap, period=0.30, num_stories=3)
    assert cs_capped == 0.1575

    # If Site Class is E, cap is ineligible per Criterion 5
    params_site_e = SeismicParameters(
        sds=1.80, sd1=0.40, s1=0.4, site_class="E", risk_category="II", r_factor=8.0, apply_sds_cap=True, num_stories=3
    )
    eligible_e, _ = check_sds_cap_eligibility(params_site_e, period=0.30, num_stories=3)
    assert eligible_e is False


def test_asce7_22_period_equations():
    from struct_load.codes.asce7_seismic import (
        approximate_fundamental_period,
        calculate_cw,
    )

    # General Eq. (12.8-8): RC frame of 7.0 m
    # Ta = 0.016 * (7.0 / 0.3048)^0.9 = 0.268593 s, hn in ft
    ta_rc = approximate_fundamental_period(7.0, system_type="rc_smf", units="kN, m")
    assert ta_rc == pytest.approx(0.016 * (7.0 / 0.3048) ** 0.9, rel=1e-12) == pytest.approx(0.268593, abs=5e-7)
    # Intermediate and ordinary RC moment frames share the concrete moment-frame coefficients
    assert approximate_fundamental_period(7.0, system_type="rc_imf", units="kN, m") == ta_rc
    assert approximate_fundamental_period(7.0, system_type="rc_omf", units="kN, m") == ta_rc
    # All steel moment frames use Ct = 0.028, x = 0.8
    ta_steel = pytest.approx(0.028 * (7.0 / 0.3048) ** 0.8, rel=1e-12)
    for sys_key in ("steel_smf", "steel_imf", "steel_omf"):
        assert approximate_fundamental_period(7.0, system_type=sys_key, units="kN, m") == ta_steel

    # Alternative Eq. (12.8-9): Ta = 0.1 * N for 4-story frame with average story height >= 3.0m
    ta_n = approximate_fundamental_period(
        14.0, system_type="rc_smf", units="kN, m", num_stories=4, use_story_count_formula=True
    )
    assert ta_n == pytest.approx(0.40, rel=1e-12)
    # Eq. 12.8-9 is limited to moment frames with N <= 12 and average story height >= 3 m
    with pytest.raises(ValueError, match="12.8-9"):
        approximate_fundamental_period(14.0, system_type="rc_shear_wall", units="kN, m", num_stories=4,
                                       use_story_count_formula=True)
    with pytest.raises(ValueError, match="12.8-9"):
        approximate_fundamental_period(10.0, system_type="rc_smf", units="kN, m", num_stories=4,
                                       use_story_count_formula=True)

    # Shear wall Eq. (12.8-10) and Cw Eq. (12.8-11)
    ab = 200.0  # m^2
    walls = [(5.0, 6.0), (5.0, 6.0)]  # Ai = 5 m^2, Di = 6 m
    cw = calculate_cw(ab, walls, hn=20.0)
    assert cw > 0.0
    ta_wall = approximate_fundamental_period(
        20.0, system_type="rc_shear_wall", units="kN, m", cw=cw
    )
    assert ta_wall == pytest.approx(0.0019 / cw ** 0.5 * 20.0 / 0.3048, rel=1e-12)  # hn in ft


def test_asce7_wind():
    from struct_core import Story
    params = WindParameters(basic_wind_speed=40.0, kzt=1.0, ke=1.0, l_over_b=1.0, exposure_category="B")
    stories = [Story(name="Story1", elevation=3.5), Story(name="Story2", elevation=7.0)]
    trib_widths = [5.0, 5.0]
    story_heights = [3.5, 3.5]

    res = calculate_wind_forces(stories, trib_widths, story_heights, params, base_elevation=0.0, units="kN, m")
    assert res.total_base_shear > 0.0
    assert len(res.story_forces) == 2
    # Upper story pressure should be higher due to Kz increasing with height
    assert res.story_pressures[2] >= res.story_pressures[1]

    # Non-zero base_elevation: shifted elevations give identical wind forces (ASCE 7-22 height above base)
    shifted_stories = [Story(name="Story1", elevation=13.5), Story(name="Story2", elevation=17.0)]
    res_shifted = calculate_wind_forces(shifted_stories, trib_widths, story_heights, params, base_elevation=10.0, units="kN, m")
    assert res_shifted.total_base_shear == pytest.approx(res.total_base_shear, rel=1e-12)
    assert res_shifted.story_forces == pytest.approx(res.story_forces, rel=1e-12)

    # Non-zero base_elevation in ELF gives identical seismic forces (ASCE 7-22 §12.8.3)
    s_params = SeismicParameters(sds=0.75, sd1=0.40, s1=0.4, site_class="D", risk_category="II", r_factor=8.0, system_type="rc_smf")
    elf_0 = calculate_seismic_elf(stories, [150.0, 150.0], s_params, base_elevation=0.0, units="kN, m")
    elf_10 = calculate_seismic_elf(shifted_stories, [150.0, 150.0], s_params, base_elevation=10.0, units="kN, m")
    assert elf_10.base_shear == elf_0.base_shear
    assert elf_10.story_forces == elf_0.story_forces


from helpers import make_seismic_criteria

def test_asce7_seismic_design_category():
    from struct_load import seismic_design_category

    # 1. S1 >= 0.75 rule
    assert seismic_design_category(make_seismic_criteria(sds=0.5, sd1=0.2, risk_category="II", importance_factor=1.0, s1=0.80)) == "E"
    assert seismic_design_category(make_seismic_criteria(sds=0.5, sd1=0.2, risk_category="IV", importance_factor=1.5, s1=0.80)) == "F"

    # 2. Category A
    assert seismic_design_category(make_seismic_criteria(sds=0.10, sd1=0.04, risk_category="II", importance_factor=1.0, s1=0.04)) == "A"
    assert seismic_design_category(make_seismic_criteria(sds=0.10, sd1=0.04, risk_category="IV", importance_factor=1.5, s1=0.04)) == "A"

    # 3. Category B / C
    assert seismic_design_category(make_seismic_criteria(sds=0.25, sd1=0.10, risk_category="II", importance_factor=1.0, s1=0.10)) == "B"
    assert seismic_design_category(make_seismic_criteria(sds=0.25, sd1=0.10, risk_category="IV", importance_factor=1.5, s1=0.10)) == "C"

    # 4. Category C / D
    assert seismic_design_category(make_seismic_criteria(sds=0.40, sd1=0.15, risk_category="II", importance_factor=1.0, s1=0.15)) == "C"
    assert seismic_design_category(make_seismic_criteria(sds=0.40, sd1=0.15, risk_category="IV", importance_factor=1.5, s1=0.15)) == "D"

    # 5. Category D (high SDS / SD1)
    assert seismic_design_category(make_seismic_criteria(sds=0.75, sd1=0.40, risk_category="II", importance_factor=1.0, s1=0.40)) == "D"
    assert seismic_design_category(make_seismic_criteria(sds=0.75, sd1=0.40, risk_category="IV", importance_factor=1.5, s1=0.40)) == "D"

    # 6. Governed by SD1 when SDS is lower
    # SDS = 0.25 (B), SD1 = 0.25 (D) -> governing is D
    assert seismic_design_category(make_seismic_criteria(sds=0.25, sd1=0.25, risk_category="II", importance_factor=1.0, s1=0.25)) == "D"


def test_asce7_combinations_ev_and_overstrength():
    from struct_load import generate_asce7_combinations

    # Standard LRFD with SDS = 1.0 -> Ev = 0.2 * 1.0 * D = 0.2 D
    # 1.2D + Ev = 1.4D; 0.9D - Ev = 0.7D
    combs = generate_asce7_combinations(
        dead_case_id="D",
        live_case_id="L",
        seismic_case_id="E",
        design_method="LRFD",
        sds=1.0,
        rho=1.0,
    )
    factors_map = {c.id: {f.case_id: f.factor for f in c.factors} for c in combs}

    # Find the seismic combination with 1.4D
    comb_add = next(c for c in combs if "1.4D" in c.id and "E" in c.id)
    factors_add = {f.case_id: f.factor for f in comb_add.factors}
    assert factors_add["D"] == 1.4
    assert factors_add["E"] == 1.0
    assert factors_add["L"] == 1.0

    # Counteracting seismic combination: 0.9D - Ev = 0.7D
    comb_sub = next(c for c in combs if "0.7D" in c.id)
    factors_sub = {f.case_id: f.factor for f in comb_sub.factors}
    assert factors_sub["D"] == 0.7
    assert abs(factors_sub["E"]) == 1.0

    # SDC B exemption: Ev = 0 even if SDS is high (Section 12.4.2.2 Exception 2a)
    combs_sdc_b = generate_asce7_combinations(
        dead_case_id="D",
        live_case_id="L",
        seismic_case_id="E",
        design_method="LRFD",
        sds=1.0,
        rho=1.0,
        seismic_design_category="B",
    )
    comb_b = next(c for c in combs_sdc_b if "1.2D" in c.id and "E" in c.id)
    factors_b = {f.case_id: f.factor for f in comb_b.factors}
    assert factors_b["D"] == 1.2  # Ev omitted in SDC B

    # Overstrength Omega0 = 3.0 (Section 12.4.3)
    combs_omega = generate_asce7_combinations(
        dead_case_id="D",
        live_case_id="L",
        seismic_case_id="E",
        design_method="LRFD",
        sds=1.0,
        include_overstrength=True,
        omega_0=3.0,
    )
    comb_om = next(c for c in combs_omega if "Em" in c.id or "3" in c.id)
    factors_om = {f.case_id: f.factor for f in comb_om.factors}
    assert factors_om["E"] == 3.0
    assert factors_om["D"] == 1.4

    # ASD combinations with Ev: (1.0 + 0.14 SDS) D and (0.6 - 0.14 SDS) D
    combs_asd = generate_asce7_combinations(
        dead_case_id="D",
        seismic_case_id="E",
        design_method="ASD",
        sds=1.0,
        rho=1.0,
    )
    comb_asd_add = next(c for c in combs_asd if "1.14D" in c.id)
    factors_asd_add = {f.case_id: f.factor for f in comb_asd_add.factors}
    assert factors_asd_add["D"] == 1.14
    assert factors_asd_add["E"] == 0.7


def test_asce7_accidental_torsion_and_amplification():
    from struct_load import (
        TorsionalAmplificationResult,
        calculate_accidental_torsion,
        calculate_torsional_amplification,
    )

    # Base force Fx = 100 kN, building width perpendicular B = 20 m
    # Accidental eccentricity = 0.05 * 20 = 1.0 m -> Mta = 100.0 kN*m
    mta = calculate_accidental_torsion(fx=100.0, perpendicular_dimension=20.0, ax=1.0)
    assert mta == pytest.approx(100.0, rel=1e-12)

    # Full float64 precision (no premature rounding to 3 decimals)
    mta_precise = calculate_accidental_torsion(fx=123.456, perpendicular_dimension=17.89, ax=1.5625)
    assert mta_precise == pytest.approx(1.5625 * 0.05 * 17.89 * 123.456, rel=1e-12)
    assert mta_precise != round(mta_precise, 3)

    # Torsional amplification Ax (Eq. 12.8-15):
    # delta_max = 15, delta_avg = 10 -> Ax = (15 / 12)^2 = 1.5625 (exact, unclamped)
    res = calculate_torsional_amplification(delta_max=15.0, delta_avg=10.0)
    assert isinstance(res, TorsionalAmplificationResult)
    assert res.ax_raw == pytest.approx(1.5625, rel=1e-12)
    assert res.ax == pytest.approx(1.5625, rel=1e-12)
    assert res.clamped == "none"

    # Lower bound: delta_max == delta_avg -> ax_raw = (1/1.2)^2 < 1.0 -> clamped to 1.0
    res_min = calculate_torsional_amplification(delta_max=10.0, delta_avg=10.0)
    assert res_min.ax_raw == pytest.approx((1.0 / 1.2) ** 2, rel=1e-12)
    assert res_min.ax == pytest.approx(1.0, rel=1e-12)
    assert res_min.clamped == "min_1.0"

    # Upper bound: Ax capped at 3.0
    res_max = calculate_torsional_amplification(delta_max=50.0, delta_avg=10.0)
    assert res_max.ax_raw == pytest.approx((50.0 / 12.0) ** 2, rel=1e-12)
    assert res_max.ax == pytest.approx(3.0, rel=1e-12)
    assert res_max.clamped == "max_3.0"

    # Very small positive delta_avg (unit-independent) must not fall back silently to 1.0
    res_tiny = calculate_torsional_amplification(delta_max=1.5e-12, delta_avg=1.0e-12)
    assert res_tiny.ax == pytest.approx(1.5625, rel=1e-12)
    assert res_tiny.clamped == "none"

    # Invalid inputs raise ValueError (no silent clamping or fallbacks)
    with pytest.raises(ValueError, match="delta_avg"):
        calculate_torsional_amplification(delta_max=0.0, delta_avg=0.0)
    with pytest.raises(ValueError, match="delta_avg"):
        calculate_torsional_amplification(delta_max=1.0, delta_avg=-0.5)
    with pytest.raises(ValueError, match="delta_max"):
        calculate_torsional_amplification(delta_max=0.8, delta_avg=1.0)
    with pytest.raises(ValueError):
        calculate_torsional_amplification(delta_max=float("nan"), delta_avg=1.0)

    with pytest.raises(ValueError, match="ax"):
        calculate_accidental_torsion(fx=100.0, perpendicular_dimension=20.0, ax=0.9)
    with pytest.raises(ValueError, match="ax"):
        calculate_accidental_torsion(fx=100.0, perpendicular_dimension=20.0, ax=3.1)
    with pytest.raises(ValueError, match="perpendicular_dimension"):
        calculate_accidental_torsion(fx=100.0, perpendicular_dimension=-5.0, ax=1.0)
    with pytest.raises(ValueError):
        calculate_accidental_torsion(fx=float("inf"), perpendicular_dimension=20.0, ax=1.0)


def test_extreme_twist_reversal_fem3d_model_and_edge_evaluators():
    """
    ASCE 7-22 §12.3.2.1.1 / §12.8.4.3 edge reversal rule:
    When extreme torsional twist pushes one opposing edge against the applied load such that
    Delta_avg <= 0 and delta_avg <= 0, TIR is unbounded (tir=None, tir_unbounded=True, exceeds
    every finite threshold) and Ax caps at 3.0 (ax_clamped='max_3.0_reversal').
    """
    from fem3d.adapters import model_from_core, result_to_core
    from struct_core import (
        AnalysisResult,
        BeamElement,
        ConcreteMaterial,
        Diaphragm,
        LoadPattern,
        NodalMass,
        Node,
        PointLoad,
        Project,
        RectangularSection,
        Story,
        StoryTorsionSummary,
        StructuralModel,
        Support,
        TorsionCaseEvaluation,
        TorsionalIrregularityReport,
        from_json,
        to_json,
    )
    from struct_load import (
        EdgeTirResult,
        TorsionalAmplificationResult,
        evaluate_tir_from_edges,
        evaluate_torsional_amplification_from_edges,
    )

    # Low-level edge evaluator checks across regimes
    e_ok = evaluate_tir_from_edges(0.008, 0.012)
    assert isinstance(e_ok, EdgeTirResult)
    assert e_ok.tir == pytest.approx(1.2, rel=1e-12)
    assert e_ok.tir_unbounded is False

    e_rev = evaluate_tir_from_edges(-0.025, 0.015)
    assert e_rev.tir is None
    assert e_rev.tir_unbounded is True
    assert e_rev.drift_max == pytest.approx(0.025)
    assert e_rev.drift_avg == pytest.approx(-0.005)

    ax_rev = evaluate_torsional_amplification_from_edges(-0.025, 0.015)
    assert isinstance(ax_rev, TorsionalAmplificationResult)
    assert ax_rev.ax == pytest.approx(3.0, rel=1e-12)
    assert ax_rev.ax_raw is None
    assert ax_rev.clamped == "max_3.0_reversal"

    with pytest.raises(ValueError, match="zero"):
        evaluate_tir_from_edges(0.0, 0.0)
    with pytest.raises(ValueError, match="zero"):
        evaluate_torsional_amplification_from_edges(0.0, 0.0)

    # Physical 1-story 3D frame: y in [0, 10] m, stiff X-blade columns clustered near (x=2.5, y=2.0),
    # slender corner columns, heavy mass at y=0, and +X lateral load at Y_F = -0.5 m (past south edge).
    # Because Y_CR (~2.0) lies between y_mid (5.0) and Y_F (-0.5) with small K_theta, the north edge (y=10)
    # displaces strongly in -X so avg edge drift <= 0 and avg edge displacement <= 0.
    coords_bot = [
        (1, 0.0, 0.0, 0.0),
        (2, 5.0, 0.0, 0.0),
        (3, 5.0, 10.0, 0.0),
        (4, 0.0, 10.0, 0.0),
        (5, 2.4, 2.5, 0.0),
        (6, 2.6, 2.5, 0.0),
    ]
    nodes = [Node(id=nid, x=x, y=y, z=z) for nid, x, y, z in coords_bot]
    for nid, x, y, _ in coords_bot:
        m = 20000.0 if y == 0.0 else 100.0
        nodes.append(
            Node(
                id=nid + 10,
                x=x,
                y=y,
                z=3.5,
                added_mass=NodalMass(ux=m, uy=m, uz=m),
            )
        )

    mat = ConcreteMaterial(id="C30", E=25.0e6, nu=0.2, fc=30.0e3)
    sec_corner = RectangularSection(id="COL_SLIM", material_id="C30", b=0.12, h=0.12)
    # Vertical +Z column (roll_angle=0): local 3 aligns with global -X, so I2 (= h*b^3/12) resists X-bending
    sec_core = RectangularSection(id="WALL_CORE", material_id="C30", b=1.80, h=0.15)

    elems = [
        BeamElement(id=f"C{i}", start_node=i, end_node=i + 10, section_id="COL_SLIM")
        for i in (1, 2, 3, 4)
    ] + [
        BeamElement(id=f"W{i}", start_node=i, end_node=i + 10, section_id="WALL_CORE")
        for i in (5, 6)
    ]
    supps = [Support.fixed_3d(i) for i in range(1, 7)]
    diaph = Diaphragm(id="D1", name="Roof", node_ids=[11, 12, 13, 14, 15, 16], axis="z")
    lc = LoadPattern(
        id="EQ_X_ECC_NEGY",
        load_type="seismic",
        direction="x",
        eccentricity_axis="y",
        eccentricity_sign=-1,
        eccentricity_ratio=0.05,
        # Apply Fx = +100 kN at y=0 with accidental moment for -0.5 m shift: Mz = +0.5 * 100 = +50 kN*m
        point_loads=[PointLoad(node_id=11, fx=50.0, mz=25.0), PointLoad(node_id=12, fx=50.0, mz=25.0)],
    )
    model = StructuralModel(
        dimension="3D",
        vertical_axis="z",

        base_elevation=0.0,
        stories=[Story(name="Roof", elevation=3.5)],
        nodes=nodes,
        supports=supps,
        materials=[mat],
        sections=[sec_corner, sec_core],
        elements=elems,
        diaphragms=[diaph],
        load_patterns=[lc],
    )
    proj = Project(model=model, units="kN, m")

    s = model_from_core(proj, pattern_id="EQ_X_ECC_NEGY", include_self_weight=False)
    s.solve()
    res = result_to_core(s)
    ux_south = float(res.node_results[11].displacement.ux)
    ux_north = float(res.node_results[14].displacement.ux)
    assert ux_south > 0.0
    assert ux_north < 0.0
    assert 0.5 * (ux_south + ux_north) < 0.0  # extreme twist reversal: delta_avg < 0

    tir_res = evaluate_tir_from_edges(ux_south, ux_north)
    ax_res = evaluate_torsional_amplification_from_edges(ux_south, ux_north)
    assert tir_res.tir is None
    assert tir_res.tir_unbounded is True
    assert ax_res.ax == pytest.approx(3.0, rel=1e-12)
    assert ax_res.ax_raw is None
    assert ax_res.clamped == "max_3.0_reversal"

    ev = TorsionCaseEvaluation(
        story_name="Roof",
        diaphragm_id="D1",
        elevation=3.5,
        direction="x",
        shift_axis="y",
        shift_sign=-1,
        pattern_id="EQ_X_ECC_NEGY",
        perpendicular_dimension=10.0,
        eccentricity_ratio=0.05,
        story_force=100.0,
        accidental_moment_unamplified=50.0,
        drift_edge_min=ux_south,
        drift_edge_max=ux_north,
        drift_max=tir_res.drift_max,
        drift_avg=tir_res.drift_avg,
        tir=tir_res.tir,
        tir_unbounded=tir_res.tir_unbounded,
        disp_edge_min=ux_south,
        disp_edge_max=ux_north,
        disp_max=tir_res.drift_max,
        disp_avg=tir_res.drift_avg,
        ax_raw=ax_res.ax_raw,
        ax=ax_res.ax,
        ax_clamped=ax_res.clamped,
        accidental_moment_amplified=50.0 * ax_res.ax,
    )
    summary = StoryTorsionSummary(
        story_name="Roof",
        diaphragm_id="D1",
        elevation=3.5,
        direction="x",
        perpendicular_dimension=10.0,
        tir_pos=1.3,
        tir_neg=None,
        tir_max=None,
        tir_unbounded=True,
        ax_pos=1.0,
        ax_neg=3.0,
        ax_max=3.0,
        ax_applied=True,
    )
    report = TorsionalIrregularityReport(
        status="evaluated",
        status_reason="Extreme torsional twist reversal (Delta_avg < 0) on single-story eccentric frame.",
        torsion_mode="auto",
        seismic_design_category="D",
        type_1_status="irregular",
        tir_x=None,
        tir_y=None,
        tir_max=None,
        tir_unbounded=True,
        tir_gt_1_2=True,
        tir_gt_1_4=True,
        tir_gt_1_4_both_directions_at_any_level=False,
        tir_gt_1_6=True,
        accidental_torsion_required=True,
        accidental_torsion_included=True,
        ax_amplification_required=True,
        ax_amplification_applied=True,
        ax_max=3.0,
        story_summaries=[summary],
        evaluations=[ev],
    )
    ar = AnalysisResult(analysis_case_id="EQ_X_ECC_NEGY", torsion_report=report)
    assert from_json(AnalysisResult, to_json(ar)).torsion_report == report


# ASCE 7-22 Table 12.12-1 (p. 134), typed from the rendered table: row -> Risk Category -> Delta_a / h_sx
_TABLE_12_12_1 = {
    "four_stories_or_less": {"I": 0.025, "II": 0.025, "III": 0.020, "IV": 0.015},
    "masonry_cantilever_shear_wall": {"I": 0.010, "II": 0.010, "III": 0.010, "IV": 0.010},
    "other_masonry_shear_wall": {"I": 0.007, "II": 0.007, "III": 0.007, "IV": 0.007},
    "all_other": {"I": 0.020, "II": 0.020, "III": 0.015, "IV": 0.010},
}


@pytest.mark.parametrize("row,rc", [(row, rc) for row in _TABLE_12_12_1 for rc in ("I", "II", "III", "IV")])
def test_table_12_12_1_allowable_drift_ratio(row, rc):
    from struct_load import allowable_story_drift, allowable_story_drift_ratio

    assert allowable_story_drift_ratio(row, rc) == _TABLE_12_12_1[row][rc]
    # Delta_a = ratio * h_sx (no rounding)
    assert allowable_story_drift(3500.0, rc, row, "rc_smf", None, 1.0) == pytest.approx(
        _TABLE_12_12_1[row][rc] * 3500.0, rel=1e-15)


def test_table_12_12_1_closed_rows_and_required_risk_category():
    from struct_load import DRIFT_LIMIT_STRUCTURE_TYPES, allowable_story_drift_ratio

    assert DRIFT_LIMIT_STRUCTURE_TYPES == tuple(_TABLE_12_12_1)
    for bad_row in ("cantilever", "other", "4_stories_or_less", "All_Other"):
        with pytest.raises(ValueError, match="Table 12.12-1 structure type"):
            allowable_story_drift_ratio(bad_row, "II")
    with pytest.raises(ValueError, match="Risk Category"):
        allowable_story_drift_ratio("all_other", "V")
    with pytest.raises(TypeError):
        allowable_story_drift_ratio("all_other")  # risk category is required


def test_design_story_drift_is_exact_and_needs_ie():
    from struct_load import calculate_design_story_drift

    # Delta = Cd (delta_top - delta_bot) / Ie (Eq. 12.8-16 with delta_di = 0, §12.8.6.5): 5.5 * 0.0123457 / 1.25
    assert calculate_design_story_drift(0.0234567, 0.0111110, 5.5, 1.25) == pytest.approx(
        5.5 * 0.0123457 / 1.25, rel=1e-12)
    assert calculate_design_story_drift(25.0, 15.0, 5.5, 1.0) == 55.0
    with pytest.raises(TypeError):
        calculate_design_story_drift(25.0, 15.0, 5.5)  # Ie is required
    for ie in (0.0, -1.0):
        with pytest.raises(ValueError, match="Ie must be positive"):
            calculate_design_story_drift(25.0, 15.0, 5.5, ie)


def _factor_sets(combs):
    return [{f.case_id: f.factor for f in c.factors} for c in combs]


def test_asce7_22_seismic_combinations_include_both_senses_of_e():
    # Section 2.3.6 combination 6 must be checked for +E and -E (non-symmetric frames)
    combs = generate_asce7_combinations(
        dead_case_id="D", live_case_id="L", seismic_case_id="E", design_method="LRFD", sds=1.0, rho=1.0
    )
    sets = _factor_sets(combs)
    assert {"D": 1.4, "L": 1.0, "E": 1.0} in sets
    assert {"D": 1.4, "L": 1.0, "E": -1.0} in sets
    assert {"D": 0.7, "E": 1.0} in sets
    assert {"D": 0.7, "E": -1.0} in sets


def test_asce7_22_snow_load_factors():
    combs = generate_asce7_combinations(
        dead_case_id="D", live_case_id="L", snow_case_id="S", wind_case_id="W",
        seismic_case_id="E", design_method="LRFD", rho=1.0, vertical_seismic_effect="omit",
    )
    sets = _factor_sets(combs)
    assert {"D": 1.2, "L": 1.6, "S": 0.3} in sets          # 2a: 0.3S
    assert {"D": 1.2, "S": 1.0, "L": 1.0} in sets          # 3a: 1.0S + L
    assert {"D": 1.2, "S": 1.0, "W": 0.5} in sets          # 3a: 1.0S + 0.5W
    assert {"D": 1.2, "W": -1.0, "L": 1.0, "S": 0.3} in sets  # 4a with reversed wind
    assert {"D": 1.2, "E": -1.0, "L": 1.0, "S": 0.15} in sets  # 6: 0.15S
    # No ASCE 7-16 snow factors remain
    assert not any(s.get("S") in (0.5, 1.6, 0.2) for s in sets)


def test_asce7_22_asd_seismic_and_snow_combinations():
    combs = generate_asce7_combinations(
        dead_case_id="D", live_case_id="L", snow_case_id="S", seismic_case_id="E",
        design_method="ASD", sds=1.0, rho=1.0,
    )
    sets = _factor_sets(combs)
    assert {"D": 1.0, "S": 0.7} in sets                                  # 3a
    assert {"D": 1.0, "L": 0.75, "S": 0.525} in sets                     # 4a
    assert {"D": 1.14, "E": -0.7} in sets                                 # 8
    assert {"D": 1.105, "E": 0.525, "L": 0.75, "S": 0.1} in sets          # 9
    assert {"D": 0.46, "E": -0.7} in sets                                 # 10


def test_asce7_overstrength_requires_omega_0():
    with pytest.raises(ValueError):
        generate_asce7_combinations(dead_case_id="D", seismic_case_id="E", include_overstrength=True)


def test_asce7_22_table_12_2_1_and_drift_stability_limits():
    from struct_load import (allowable_story_drift, max_stability_coefficient, seismic_system_coefficients,
                             stability_coefficient)

    assert seismic_system_coefficients("rc_smf") == (8.0, 3.0, 5.5)
    assert seismic_system_coefficients("rc_imf") == (5.0, 3.0, 4.5)
    assert seismic_system_coefficients("rc_omf") == (3.0, 3.0, 2.5)
    with pytest.raises(ValueError):
        seismic_system_coefficients("rc_shear_wall_unknown")

    # Table 12.12-1 "all other structures", Risk Category II: 0.020 hsx; SMF in SDC D: / rho (12.12.1.1)
    assert allowable_story_drift(3500.0, "II", "all_other", "rc_smf", "D", 1.3) == pytest.approx(0.020 * 3500.0 / 1.3)
    # the system, the SDC, and rho are required (no default system or rho; RESULTS_QUESTIONS_PLAN.md R2b, A4)
    with pytest.raises(TypeError):
        allowable_story_drift(3500.0, "II", "all_other")
    with pytest.raises(TypeError):
        allowable_story_drift(3500.0, "II", "all_other", "rc_smf", "D")
    assert allowable_story_drift(3500.0, "II", "all_other", "rc_smf", "C", 1.3) == pytest.approx(0.020 * 3500.0)
    assert allowable_story_drift(3500.0, "IV", "all_other", "rc_imf", "D", 1.0) == pytest.approx(0.010 * 3500.0)

    # Eq. 12.8-18 and 12.8-19
    assert stability_coefficient(px=1000.0, delta_xe=10.0, vx=100.0, story_height=3500.0) == pytest.approx(10000.0 / 350000.0)
    assert max_stability_coefficient(4.5) == pytest.approx(0.5 / 4.5)
    assert max_stability_coefficient(1.5) == pytest.approx(0.25)
    assert max_stability_coefficient(5.5) == pytest.approx(0.10)  # 0.091 < 0.10: need not be taken less than 0.10


def test_asce7_22_kz_matches_table_26_10_1():
    # Table 26.10-1 values (Exposure B/C/D at 15, 30, 100 ft)
    for z_ft, kz_b, kz_c, kz_d in ((15.0, 0.57, 0.85, 1.03), (30.0, 0.70, 0.98, 1.16), (100.0, 0.95, 1.26, 1.43)):
        assert calculate_kz(z_ft, "B", units="lbf, ft") == pytest.approx(kz_b, abs=0.015)
        assert calculate_kz(z_ft, "C", units="lbf, ft") == pytest.approx(kz_c, abs=0.015)
        assert calculate_kz(z_ft, "D", units="lbf, ft") == pytest.approx(kz_d, abs=0.015)


def test_wind_leeward_uses_qh_and_l_over_b():
    from struct_load.codes.asce7_wind import leeward_wall_cp

    assert leeward_wall_cp(1.0) == -0.5 and leeward_wall_cp(2.0) == pytest.approx(-0.3)
    assert leeward_wall_cp(3.0) == pytest.approx(-0.25) and leeward_wall_cp(5.0) == -0.2

    # Two levels: the leeward pressure is the same at both (qh), so the level difference is windward only
    params = WindParameters(basic_wind_speed=115.0, kzt=1.0, ke=1.0, l_over_b=2.0, exposure_category="C")
    stories = [Story(name="Story1", elevation=12.0), Story(name="Story2", elevation=24.0)]
    res = calculate_wind_forces(stories, [20.0, 20.0], [12.0, 12.0], params, base_elevation=0.0, units="lbf, ft")
    q = lambda z: 0.00256 * calculate_kz(z, "C", units="lbf, ft") * 115.0 ** 2
    leeward = q(24.0) * 0.85 * 0.85 * 0.3
    assert res.story_pressures[1] == pytest.approx(q(12.0) * 0.85 * 0.85 * 0.8 + leeward, abs=1e-3)
    assert res.story_pressures[2] == pytest.approx(q(24.0) * 0.85 * 0.85 * 0.8 + leeward, abs=1e-3)

    # kip-ft models receive ksf pressures and kip forces
    res_kip = calculate_wind_forces(stories, [20.0, 20.0], [12.0, 12.0], params, base_elevation=0.0, units="kip, ft")
    assert res_kip.total_base_shear == pytest.approx(res.total_base_shear / 1000.0, rel=1e-3)


def test_partition_weight_case_for_seismic_weight():
    from helpers import build_3d_frame_model
    from struct_core import Project, Metadata
    from struct_load import LoadGenerator, calculate_mass_source

    project = Project(units="kN, m", model=build_3d_frame_model(), metadata=Metadata(title="t"))
    gen = LoadGenerator(units="kN, m")
    gen.apply_gravity_loads(project, occupancy="office", superimposed_dead=1.5)
    case = next(lc for lc in project.model.load_patterns if lc.id == "PartitionWeight")
    assert case.element_loads and all(dl.wz < 0.0 for dl in case.element_loads)
    from struct_load import create_asce7_mass_source

    ms = create_asce7_mass_source(project)
    assert any(f.pattern_id == "PartitionWeight" and f.factor == 1.0 for f in ms.factors)
    # Not part of any load combination
    combs = gen.generate_combinations(project)
    assert not any(f.case_id == "PartitionWeight" for c in combs for f in c.factors)
    # Residential: no partition allowance, no partition weight case
    project2 = Project(units="kN, m", model=build_3d_frame_model(), metadata=Metadata(title="t"))
    gen.apply_gravity_loads(project2, occupancy="residential", superimposed_dead=1.5)
    assert all(lc.id != "PartitionWeight" for lc in project2.model.load_patterns)


def test_seismic_coefficients_follow_the_system_and_risk_category():
    """R from Table 12.2-1 and Ie from Table 1.5-2 unless given."""
    assert SeismicParameters(sds=1.0, sd1=0.5, s1=0.4, site_class="D", risk_category="II", system_type="rc_imf").r_factor == 5.0
    assert SeismicParameters(sds=1.0, sd1=0.5, s1=0.4, site_class="D", system_type="rc_smf", risk_category="IV").importance_factor == 1.5
    given = SeismicParameters(sds=1.0, sd1=0.5, s1=0.4, site_class="D", risk_category="II", system_type="rc_imf", r_factor=4.0, importance_factor=1.25)
    assert (given.r_factor, given.importance_factor) == (4.0, 1.25)
    with pytest.raises(ValueError):
        SeismicParameters(sds=1.0, sd1=0.5, s1=0.4, site_class="D", risk_category="II", system_type="all_other")  # no tabulated R: give r_factor
    with pytest.raises(ValueError):
        SeismicParameters(sds=1.0, sd1=0.5, s1=0.4, site_class="D", risk_category="II")  # no system and no R: raises


def test_m2_required_units_and_seismic_parameters():
    from struct_load.codes.asce7_wind import calculate_kz, calculate_wind_forces
    from struct_load.codes.asce7_seismic import approximate_fundamental_period, calculate_seismic_elf, SeismicParameters
    from struct_load.codes.asce7_snow import calculate_flat_roof_snow_load, calculate_roof_live_load
    from struct_load.codes.asce7_tables import get_occupancy_live_load, calculate_live_load_reduction

    # Missing units must raise TypeError on all 8 public functions
    with pytest.raises(TypeError):
        calculate_kz(z=10.0)
    with pytest.raises(TypeError):
        calculate_wind_forces(height=20.0, width=10.0, length=15.0, v=115.0)
    with pytest.raises(TypeError):
        approximate_fundamental_period(total_height=15.0)
    from struct_core import Story
    with pytest.raises(TypeError):
        calculate_seismic_elf(
            stories=[Story(name="Story1", elevation=3.0), Story(name="Story2", elevation=6.0)],
            story_weights=[100.0, 100.0],
            params=SeismicParameters(sds=1.0, sd1=0.4, s1=0.4, site_class='D', risk_category='II', r_factor=8.0),
            base_elevation=0.0,
        )
    # Missing base_elevation must also raise TypeError (no default of 0)
    with pytest.raises(TypeError):
        calculate_seismic_elf(
            stories=[Story(name="Story1", elevation=3.0)],
            story_weights=[100.0],
            params=SeismicParameters(sds=1.0, sd1=0.4, s1=0.4, site_class='D', risk_category='II', r_factor=8.0),
            units="kN, m",
        )
    with pytest.raises(TypeError):
        calculate_flat_roof_snow_load(pg=1.5)
    with pytest.raises(TypeError):
        calculate_roof_live_load(roof_slope=5.0)
    with pytest.raises(TypeError):
        get_occupancy_live_load('office')
    with pytest.raises(TypeError):
        calculate_live_load_reduction(lo=50.0, ai=500.0)

    # The site class is optional: only the Sec 12.8.1.3 SDS cap needs it (tests/test_seismic_criteria.py)
    assert SeismicParameters(sds=1.0, sd1=0.6, s1=0.4, risk_category='II', r_factor=8.0).site_class is None

    # Missing system and R raises ValueError
    with pytest.raises(ValueError, match='system_type is required'):
        SeismicParameters(sds=1.0, sd1=0.6, s1=0.4, site_class='D', risk_category='II')
