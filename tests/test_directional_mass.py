"""Hand-computed M3 verification tests for directional mass source, effective seismic weights
W_X / W_Y (ASCE 7-22 §12.7.2, D4 Rule R1), vertical ELF distribution (§12.8.3), lateral-only
masking (D5), and P-delta stability (§12.8.7) in struct_load.

All tolerances are IEEE-754 float64 round-off bounds derived from unit round-off u = 2^-53
via Higham's gamma_n = n u / (1 - n u) (never fitted to program output).
"""

from __future__ import annotations

import math

import numpy as np
import pytest
from fem3d.adapters import model_from_core
from struct_core import (
    BeamElement,
    Diaphragm,
    ElasticMaterial,
    LoadPattern,
    MassSource,
    MassSourceFactor,
    NodalMass,
    Node,
    PointLoad,
    Project,
    RectangularSection,
    ShellElement,
    ShellSection,
    Story,
    StructuralModel,
    Support,
    parse_units,
)

from struct_load import (
    LoadGenerator,
    SeismicParameters,
    calculate_mass_source,
    nodal_lumped_masses,
    stability_coefficient,
)
from helpers import elf_parameters

U = 2.0 ** -53
G = parse_units("kN, m").gravity_acceleration  # 9.80665 m/s^2


def gamma(n: int) -> float:
    """Higham's bound n u / (1 - n u) for n floating-point roundings."""
    return n * U / (1.0 - n * U)


def _two_story_3d_building() -> StructuralModel:
    """2-story 1-bay 3D frame [0,6] x [0,4] x [0, 3.5, 7.0] with unequal added_mass,
    concrete columns/beams, a roof shell slab, and a roof DEAD point load.
    """
    added = {
        (0.0, 0.0, 3.5): NodalMass(ux=12_000.0, uy=3_000.0, uz=50_000.0, rx=900.0, ry=800.0, rz=700.0),
        (6.0, 0.0, 3.5): NodalMass(ux=6_000.0, uy=9_000.0, uz=1_000.0, rx=100.0, ry=200.0, rz=300.0),
        (6.0, 4.0, 3.5): NodalMass(ux=2_000.0, uy=15_000.0, uz=20_000.0),
        (0.0, 4.0, 3.5): NodalMass(ux=4_000.0, uy=1_000.0, uz=2_000.0),
        (0.0, 0.0, 7.0): NodalMass(ux=5_000.0, uy=12_000.0, uz=30_000.0, rx=400.0, ry=500.0, rz=600.0),
        (6.0, 4.0, 7.0): NodalMass(ux=15_000.0, uy=2_000.0, uz=4_000.0),
    }
    nodes = []
    nids = {}
    nid = 1
    for z in (0.0, 3.5, 7.0):
        for y in (0.0, 4.0):
            for x in (0.0, 6.0):
                nids[(x, y, z)] = f"N{nid}"
                nodes.append(
                    Node(id=f"N{nid}", x=x, y=y, z=z, added_mass=added.get((x, y, z), NodalMass()))
                )
                nid += 1

    mat = ElasticMaterial(id="CONC", E=25.0e6, nu=0.2, rho=2500.0)
    col_sec = RectangularSection(id="COL", material_id="CONC", b=0.4, h=0.4)  # A = 0.16 m^2 -> 0.40 t/m
    bm_sec = RectangularSection(id="BM", material_id="CONC", b=0.3, h=0.5)     # A = 0.15 m^2 -> 0.375 t/m
    slab_sec = ShellSection(id="SLAB", material_id="CONC", thickness=0.15)     # 2.5 * 0.15 * 24 = 9.0 t

    elements = []
    # 8 columns
    for s_idx, (z0, z1) in enumerate(((0.0, 3.5), (3.5, 7.0)), start=1):
        for c_idx, (x, y) in enumerate(((0.0, 0.0), (6.0, 0.0), (6.0, 4.0), (0.0, 4.0)), start=1):
            elements.append(
                BeamElement(id=f"C{s_idx}_{c_idx}", start_node=nids[(x, y, z0)], end_node=nids[(x, y, z1)], section_id="COL")
            )
    # 4 beams per story
    for s_idx, z in enumerate((3.5, 7.0), start=1):
        elements.append(BeamElement(id=f"BX1_{s_idx}", start_node=nids[(0.0, 0.0, z)], end_node=nids[(6.0, 0.0, z)], section_id="BM"))
        elements.append(BeamElement(id=f"BX2_{s_idx}", start_node=nids[(0.0, 4.0, z)], end_node=nids[(6.0, 4.0, z)], section_id="BM"))
        elements.append(BeamElement(id=f"BY1_{s_idx}", start_node=nids[(0.0, 0.0, z)], end_node=nids[(0.0, 4.0, z)], section_id="BM"))
        elements.append(BeamElement(id=f"BY2_{s_idx}", start_node=nids[(6.0, 0.0, z)], end_node=nids[(6.0, 4.0, z)], section_id="BM"))

    shells = [
        ShellElement(
            id="SH_ROOF",
            node_ids=[nids[(0.0, 0.0, 7.0)], nids[(6.0, 0.0, 7.0)], nids[(6.0, 4.0, 7.0)], nids[(0.0, 4.0, 7.0)]],
            section_id="SLAB",
        )
    ]
    dead_lc = LoadPattern(
        id="DEAD",
        load_type="dead",
        point_loads=[
            PointLoad(node_id=nids[(0.0, 0.0, 7.0)], fz=-2.0 * G),
            PointLoad(node_id=nids[(6.0, 0.0, 7.0)], fz=-2.0 * G),
        ],
    )
    supports = [Support.fixed_3d(nids[(x, y, 0.0)]) for x in (0.0, 6.0) for y in (0.0, 4.0)]
    return StructuralModel(
        dimension="3D",
        vertical_axis="z",

        nodes=nodes,
        supports=supports,
        materials=[mat],
        sections=[col_sec, bm_sec],
        elements=elements,
        shell_sections=[slab_sec],
        shell_elements=shells,
        load_patterns=[dead_lc],
        base_elevation=0.0,
        stories=[Story(name="S1", elevation=3.5), Story(name="S2", elevation=7.0)],
    )


