"""SDC, Table 12.2-1 limitations, and the per-direction builder from struct_core.SeismicCriteria
(struct_core/SEISMIC_PARAMETERS_PLAN.md M1). Expected values come from the ASCE 7-22 pages, rendered and read:
Tables 11.6-1 and 11.6-2 and §11.6 (p. 108), Table 1.5-2 (p. 5), Table 12.2-1 (pp. 112-114)."""

import pytest
from struct_core import SeismicCriteria

from struct_load import (
    SEISMIC_SYSTEM_COEFFICIENTS,
    SYSTEM_HEIGHT_LIMITS,
    check_sds_cap_eligibility,
    seismic_design_category,
    seismic_importance_factor,
    seismic_parameters,
    seismic_system_coefficients,
    system_limitations,
)
from struct_core import parse_units
from helpers import elf_parameters

SMF = dict(system_type="rc_smf", r_factor=8.0, omega_0=3.0, cd=5.5, redundancy_factor=1.3)
IMF = dict(system_type="rc_imf", r_factor=5.0, omega_0=3.0, cd=4.5, redundancy_factor=1.0)


def _criteria(sds=1.0, sd1=0.6, s1=0.5, risk_category="II", importance_factor=1.0, systems=None, site_class=None):
    site = {"sds": sds, "sd1": sd1, "s1": s1, "site_class": site_class}
    systems = systems if systems is not None else {"x": SMF, "y": IMF}
    paths = [f"site.{k}" for k, v in site.items() if v is not None]
    paths += [k for k, v in (("risk_category", risk_category), ("importance_factor", importance_factor)) if v]
    paths += [f"systems.{d}.{k}" for d, s in systems.items() for k, v in s.items() if v is not None]
    return SeismicCriteria(
        site=site, risk_category=risk_category, importance_factor=importance_factor, systems=systems,
        sources={p: {"kind": "user", "reference": "user"} for p in paths},
    )


# --- Seismic Design Category, ASCE 7-22 §11.6, Tables 11.6-1 and 11.6-2 (p. 108) ---

@pytest.mark.parametrize("sds, sd1, s1, rc, ie, expected", [
    (0.50, 0.05, 0.10, "II", 1.0, "D"),    # Table 11.6-1: 0.50 <= S_DS -> D
    (0.49, 0.13, 0.10, "II", 1.0, "C"),    # 11.6-1: 0.33 <= 0.49 < 0.50 -> C; 11.6-2: 0.067 <= 0.13 < 0.133 -> B
    (0.10, 0.067, 0.05, "IV", 1.5, "C"),   # 11.6-2 IV: 0.067 <= S_D1 < 0.133 -> C; 11.6-1: S_DS < 0.167 -> A
    (0.10, 0.066, 0.05, "IV", 1.5, "A"),   # both tables below their first bound -> A
    (0.50, 0.30, 0.75, "II", 1.0, "E"),    # §11.6: S_1 >= 0.75, Risk Category I to III -> E
    (0.50, 0.30, 0.75, "IV", 1.5, "F"),    # §11.6: S_1 >= 0.75, Risk Category IV -> F
    (0.50, 0.30, 0.74, "II", 1.0, "D"),    # S_1 < 0.75: the tables govern
    (0.10, 0.25, 0.20, "IV", 1.5, "D"),    # 11.6-2 IV, 0.20 <= S_D1: printed cell blank, D (see the module note)
    (0.25, 0.05, 0.10, "III", 1.25, "B"),  # 11.6-1, I/II/III column: 0.167 <= 0.25 < 0.33 -> B
])
def test_sdc_at_table_boundaries(sds, sd1, s1, rc, ie, expected):
    assert seismic_design_category(_criteria(sds, sd1, s1, rc, ie)) == expected