def test_3d_unequal_directional_mass_w_story_weights_and_com_by_hand():
    """Hand-computed verification of ASCE 7-22 §12.7.2 W_X, W_Y (D4 Rule R1), directional
    story_masses / story_weights, and directional center_of_mass on a 3D frame:

    Element self-mass:
      - 8 columns x 3.5 m x 0.40 t/m = 11.2 t  (2.8 t base, 5.6 t S1, 2.8 t roof; mid_z = 1.75 / 5.25)
      - 4 X-beams x 6.0 m x 0.375 t/m = 9.0 t  (4.5 t S1, 4.5 t roof)
      - 4 Y-beams x 4.0 m x 0.375 t/m = 6.0 t  (3.0 t S1, 3.0 t roof)
      Total elements = 26.2 t (base = 2.8, S1 = 13.1, S2 = 10.3).
    Shell roof slab = 9.0 t (2.25 t per roof corner node); DEAD point loads = 4.0 t (2.0 t at (0,0,7), (6,0,7)).
    Added mass (tonnes):
      - S1: sum(ux) = 12+6+2+4 = 24 t; sum(uy) = 3+9+15+1 = 28 t; sum(uz) = 50+1+20+2 = 73 t.
      - S2: sum(ux) = 5+15 = 20 t; sum(uy) = 12+2 = 14 t; sum(uz) = 30+4 = 34 t.
    Totals (whole model mass; effective seismic weight W excludes 2.8 t at restrained base):
      - M_X = 26.2 + 9.0 + 4.0 + 24.0 + 20.0 = 83.2 t,  W_X = (83.2 - 2.8) * g = 80.4 * g
      - M_Y = 26.2 + 9.0 + 4.0 + 28.0 + 14.0 = 81.2 t,  W_Y = (81.2 - 2.8) * g = 78.4 * g
      - M_Z = 26.2 + 9.0 + 4.0 + 73.0 + 34.0 = 146.2 t (never enters W or story_weights)
    Directional COM:
      - X_cm = sum(m_y * x) / M_Y:
          elem + shell (symmetric about x=3): (26.2 + 9.0) * 3.0 = 105.6
          DEAD (symmetric about x=3): 4.0 * 3.0 = 12.0
          added_y: 6*(9 + 15 + 2) = 156.0
          -> num_x = 273.6, X_cm = 273.6 / 81.2
      - Y_cm = sum(m_x * y) / M_X:
          elem + shell (symmetric about y=2): (26.2 + 9.0) * 2.0 = 70.4
          DEAD at y=0: 0.0
          added_x: 4*(2 + 4 + 15) = 84.0
          -> num_y = 154.4, Y_cm = 154.4 / 83.2
      - Z_cm = sum((m_x + m_y) * z) / (M_X + M_Y):
          elem: 2*(5.6*1.75 + 7.5*3.5 + 5.6*5.25 + 7.5*7.0) = 235.9
          shell (z=7): 2*9.0*7.0 = 126.0
          DEAD (z=7): 2*4.0*7.0 = 56.0
          added (m_x+m_y): (24+28)*3.5 + (20+14)*7.0 = 182.0 + 238.0 = 420.0
          -> num_z = 837.9, Z_cm = 837.9 / 164.4
    """
    model = _two_story_3d_building()
    ms = MassSource(
        id="MS",
        include_element_mass=True,
        include_added_mass=True,
        factors=[MassSourceFactor(pattern_id="DEAD", factor=1.0)],
    )
    res = calculate_mass_source(model, units="kN, m", mass_source=ms)

    expected_mx, expected_my, expected_mz = 83.2, 81.2, 146.2
    assert set(res.total_seismic_weight) == {"x", "y"}
    assert set(res.total_mass) == {"x", "y", "z"}
    assert res.total_mass["x"] == pytest.approx(expected_mx, rel=gamma(32), abs=0.0)
    assert res.total_mass["y"] == pytest.approx(expected_my, rel=gamma(32), abs=0.0)
    assert res.total_mass["z"] == pytest.approx(expected_mz, rel=gamma(32), abs=0.0)
    assert res.total_seismic_weight["x"] == pytest.approx((expected_mx - 2.8) * G, rel=gamma(34), abs=0.0)
    assert res.total_seismic_weight["y"] == pytest.approx((expected_my - 2.8) * G, rel=gamma(34), abs=0.0)

    expected_story_x = {0.0: 2.8, 3.5: 13.1 + 24.0, 7.0: 10.3 + 9.0 + 4.0 + 20.0}  # 2.8, 37.1, 43.3
    expected_story_y = {0.0: 2.8, 3.5: 13.1 + 28.0, 7.0: 10.3 + 9.0 + 4.0 + 14.0}  # 2.8, 41.1, 37.3
    assert set(res.story_masses) == {"x", "y"}
    for elev, mx_s in expected_story_x.items():
        assert res.story_masses["x"][elev] == pytest.approx(mx_s, rel=gamma(32))
        assert res.story_weights["x"][elev] == pytest.approx(mx_s * G, rel=gamma(34))
    for elev, my_s in expected_story_y.items():
        assert res.story_masses["y"][elev] == pytest.approx(my_s, rel=gamma(32))
        assert res.story_weights["y"][elev] == pytest.approx(my_s * G, rel=gamma(34))

    exp_cm_x = 273.6 / 81.2
    exp_cm_y = 154.4 / 83.2
    exp_cm_z = 837.9 / (83.2 + 81.2)
    assert res.center_of_mass[0] == pytest.approx(exp_cm_x, rel=gamma(64))
    assert res.center_of_mass[1] == pytest.approx(exp_cm_y, rel=gamma(64))
    assert res.center_of_mass[2] == pytest.approx(exp_cm_z, rel=gamma(64))
    # Confirm directional COM differs from isotropic X-mass-only X_cm or Y-mass-only Y_cm
    assert abs(res.center_of_mass[0] - (6.0 * (6.0 + 2.0 + 15.0) + 117.6) / 83.2) > 0.25

    # Changing vertical mass (uz) and rotational inertias (rx, ry, rz) never changes W_X, W_Y, story_weights, or COM
    model_varied = model.model_copy(deep=True)
    for nd in model_varied.nodes:
        nd.added_mass = nd.added_mass.model_copy(
            update={"uz": nd.added_mass.uz * 3.0 + 5000.0, "rx": 9999.0, "ry": 8888.0, "rz": 7777.0}
        )
    res_varied = calculate_mass_source(model_varied, units="kN, m", mass_source=ms)
    assert res_varied.total_seismic_weight == res.total_seismic_weight
    assert res_varied.story_masses == res.story_masses
    assert res_varied.story_weights == res.story_weights
    assert res_varied.center_of_mass == res.center_of_mass


def test_2d_unequal_directional_mass_has_wx_only_and_refuses_out_of_plane():
    """In 2D (X-Y plane, Y vertical): only W_X exists (D4 R1), uy & rz never affect W_X,
    story_weights, or center_of_mass, and nonzero uz/rx/ry on a node is refused (D3).
    """
    model = StructuralModel(
        dimension="2D",
        vertical_axis="y",

        nodes=[
            Node(id="1", x=0.0, y=0.0),
            Node(id="2", x=6.0, y=0.0),
            Node(id="3", x=0.0, y=4.0, added_mass=NodalMass(ux=10_000.0, uy=25_000.0, rz=800.0)),
            Node(id="4", x=6.0, y=4.0, added_mass=NodalMass(ux=20_000.0, uy=5_000.0, rz=400.0)),
        ],
        supports=[Support.fixed("1"), Support.fixed("2")],
        materials=[ElasticMaterial(id="C", E=25.0e6, rho=2500.0)],
        sections=[RectangularSection(id="S", material_id="C", b=0.4, h=0.4)],  # 0.40 t/m
        elements=[
            BeamElement(id="C1", start_node="1", end_node="3", section_id="S"),  # 1.6 t
            BeamElement(id="C2", start_node="2", end_node="4", section_id="S"),  # 1.6 t
            BeamElement(id="B1", start_node="3", end_node="4", section_id="S"),  # 2.4 t
        ],
        load_patterns=[
            LoadPattern(id="DEAD", load_type="dead", element_loads=[]),
        ],
        base_elevation=0.0,
        stories=[Story(name="Story1", elevation=4.0)],
    )
    # Elements: total 5.6 t (1.6 t at base, 4.0 t at y=4.0). Added ux = 30.0 t -> M_X = 35.6 t.
    # Added uy = 30.0 t -> M_Y = 35.6 t (let's make sum(ux) != sum(uy) by editing node 4 uy = 2_000 -> 27.0 t -> M_Y = 32.6 t)
    model.nodes[3].added_mass = NodalMass(ux=20_000.0, uy=2_000.0, rz=400.0)
    ms = MassSource(id="MS2D", include_element_mass=True, include_added_mass=True, factors=[])
    res = calculate_mass_source(model, units="kN, m", mass_source=ms)

    assert set(res.total_seismic_weight) == {"x"}
    assert set(res.story_masses) == {"x"}
    assert set(res.story_weights) == {"x"}
    assert set(res.total_mass) == {"x", "y"}
    assert res.total_mass["x"] == pytest.approx(35.6, rel=gamma(16))
    assert res.total_mass["y"] == pytest.approx(32.6, rel=gamma(16))
    assert res.total_seismic_weight["x"] == pytest.approx(34.0 * G, rel=gamma(18))
    assert res.story_masses["x"][0.0] == pytest.approx(1.6, rel=gamma(16))
    assert res.story_masses["x"][4.0] == pytest.approx(34.0, rel=gamma(16))

    # 2D X_cm is weighted by m_x: elem x=3 (5.6*3=16.8), node 3 x=0 (10*0=0), node 4 x=6 (20*6=120) -> 136.8 / 35.6
    # 2D Y_cm is weighted by m_x: cols mid_y=2 (3.2*2=6.4), beam mid_y=4 (2.4*4=9.6), added (30*4=120) -> 136.0 / 35.6
    assert res.center_of_mass[0] == pytest.approx(136.8 / 35.6, rel=gamma(32))
    assert res.center_of_mass[1] == pytest.approx(136.0 / 35.6, rel=gamma(32))
    assert res.center_of_mass[2] == 0.0

    # Changing uy and rz never changes W_X, story_weights, or center_of_mass
    model_u = model.model_copy(deep=True)
    model_u.nodes[2].added_mass = NodalMass(ux=10_000.0, uy=99_000.0, rz=5000.0)
    res_u = calculate_mass_source(model_u, units="kN, m", mass_source=ms)
    assert res_u.total_seismic_weight == res.total_seismic_weight
    assert res_u.story_weights == res.story_weights
    assert res_u.center_of_mass == res.center_of_mass

    gen = LoadGenerator(units="kN, m")
    sw_dict = gen.calculate_model_seismic_weight(model, [4.0], base_elevation=0.0)
    assert set(sw_dict) == {"x"}
    assert sw_dict["x"] == [pytest.approx(round(34.0 * G, 2), abs=0.01)]

    # D3 refusal on out-of-plane added_mass in 2D
    for bad_kw in ({"uz": 100.0}, {"rx": 100.0}, {"ry": 100.0}):
        bad_model = model.model_copy(deep=True)
        bad_model.nodes[2].added_mass = NodalMass(ux=10_000.0, uy=5_000.0, **bad_kw)
        with pytest.raises(ValueError, match="2D model"):
            calculate_mass_source(bad_model, units="kN, m", mass_source=ms)