def test_sdc_column_from_importance_factor_without_risk_category():
    # Table 1.5-2: I_e = 1.50 only for Risk Category IV. S_DS = 0.25: column IV -> C, column I to III -> B.
    assert seismic_design_category(_criteria(0.25, 0.05, 0.10, None, 1.5)) == "C"
    assert seismic_design_category(_criteria(0.25, 0.05, 0.10, None, 1.0)) == "B"


def test_sdc_needs_s1():
    with pytest.raises(ValueError, match="needs S_1"):
        seismic_design_category(_criteria(s1=None))


def test_determine_sdc_was_removed_and_site_none_refused():
    import struct_load

    assert not hasattr(struct_load, "determine_seismic_design_category")
    no_site = SeismicCriteria(
        site=None,
        risk_category="II",
        importance_factor=1.0,
        systems={"x": SMF},
        sources={
            "site": {"kind": "user", "reference": "site values not given"},
            "risk_category": {"kind": "user", "reference": "user"},
            "importance_factor": {"kind": "user", "reference": "user"},
            **{f"systems.x.{k}": {"kind": "user", "reference": "user"} for k in SMF},
        },
    )
    with pytest.raises(ValueError, match="criteria.site"):
        seismic_design_category(no_site)
    from struct_core import seismic_parameters_from_criteria

    with pytest.raises(ValueError, match=r"seismic_criteria\.site\.sds is not set"):
        seismic_parameters_from_criteria(no_site, "x")


# --- Table 1.5-2 (p. 5) and Table 12.2-1 (pp. 112-113) ---

@pytest.mark.parametrize("rc, ie", [("I", 1.00), ("II", 1.00), ("III", 1.25), ("IV", 1.50)])
def test_importance_factor_table_1_5_2(rc, ie):
    assert seismic_importance_factor(rc) == ie


@pytest.mark.parametrize("system, coefficients", [
    ("rc_smf", (8.0, 3.0, 5.5)),      # C.5
    ("rc_imf", (5.0, 3.0, 4.5)),      # C.6
    ("rc_omf", (3.0, 3.0, 2.5)),      # C.7
    ("steel_smf", (8.0, 3.0, 5.5)),   # C.1
    ("steel_imf", (4.5, 3.0, 4.0)),   # C.3
    ("steel_omf", (3.5, 3.0, 3.0)),   # C.4
    ("steel_ebf", (8.0, 2.0, 4.0)),   # B.1
    ("steel_brbf", (8.0, 2.5, 5.0)),  # B.26
])
def test_r_omega_cd_of_table_12_2_1(system, coefficients):
    assert seismic_system_coefficients(system) == coefficients


@pytest.mark.parametrize("system, row, statuses", [
    ("rc_smf", "C.5", ("not_limited", "not_limited", "not_limited", "not_limited", "not_limited")),
    ("rc_imf", "C.6", ("not_limited", "not_limited", "not_permitted", "not_permitted", "not_permitted")),
    ("rc_omf", "C.7", ("not_limited", "not_permitted", "not_permitted", "not_permitted", "not_permitted")),
])
def test_concrete_moment_frame_limitations(system, row, statuses):
    for sdc, status in zip("BCDEF", statuses):
        limitation = system_limitations(system, sdc)
        assert (limitation.table_row, limitation.status, limitation.footnote) == (row, status, None)
    assert limitation.reference == f"ASCE 7-22 Table 12.2-1 row {row} (p. 113)"


def test_sdc_a_is_outside_table_12_2_1():
    # §11.7 (p. 108): SDC A structures need only comply with §1.4; the table has no SDC A column.
    assert system_limitations("rc_omf", "A").status == "not_applicable"