@pytest.mark.parametrize("d_axis", ["z", "x"])
def test_lateral_only_totals_nodal_lumped_masses_shells_and_diaphragms(d_axis: str):
    """D5 in struct_load: lateral_only=True zeroes UZ, RX, RY across nodal_masses,
    nodal_lumped_masses (including element half-masses), shells, total_mass['z'], and
    DiaphragmMassSummary (keeping RZ only), matching fem3d T^T M T identically.
    """
    model = _two_story_3d_building()
    nmap = {(n.x, n.y, n.z): n.id for n in model.nodes}
    if d_axis == "z":
        d_nids = [nmap[(0.0, 0.0, 3.5)], nmap[(6.0, 0.0, 3.5)], nmap[(6.0, 4.0, 3.5)], nmap[(0.0, 4.0, 3.5)]]
    else:  # X-normal wall plane at x=6.0 using only unrestrained nodes at z=3.5 & 7.0
        d_nids = [nmap[(6.0, 0.0, 3.5)], nmap[(6.0, 4.0, 3.5)], nmap[(6.0, 0.0, 7.0)], nmap[(6.0, 4.0, 7.0)]]
    model.diaphragms = [Diaphragm(id="D1", node_ids=d_nids, axis=d_axis)]

    ms_full = MassSource(id="FULL", include_element_mass=True, include_added_mass=True, lateral_only=False, factors=[MassSourceFactor(pattern_id="DEAD", factor=1.0)])
    ms_lat = MassSource(id="LAT", include_element_mass=True, include_added_mass=True, lateral_only=True, factors=[MassSourceFactor(pattern_id="DEAD", factor=1.0)])

    res_full = calculate_mass_source(model, units="kN, m", mass_source=ms_full)
    res_lat = calculate_mass_source(model, units="kN, m", mass_source=ms_lat)
    lump_full = nodal_lumped_masses(model, res_full, units="kN, m")
    lump_lat = nodal_lumped_masses(model, res_lat, units="kN, m")

    assert res_lat.total_mass["z"] == 0.0
    assert res_lat.total_mass["x"] == res_full.total_mass["x"]
    assert res_lat.total_mass["y"] == res_full.total_mass["y"]
    assert res_lat.total_seismic_weight == res_full.total_seismic_weight

    for nid in lump_full:
        assert res_lat.nodal_masses[nid][0] == res_full.nodal_masses[nid][0]
        assert res_lat.nodal_masses[nid][1] == res_full.nodal_masses[nid][1]
        assert res_lat.nodal_masses[nid][2] == 0.0
        assert lump_lat[nid][0] == lump_full[nid][0]
        assert lump_lat[nid][1] == lump_full[nid][1]
        assert lump_lat[nid][2] == 0.0  # element half-mass removed from UZ too

    # Verify DiaphragmMassSummary under lateral_only=True matches fem3d's T^T M T exactly
    st = model_from_core(Project(model=model, units="kN, m"), mass_source=ms_lat, include_self_weight=False)
    _, M_r = st.get_reduced_matrices(lumped=True, include_rotational_inertia=False)
    summary = res_lat.diaphragm_masses["D1"]
    meta = st.diaphragm_masters["D1"]
    c1, c2, cr = meta["master_dofs"]
    L_d = meta["scale_radius"]
    assert summary.mass_1 == pytest.approx(float(M_r[c1, c1]), rel=gamma(32), abs=0.0)
    assert summary.mass_2 == pytest.approx(float(M_r[c2, c2]), rel=gamma(32), abs=0.0)
    assert summary.rotational_inertia == pytest.approx(float(M_r[cr, cr]) * (L_d ** 2), rel=gamma(32), abs=1e-12)
    np.testing.assert_allclose(summary.center_of_mass, meta["master_coords"], rtol=gamma(32), atol=1e-13)