def test_steel_imf_height_limit_with_footnote_k():
    # C.3, SDC D: 35 ft with footnote k (§12.2.5.7); E: NP with footnote k.
    within = system_limitations("steel_imf", "D", 30.0, units="kip, ft")
    assert (within.status, within.height_limit_ft, within.within_height_limit) == ("height_limit", 35.0, True)
    assert (within.footnote, within.footnote_clause) == ("k", "§12.2.5.7")
    over = system_limitations("steel_imf", "d", 12.0, units="kN, m")  # 12 m = 39.37 ft > 35 ft
    assert over.hn_ft == pytest.approx(12.0 / 0.3048)
    assert over.within_height_limit is False
    assert (system_limitations("steel_imf", "E").status, system_limitations("steel_imf", "E").footnote) == (
        "not_permitted", "k")


def test_braced_frame_height_limits_and_column_footnotes():
    # B.26: SDC D and E 160 ft (column footnote e), SDC F 100 ft (footnote f), both §12.2.5.4; B.1 the same.
    for system in ("steel_brbf", "steel_ebf"):
        d, f = system_limitations(system, "D"), system_limitations(system, "F")
        assert (d.height_limit_ft, d.footnote, d.footnote_clause) == (160.0, "e", "§12.2.5.4")
        assert (f.height_limit_ft, f.footnote, f.within_height_limit) == (100.0, "f", None)
    assert system_limitations("steel_omf", "D").footnote_clause == "§12.2.5.6"  # C.4, footnote l


def test_limitation_inputs_are_checked():
    with pytest.raises(ValueError, match="units"):
        system_limitations("rc_smf", "D", 100.0)
    with pytest.raises(ValueError, match="no Table 12.2-1 limitations"):
        system_limitations("all_other", "D")
    with pytest.raises(ValueError, match="A to F"):
        system_limitations("rc_smf", "G")


def test_height_limit_table_covers_every_tabulated_system():
    assert set(SYSTEM_HEIGHT_LIMITS) == set(SEISMIC_SYSTEM_COEFFICIENTS)


# --- Per-direction SeismicParameters (plan D1, D2) ---

def _definition(criteria, direction):
    """The parameters of a seismic definition filled from ``criteria`` (struct_core.seismic_parameters_from_criteria)."""
    from struct_core import SeismicDesignParameters, seismic_parameters_from_criteria

    return SeismicDesignParameters(**seismic_parameters_from_criteria(criteria, direction))


def test_builder_gives_each_definition_its_own_values():
    """D27 S3a: SeismicParameters come from the definition's parameters (one per direction), never the criteria."""
    criteria = _criteria()
    px, py = seismic_parameters(_definition(criteria, "x")), seismic_parameters(_definition(criteria, "y"), method=2)
    assert (px.r_factor, px.system_type) == (8.0, "rc_smf")
    assert (py.r_factor, py.system_type) == (5.0, "rc_imf")
    assert (px.sds, px.sd1, px.s1, px.importance_factor) == (1.0, 0.6, 0.5, 1.0)


def test_builder_refuses_seismic_values_and_missing_directions():
    criteria = _criteria(systems={"x": SMF})
    with pytest.raises(ValueError, match="not run options"):
        seismic_parameters(_definition(criteria, "x"), r_factor=5.0)
    with pytest.raises(ValueError, match="not run options"):
        seismic_parameters(_definition(criteria, "x"), apply_sds_cap=True)  # needs site class, Risk Category, rho
    with pytest.raises(ValueError, match=r"systems\.y\.system_type is not set"):
        _definition(criteria, "y")
    with pytest.raises(ValueError, match="'x' or 'y'"):
        _definition(criteria, "z")
    with pytest.raises(ValueError, match="SeismicDesignParameters"):
        seismic_parameters(criteria)


def test_site_class_is_needed_only_by_the_sds_cap():
    from struct_load.codes.asce7_seismic import SeismicParameters

    params = SeismicParameters(sds=1.0, sd1=0.6, risk_category="II", system_type="rc_imf", r_factor=5.0,
                               importance_factor=1.0, redundancy_factor=1.0, apply_sds_cap=True, num_stories=3)
    assert params.site_class is None
    with pytest.raises(ValueError, match="Item 5"):
        check_sds_cap_eligibility(params, period=0.4)
    capped = SeismicParameters(sds=1.0, sd1=0.6, risk_category="II", system_type="rc_imf", r_factor=5.0,
                               importance_factor=1.0, redundancy_factor=1.0, site_class="D", num_stories=3)
    assert check_sds_cap_eligibility(capped, period=0.4)[0] is True  # rho = 1.0, R = 5, Risk Category II