def test_lateral_only_2d_zeroes_uy_half_masses_and_preserves_wx():
    """In 2D with lateral_only=True, UY is zeroed across nodal_lumped_masses including element half-masses."""
    model = StructuralModel(
        dimension="2D",
        vertical_axis="y",

        nodes=[
            Node(id="1", x=0.0, y=0.0),
            Node(id="2", x=6.0, y=0.0),
            Node(id="3", x=0.0, y=4.0, added_mass=NodalMass(ux=8_000.0, uy=20_000.0, rz=500.0)),
            Node(id="4", x=6.0, y=4.0, added_mass=NodalMass(ux=4_000.0, uy=12_000.0)),
        ],
        supports=[Support.fixed("1"), Support.fixed("2")],
        materials=[ElasticMaterial(id="C", E=25.0e6, rho=2500.0)],
        sections=[RectangularSection(id="S", material_id="C", b=0.4, h=0.4)],
        elements=[
            BeamElement(id="C1", start_node="1", end_node="3", section_id="S"),
            BeamElement(id="C2", start_node="2", end_node="4", section_id="S"),
            BeamElement(id="B1", start_node="3", end_node="4", section_id="S"),
        ],
        base_elevation=0.0,
        stories=[Story(name="S1", elevation=4.0)],
    )
    ms_full = MassSource(id="F", include_element_mass=True, include_added_mass=True, lateral_only=False)
    ms_lat = MassSource(id="L", include_element_mass=True, include_added_mass=True, lateral_only=True)
    res_full = calculate_mass_source(model, units="kN, m", mass_source=ms_full)
    res_lat = calculate_mass_source(model, units="kN, m", mass_source=ms_lat)
    lump_full = nodal_lumped_masses(model, res_full, units="kN, m")
    lump_lat = nodal_lumped_masses(model, res_lat, units="kN, m")

    assert res_lat.total_mass["y"] == 0.0
    assert res_lat.total_mass["x"] == res_full.total_mass["x"]
    assert res_lat.total_seismic_weight == res_full.total_seismic_weight
    for nid in lump_full:
        assert lump_lat[nid][0] == lump_full[nid][0]
        assert lump_lat[nid][1] == 0.0
        assert lump_lat[nid][2] == 0.0