def test_elf_uses_per_direction_systems_and_writes_elf_record_and_refuses_missing_criteria():
    """Hand calculation (ASCE 7-22 §12.8.1.1, p. 124; Table 12.2-1, p. 113):
    3D frame, W = 1000 kip each direction, S_DS = 1.0, S_D1 = 0.6, S_1 = 0.5, I_e = 1.0, T_a = 0.5 s:
      - X (rc_smf, R=8, C_d=5.5): C_s = 1.0/8 = 0.125 <= 0.6/(0.5*8) = 0.15 -> V_x = 125 kip
      - Y (rc_imf, R=5, C_d=4.5): C_s = 1.0/5 = 0.20  <= 0.6/(0.5*5) = 0.24 -> V_y = 200 kip
    """
    from struct_core import BeamElement, ElasticMaterial, NodalMass, Node, Project, RectangularSection, Story, StructuralModel, Support, parse_units
    from struct_load import LoadGenerator

    hn_ft = (0.5 / 0.016) ** (1.0 / 0.9)  # Ta = 0.016 * hn^0.9 = 0.5 s
    u = parse_units("kip, ft")
    m_node = (1000.0 / 4.0) / (u.consistent_mass_factor * u.gravity_acceleration)
    nodes = [
        Node(id=1, x=0.0, y=0.0, z=0.0), Node(id=2, x=20.0, y=0.0, z=0.0),
        Node(id=3, x=20.0, y=20.0, z=0.0), Node(id=4, x=0.0, y=20.0, z=0.0),
        Node(id=5, x=0.0, y=0.0, z=hn_ft, added_mass=NodalMass(ux=m_node, uy=m_node)),
        Node(id=6, x=20.0, y=0.0, z=hn_ft, added_mass=NodalMass(ux=m_node, uy=m_node)),
        Node(id=7, x=20.0, y=20.0, z=hn_ft, added_mass=NodalMass(ux=m_node, uy=m_node)),
        Node(id=8, x=0.0, y=20.0, z=hn_ft, added_mass=NodalMass(ux=m_node, uy=m_node)),
    ]
    mat = ElasticMaterial(id="M", E=500000.0, nu=0.2, unit_weight=0.0, rho=0.0)
    sec = RectangularSection(id="S", material_id="M", b=1.0, h=1.0)
    elems = [BeamElement(id=f"C{i}", start_node=i, end_node=i + 4, section_id="S") for i in (1, 2, 3, 4)]
    model = StructuralModel(
        dimension="3D", vertical_axis="z",
        nodes=nodes, elements=elems, materials=[mat], sections=[sec],
        supports=[Support.fixed_3d(i) for i in (1, 2, 3, 4)],
        base_elevation=0.0, stories=[Story(name="Roof", elevation=hn_ft)],
    )
    gen = LoadGenerator(units="kip, ft")
    proj = Project(model=model, units="kip, ft")
    with pytest.raises(ValueError, match=r"needs the seismic parameters of direction\(s\) \['x', 'y'\]"):
        gen.apply_lateral_seismic(proj, parameters={}, direction="both")

    proj.seismic_criteria = _criteria(sds=1.0, sd1=0.6, s1=0.5, risk_category="II", importance_factor=1.0)
    cases, elf_by_dir = gen.apply_lateral_seismic(proj, parameters=elf_parameters(proj), direction="both", distribution="uniform")
    assert elf_by_dir["x"].cs == pytest.approx(0.125, rel=1e-6)
    assert elf_by_dir["x"].base_shear == pytest.approx(125.0, rel=1e-4)
    assert elf_by_dir["y"].cs == pytest.approx(0.20, rel=1e-6)
    assert elf_by_dir["y"].base_shear == pytest.approx(200.0, rel=1e-4)

    cx, cy = cases
    assert cx.elf_record.direction == "x" and cy.elf_record.direction == "y"
    assert cx.elf_record.source == "struct_load"
    # D27 S3b: the record holds the definition only; V is returned in the StoryForceResult (above)
    assert set(cx.elf_record.model_dump()) == {"direction", "source", "base_case_id", "inputs", "program_values"}

    # D27 S3a: the procedure reads the pattern's parameters, never the criteria: R = 4 on X doubles V_x
    params = elf_parameters(proj)
    params["x"] = params["x"].model_copy(update={"r_factor": 4.0})
    _, elf_r4 = LoadGenerator(units="kip, ft").apply_lateral_seismic(
        proj, parameters=params, direction="x", distribution="uniform", seismic_case_id="EQ_R4")
    assert elf_r4.base_shear == pytest.approx(250.0, rel=1e-4)


def _m2a_3d_load_project(*, sds=1.0, sd1=0.6, s1=0.5, rho_x=1.3, rho_y=1.0, sys_x="rc_smf", sys_y="rc_imf", site=True, vse=None):
    from struct_core import LoadPattern, Project, StructuralModel

    if site:
        crit = _criteria(
            sds=sds, sd1=sd1, s1=s1, risk_category="II", importance_factor=1.0,
            systems={
                "x": dict(system_type=sys_x, r_factor=seismic_system_coefficients(sys_x)[0],
                          omega_0=seismic_system_coefficients(sys_x)[1], cd=seismic_system_coefficients(sys_x)[2],
                          redundancy_factor=rho_x),
                "y": dict(system_type=sys_y, r_factor=seismic_system_coefficients(sys_y)[0],
                          omega_0=seismic_system_coefficients(sys_y)[1], cd=seismic_system_coefficients(sys_y)[2],
                          redundancy_factor=rho_y),
            },
        )
    else:
        sx = dict(system_type=sys_x, r_factor=seismic_system_coefficients(sys_x)[0],
                  omega_0=seismic_system_coefficients(sys_x)[1], cd=seismic_system_coefficients(sys_x)[2],
                  redundancy_factor=rho_x) if sys_x else dict(redundancy_factor=rho_x)
        sy = dict(system_type=sys_y, r_factor=seismic_system_coefficients(sys_y)[0],
                  omega_0=seismic_system_coefficients(sys_y)[1], cd=seismic_system_coefficients(sys_y)[2],
                  redundancy_factor=rho_y) if sys_y else dict(redundancy_factor=rho_y)
        systems = {"x": sx, "y": sy}
        sources = {
            "site": {"kind": "user", "reference": "site values not given"},
            "risk_category": {"kind": "user", "reference": "user"},
            "importance_factor": {"kind": "user", "reference": "user"},
            **{f"systems.{d}.{k}": {"kind": "user", "reference": "user"} for d, s in systems.items() for k, v in s.items() if v is not None},
        }
        if vse is not None:
            sources["vertical_seismic_effect"] = {"kind": "user", "reference": "user"}
        crit = SeismicCriteria(
            site=None, risk_category="II", importance_factor=1.0,
            systems=systems, vertical_seismic_effect=vse, sources=sources,
        )
    model = StructuralModel(
        dimension="3D", vertical_axis="z",
        load_patterns=[
            LoadPattern(id="Dead", load_type="dead"),
            LoadPattern(id="Live", load_type="live"),
            LoadPattern(id="EQ_X", load_type="seismic", direction="x"),
            LoadPattern(id="EQ_Y", load_type="seismic", direction="y"),
        ],
    )
    return Project(model=model, units="kip, ft", seismic_criteria=crit)