def test_elf_directional_base_shear_and_vertical_distribution_asce7_22():
    """ASCE 7-22 §12.7.2, §12.8.1, §12.8.3, §12.8.4.1 ELF with unequal story masses per direction:

    2-story 3D RC SMF, h1 = 4.0 m, h2 = 8.0 m (base = 0.0 m), massless elements, no load cases:
      - Story 1 (z = 4 m): m_x = 12 + 8 + 15 + 5 = 40 t  (W1_X = 392.27 kN), y_cm1 = (15*6 + 5*6)/40 = 3.0 m
                           m_y = 2  + 4 + 1  + 3 = 10 t  (W1_Y =  98.07 kN), x_cm1 = (4*10 + 1*10)/10 = 5.0 m
      - Story 2 (z = 8 m): m_x = 4  + 6 + 3  + 7 = 20 t  (W2_X = 196.13 kN), y_cm2 = (3*6 + 7*6)/20 = 3.0 m
                           m_y = 10 + 25 + 15 + 0 = 50 t (W2_Y = 490.33 kN), x_cm2 = (25*10 + 15*10)/50 = 8.0 m
    So BOTH W_X != W_Y AND vertical ratios W1_X/W2_X != W1_Y/W2_Y:
      - Ta = 0.0466 * 8.0^0.9 = 0.30279... s <= 0.5 s -> k = 1.0 (ASCE 7-22 §12.8.3)
      - SDS = 1.0, SD1 = 0.4, Ts = 0.4 s >= Ta -> Cs = SDS / (R/Ie) = 1.0 / 8.0 = 0.125
      - V_X = round(0.125 * (W1_X + W2_X), 3),  V_Y = round(0.125 * (W1_Y + W2_Y), 3)
      - Cvx_X = [W1_X*4 / (W1_X*4 + W2_X*8), W2_X*8 / (...)]  (= [0.5, 0.5])
      - Cvx_Y = [W1_Y*4 / (W1_Y*4 + W2_Y*8), W2_Y*8 / (...)]  (= [1/11, 10/11])
    """
    massless = ElasticMaterial(id="M", E=25.0e6, nu=0.2, rho=0.0, unit_weight=0.0)
    sec = RectangularSection(id="S", material_id="M", b=0.4, h=0.4)
    # Story 1 nodes (y in [0, 6], x in [0, 10])
    s1_masses = [
        (0.0, 0.0, 12_000.0, 2_000.0),
        (10.0, 0.0, 8_000.0, 4_000.0),
        (10.0, 6.0, 15_000.0, 1_000.0),
        (0.0, 6.0, 5_000.0, 3_000.0),
    ]
    # Story 2 nodes (make x_cm2 = 8.0 m: 40 t at x=10, 10 t at x=0 -> (40*10)/50 = 8.0 m)
    s2_masses = [
        (0.0, 0.0, 4_000.0, 5_000.0),
        (10.0, 0.0, 6_000.0, 25_000.0),
        (10.0, 6.0, 3_000.0, 15_000.0),
        (0.0, 6.0, 7_000.0, 5_000.0),
    ]
    nodes = []
    nids = {}
    nid = 1
    for x, y, _, _ in s1_masses:
        nids[(x, y, 0.0)] = nid
        nodes.append(Node(id=nid, x=x, y=y, z=0.0))
        nid += 1
    for z, spec_list in ((4.0, s1_masses), (8.0, s2_masses)):
        for x, y, ux, uy in spec_list:
            nids[(x, y, z)] = nid
            nodes.append(Node(id=nid, x=x, y=y, z=z, added_mass=NodalMass(ux=ux, uy=uy)))
            nid += 1

    elements = []
    for k, (x, y, _, _) in enumerate(s1_masses, start=1):
        elements.append(BeamElement(id=f"C1_{k}", start_node=nids[(x, y, 0.0)], end_node=nids[(x, y, 4.0)], section_id="S"))
        elements.append(BeamElement(id=f"C2_{k}", start_node=nids[(x, y, 4.0)], end_node=nids[(x, y, 8.0)], section_id="S"))
    d1 = [nids[(x, y, 4.0)] for x, y, _, _ in s1_masses]
    d2 = [nids[(x, y, 8.0)] for x, y, _, _ in s2_masses]
    model = StructuralModel(
        dimension="3D",
        vertical_axis="z",

        nodes=nodes,
        supports=[Support.fixed_3d(nids[(x, y, 0.0)]) for x, y, _, _ in s1_masses],
        materials=[massless],
        sections=[sec],
        elements=elements,
        diaphragms=[Diaphragm(id="D1", node_ids=d1, axis="z"), Diaphragm(id="D2", node_ids=d2, axis="z")],
        base_elevation=0.0,
        stories=[Story(name="S1", elevation=4.0), Story(name="S2", elevation=8.0)],
    )
    from helpers import make_seismic_criteria
    criteria = make_seismic_criteria(sds=1.0, sd1=0.4, s1=0.3, system_type="rc_smf")
    proj = Project(model=model, units="kN, m", seismic_criteria=criteria)
    gen = LoadGenerator(units="kN, m")
    cases, elf_res = gen.apply_lateral_seismic(proj, parameters=elf_parameters(proj), direction="both")

    assert isinstance(cases, list) and [c.id for c in cases] == ["EQ_X", "EQ_Y"]
    assert isinstance(elf_res, dict) and set(elf_res) == {"x", "y"}

    w1_x, w2_x = round(40.0 * G, 2), round(20.0 * G, 2)
    w1_y, w2_y = round(10.0 * G, 2), round(50.0 * G, 2)
    wx_tot, wy_tot = w1_x + w2_x, w1_y + w2_y
    vx_exp, vy_exp = round(0.125 * wx_tot, 3), round(0.125 * wy_tot, 3)

    assert elf_res["x"].total_weight == pytest.approx(wx_tot, rel=gamma(8))
    assert elf_res["y"].total_weight == pytest.approx(wy_tot, rel=gamma(8))
    assert elf_res["x"].base_shear == vx_exp
    assert elf_res["y"].base_shear == vy_exp
    assert elf_res["x"].k == 1.0 and elf_res["y"].k == 1.0

    # Vertical distribution factor Cvx (§12.8.3 Eq. 12.8-13):
    assert elf_res["x"].cvx[1] == round((w1_x * 4.0) / (w1_x * 4.0 + w2_x * 8.0), 5)
    assert elf_res["x"].cvx[2] == round((w2_x * 8.0) / (w1_x * 4.0 + w2_x * 8.0), 5)
    assert elf_res["y"].cvx[1] == round((w1_y * 4.0) / (w1_y * 4.0 + w2_y * 8.0), 5)
    assert elf_res["y"].cvx[2] == round((w2_y * 8.0) / (w1_y * 4.0 + w2_y * 8.0), 5)
    assert abs(elf_res["x"].cvx[1] - 0.5) < 1e-4
    assert abs(elf_res["y"].cvx[1] - 1.0 / 11.0) < 1e-4

    # Story forces act through each diaphragm's directional COM (§12.8.4.1)
    by_id = {n.id: n for n in model.nodes}
    case_x, case_y = cases
    for st_idx, elev in ((1, 4.0), (2, 8.0)):
        pls_x = [pl for pl in case_x.point_loads if abs(by_id[pl.node_id].z - elev) < 1e-6]
        pls_y = [pl for pl in case_y.point_loads if abs(by_id[pl.node_id].z - elev) < 1e-6]
        assert sum(pl.fx for pl in pls_x) == pytest.approx(elf_res["x"].story_forces[st_idx], rel=gamma(16))
        assert sum(pl.fy for pl in pls_y) == pytest.approx(elf_res["y"].story_forces[st_idx], rel=gamma(16))
        y_line = sum(by_id[pl.node_id].y * pl.fx for pl in pls_x) / sum(pl.fx for pl in pls_x)
        x_line = sum(by_id[pl.node_id].x * pl.fy for pl in pls_y) / sum(pl.fy for pl in pls_y)
        assert y_line == pytest.approx(3.0, rel=gamma(16))
        assert x_line == pytest.approx(5.0 if st_idx == 1 else 8.0, rel=gamma(16))

    # Single-direction calls match exactly
    _, one_x = gen.apply_lateral_seismic(proj, parameters=elf_parameters(proj), direction="x")
    _, one_y = gen.apply_lateral_seismic(proj, parameters=elf_parameters(proj), direction="y")
    assert one_x == elf_res["x"]
    assert one_y == elf_res["y"]

    # Zero mass in Y permits direction="x" and refuses direction="y" or "both"
    no_y = model.model_copy(deep=True)
    for n in no_y.nodes:
        n.added_mass = NodalMass(ux=n.added_mass.ux, uy=0.0)
    proj_no_y = Project(model=no_y, units="kN, m", seismic_criteria=criteria)
    cx_only, elf_only = gen.apply_lateral_seismic(proj_no_y, parameters=elf_parameters(proj_no_y), direction="x")
    assert cx_only.id == "EQ_X" and elf_only.base_shear == vx_exp
    with pytest.raises(ValueError, match="direction 'y'"):
        gen.apply_lateral_seismic(proj_no_y, parameters=elf_parameters(proj_no_y), direction="y")
    with pytest.raises(ValueError, match="direction 'y'"):
        gen.apply_lateral_seismic(proj_no_y, parameters=elf_parameters(proj_no_y), direction="both")