def test_m2b_combinations_per_direction_rho_ev_and_sdc_b_hand_calcs():
    """Hand calculations (ASCE 7-22 §§2.3.6, 12.4.2, 12.4.2.2, 12.5.1.2(a), p. 122):
    - M2a frame (SDC D, S_DS=1.0, rho_x=1.3, rho_y=1.0):
        1.4D + 1.3EQ_X + 0.3EQ_Y + 1.0L and 0.7D + 0.39EQ_X + 1.0EQ_Y
    - Same model in SDC B (S_DS=0.30, S_D1=0.10, S_1=0.08): E_v = 0 (Exception 2(a)), reported
    - Criteria without site and no vertical_seismic_effect='omit': refused naming S_DS
    - Criteria without site and vertical_seismic_effect='omit': E_v = 0, reported outside §12.4.2.2
    """
    from struct_load import EV_OMITTED_MESSAGE, EV_SDC_B_MESSAGE, LoadGenerator

    # 1. M2a 3D frame in SDC D
    proj_d = _m2a_3d_load_project(sds=1.0, sd1=0.6, s1=0.5, rho_x=1.3, rho_y=1.0)
    gen_d = LoadGenerator(units="kip, ft")
    combs_d = gen_d.generate_combinations(proj_d, design_method="LRFD", orthogonal_seismic=True)
    sets_d = [{f.case_id: f.factor for f in c.factors} for c in combs_d]
    assert {"Dead": 1.4, "Live": 1.0, "EQ_X": 1.3, "EQ_Y": 0.3} in sets_d
    assert {"Dead": 0.7, "EQ_X": 0.39, "EQ_Y": 1.0} in sets_d

    # 2. Same model in SDC B -> Ev = 0 (Exception 2(a))
    proj_b = _m2a_3d_load_project(sds=0.30, sd1=0.10, s1=0.08, rho_x=1.0, rho_y=1.0)
    gen_b = LoadGenerator(units="kip, ft")
    combs_b = gen_b.generate_combinations(proj_b, design_method="LRFD", orthogonal_seismic=True)
    sets_b = [{f.case_id: f.factor for f in c.factors} for c in combs_b]
    assert {"Dead": 1.2, "Live": 1.0, "EQ_X": 1.0, "EQ_Y": 0.3} in sets_b
    assert {"Dead": 0.9, "EQ_X": 0.3, "EQ_Y": 1.0} in sets_b
    assert EV_SDC_B_MESSAGE in gen_b.messages

    # 3. No site and no E_v statement -> refused naming S_DS
    proj_no_ev = _m2a_3d_load_project(site=False, vse=None, rho_x=1.0, rho_y=1.0)
    with pytest.raises(ValueError, match="S_DS"):
        LoadGenerator(units="kip, ft").generate_combinations(proj_no_ev)

    # 4. No site with vertical_seismic_effect='omit' -> E_v = 0, reported outside §12.4.2.2
    proj_omit = _m2a_3d_load_project(site=False, vse="omit", rho_x=1.3, rho_y=1.0)
    gen_omit = LoadGenerator(units="kip, ft")
    combs_omit = gen_omit.generate_combinations(proj_omit, design_method="LRFD", orthogonal_seismic=True)
    sets_omit = [{f.case_id: f.factor for f in c.factors} for c in combs_omit]
    assert {"Dead": 1.2, "Live": 1.0, "EQ_X": 1.3, "EQ_Y": 0.3} in sets_omit
    assert {"Dead": 0.9, "EQ_X": 0.39, "EQ_Y": 1.0} in sets_omit
    assert EV_OMITTED_MESSAGE in gen_omit.messages
    assert "outside ASCE 7-22 §12.4.2.2" in gen_omit.messages[-1]

    # 5. Per-direction Omega_0 (steel_ebf 2.0 in X, rc_smf 3.0 in Y) and system-less overstrength refusal
    proj_om = _m2a_3d_load_project(sys_x="steel_ebf", sys_y="rc_smf", rho_x=1.0, rho_y=1.0)
    combs_om = LoadGenerator(units="kip, ft").generate_combinations(
        proj_om, design_method="LRFD", orthogonal_seismic=True, include_overstrength=True,
    )
    sets_om = [{f.case_id: f.factor for f in c.factors} for c in combs_om]
    assert {"Dead": 1.4, "Live": 1.0, "EQ_X": 2.0, "EQ_Y": 0.9} in sets_om
    assert {"Dead": 0.7, "EQ_X": 0.6, "EQ_Y": 3.0} in sets_om

    proj_sysless = _m2a_3d_load_project(site=False, vse="omit", sys_x=None, sys_y=None, rho_x=1.0, rho_y=1.0)
    assert len(LoadGenerator(units="kip, ft").generate_combinations(proj_sysless)) > 0
    with pytest.raises(ValueError, match="Omega_0"):
        LoadGenerator(units="kip, ft").generate_combinations(proj_sysless, include_overstrength=True)

    # 6. generate_asce7_combinations refuses explicit 'omit' with sds and checks rho without default
    from struct_load import generate_asce7_combinations
    with pytest.raises(ValueError, match="rho"):
        generate_asce7_combinations(dead_case_id="D", seismic_case_id="E", sds=1.0)
    with pytest.raises(ValueError, match="omit"):
        generate_asce7_combinations(dead_case_id="D", seismic_case_id="E", sds=1.0, rho=1.0, vertical_seismic_effect="omit")


def test_m3_two_period_spectrum_hand_calcs_and_rsa_design_scale_factor():
    """Hand calculations (ASCE 7-22 §11.4.5.2 p. 107 and §12.9.1.2 p. 127):
    - S_DS = 1.0, S_D1 = 0.6, T_L = 8 s -> T_0 = 0.12 s, T_S = 0.6 s:
      S_a(0.1 s) = 1.0 * (0.4 + 0.6 * 0.1 / 0.12) = 0.90;
      S_a(2.0 s) = 0.6 / 2.0 = 0.30;
      S_a(10.0 s) = 0.6 * 8 / 10^2 = 0.048.
    - Design-level scale factor: g * spectrum_scale * I_e / R with R and I_e of the case's design block (D27 S3a).
    """
    from struct_core import ResponseSpectrumAnalysis, parse_units, rsa_acceleration_scale_factor
    from struct_load import evaluate_asce7_design_spectrum

    assert evaluate_asce7_design_spectrum(0.1, sds=1.0, sd1=0.6, tl=8.0) == pytest.approx(0.90, rel=1e-12)
    assert evaluate_asce7_design_spectrum(2.0, sds=1.0, sd1=0.6, tl=8.0) == pytest.approx(0.30, rel=1e-12)
    assert evaluate_asce7_design_spectrum(10.0, sds=1.0, sd1=0.6, tl=8.0) == pytest.approx(0.048, rel=1e-12)

    crit = _criteria(
        sds=1.0, sd1=0.6, s1=0.5, risk_category="II", importance_factor=1.0,
        systems={
            "x": dict(system_type="rc_smf", r_factor=8.0, omega_0=3.0, cd=5.5, redundancy_factor=1.0),
            "y": dict(system_type="rc_imf", r_factor=5.0, omega_0=3.0, cd=4.5, redundancy_factor=1.0),
        },
    )
    g_si = parse_units("kN, m").gravity_acceleration
    for direction, r in (("x", 8.0), ("y", 5.0)):
        case = ResponseSpectrumAnalysis(id=f"RSA_{direction}", direction=direction, function_id="F", spectrum_scale=1.0,
                                        design=_definition(crit, direction))
        assert rsa_acceleration_scale_factor(case, "kN, m") == (pytest.approx(g_si / r), r, 1.0)