def test_stability_coefficient_uses_vertical_load_px_not_directional_w():
    """ASCE 7-22 §12.8.7 Eq. (12.8-18): theta = Px * Delta_xe / (Vx * h_sx) depends on vertical
    gravity load Px and elastic story stiffness (Vx / Delta_xe), never on directional W_X or W_Y.
    """
    px_gravity = 2400.0
    h_sx = 4.0
    k_story_x = 120_000.0
    k_story_y = 90_000.0
    vx = 250.0
    vy = 100.0
    delta_x = vx / k_story_x
    delta_y = vy / k_story_y
    assert stability_coefficient(px_gravity, delta_x, vx, h_sx) == pytest.approx(px_gravity / (k_story_x * h_sx), rel=gamma(8))
    assert stability_coefficient(px_gravity, delta_y, vy, h_sx) == pytest.approx(px_gravity / (k_story_y * h_sx), rel=gamma(8))


def test_flat_shell_slab_at_z0_detected_as_3d_z_vertical():
    """A flat shell slab at z=0 with dimension=None and vertical_axis=None is 3D with Z vertical."""
    model = StructuralModel(

        nodes=[
            Node(id="1", x=0.0, y=0.0, z=0.0),
            Node(id="2", x=4.0, y=0.0, z=0.0),
            Node(id="3", x=4.0, y=4.0, z=0.0),
            Node(id="4", x=0.0, y=4.0, z=0.0),
        ],
        supports=[Support(node_id="1", ux=True, uy=True, uz=True), Support(node_id="2", uy=True, uz=True),
                  Support(node_id="3", uz=True), Support(node_id="4", ux=True, uz=True)],
        materials=[ElasticMaterial(id="C", E=25.0e6, nu=0.2, unit_weight=24.0)],
        shell_sections=[ShellSection(id="SLAB", material_id="C", thickness=0.2)],
        shell_elements=[ShellElement(id="S1", node_ids=["1", "2", "3", "4"], section_id="SLAB")],
    )
    m_total = 24.0 * 0.2 * 16.0 / G
    res_full = calculate_mass_source(model, MassSource(include_element_mass=True, lateral_only=False), units="kN, m")
    assert set(res_full.total_seismic_weight) == {"x", "y"}
    assert res_full.above_base_seismic_weight is False
    assert any("12.7.2" in m and "above the base" in m for m in res_full.messages)
    assert res_full.total_mass == pytest.approx({"x": m_total, "y": m_total, "z": m_total}, rel=gamma(16))
    for nid in ("1", "2", "3", "4"):
        assert res_full.nodal_masses[nid] == pytest.approx((0.25 * m_total, 0.25 * m_total, 0.25 * m_total), rel=gamma(16))

    res_lat = calculate_mass_source(model, MassSource(include_element_mass=True, lateral_only=True), units="kN, m")
    assert set(res_lat.total_seismic_weight) == {"x", "y"}
    assert res_lat.above_base_seismic_weight is False
    assert any("12.7.2" in m and "above the base" in m for m in res_lat.messages)
    assert res_lat.total_mass == pytest.approx({"x": m_total, "y": m_total, "z": 0.0}, rel=gamma(16))
    for nid in ("1", "2", "3", "4"):
        assert res_lat.nodal_masses[nid][2] == 0.0


def test_single_elevation_fallback_reports_message_and_elf_refuses():
    """ASCE 7-22 §12.7.2: when no elevation lies above the base, calculate_mass_source records the
    fallback in messages (never silent) and LoadGenerator.apply_lateral_seismic refuses the model."""
    multi_story = _two_story_3d_building()
    msgs_ok: list[str] = []
    res_ok = calculate_mass_source(multi_story, units="kN, m", mass_source=MassSource(include_element_mass=True, include_added_mass=True), messages=msgs_ok)
    assert res_ok.above_base_seismic_weight is True
    assert not any("falls back to whole-model horizontal mass" in m for m in res_ok.messages)

    # 1. Single-elevation 2D horizontal beam at y=0
    flat_2d = StructuralModel(
        dimension="2D",
        vertical_axis="y",

        nodes=[
            Node(id="1", x=0.0, y=0.0),
            Node(id="2", x=4.0, y=0.0, added_mass=NodalMass(ux=5_000.0, uy=5_000.0)),
        ],
        supports=[Support.fixed("1")],
        materials=[ElasticMaterial(id="C", E=25.0e6, rho=2500.0)],
        sections=[RectangularSection(id="S", material_id="C", b=0.4, h=0.4)],
        elements=[BeamElement(id="B1", start_node="1", end_node="2", section_id="S")],
    )
    res_flat = calculate_mass_source(flat_2d, units="kN, m", mass_source=MassSource(include_element_mass=True, include_added_mass=True))
    assert res_flat.above_base_seismic_weight is False
    assert res_flat.total_seismic_weight["x"] == pytest.approx(res_flat.total_mass["x"] * G, rel=gamma(4))
    assert any("12.7.2" in m and "falls back to whole-model horizontal mass" in m for m in res_flat.messages)

    # Also verify message is emitted on repeated calls and when caller supplies messages list
    caller_msgs: list[str] = []
    calculate_mass_source(flat_2d, units="kN, m", mass_source=MassSource(include_element_mass=True, include_added_mass=True), messages=caller_msgs)
    assert any("12.7.2" in m and "falls back to whole-model horizontal mass" in m for m in caller_msgs)

    from helpers import make_seismic_criteria
    gen = LoadGenerator(units="kN, m")
    proj_flat = Project(model=flat_2d, units="kN, m", seismic_criteria=make_seismic_criteria(sds=1.0, sd1=0.4, s1=0.3, directions=("x",)))
    with pytest.raises(ValueError, match="above the base|above base_elevation|No stories"):
        gen.apply_lateral_seismic(proj_flat, parameters=elf_parameters(proj_flat), direction="x")
    with pytest.raises(ValueError, match="above base_elevation|12\\.7\\.2"):
        gen.apply_lateral_seismic(proj_flat, parameters=elf_parameters(proj_flat), direction="x", stories=[Story(name="Base", elevation=0.0)], base_elevation=0.0)
    with pytest.raises(ValueError, match="above base_elevation|12\\.7\\.2"):
        gen.apply_lateral_seismic(proj_flat, parameters=elf_parameters(proj_flat), direction="x", stories=[Story(name="Fake", elevation=3.5)], base_elevation=0.0)
