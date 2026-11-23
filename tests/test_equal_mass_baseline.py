"""Equal nodal masses give the mass-source and seismic-weight results recorded before the directional-mass change
(struct_core/DIRECTIONAL_MASS_PLAN.md, M0 baseline, tests/fixtures/equal_mass_baseline.json).

The fixture holds the projects in the former schema (one translational mass m and one rotational inertia i per node).

1. 3D: the former models, rebuilt with ux = uy = uz = m and rx = ry = rz = i on every node, give the fixture's
   results bitwise. 2D: a 2D model has no UZ, RX, or RY (D3), so it is rebuilt with ux = uy = m and rz = i; the former
   code filled the out-of-plane slot (index 2) of the nodal masses inconsistently (with the node mass, except under
   lateral_only), so that slot is not compared. Its only reader was the mean total_mass, now the mean of the two
   in-plane totals, which is checked by its exact floating-point relation. ``element_masses`` was removed: it could
   only be filled by a read of an element field that struct_core never had.
2. 3D with the new schema rules (unconnected rigid-diaphragm joint: no out-of-plane mass, D6) differs from (1) only in
   the removed component and in the quantities computed from it, within the round-off bound of the sums involved.
"""

import copy
import json
from pathlib import Path

import pytest
from struct_core import Project

from struct_load import LoadGenerator, SeismicParameters
from struct_load.engine.mass_source import calculate_mass_source, nodal_lumped_masses

FIXTURE = Path(__file__).parent / "fixtures" / "equal_mass_baseline.json"
BASELINE = json.loads(FIXTURE.read_text(encoding="utf-8"))
_OUT_OF_PLANE = {"Z": ("uz", "rx", "ry"), "X": ("ux", "ry", "rz"), "Y": ("uy", "rx", "rz")}
G = 9.80665
U = 2.0 ** -53  # unit round-off of IEEE double precision


def gamma(n: int) -> float:
    """Higham's bound gamma_n = n u / (1 - n u) for n roundings (Accuracy and Stability of Numerical Algorithms, §3.1)."""
    return n * U / (1.0 - n * U)


def rebuild(project_json: dict, *, new_schema_rules: bool) -> Project:
    data = copy.deepcopy(project_json)
    model = data["model"]
    is_2d = model.get("dimension") == "2D" or model.get("vertical_axis") == "Y"
    connected = {e["start_node"] for e in model.get("elements", [])} | {e["end_node"] for e in model.get("elements", [])}
    zeroed = {nid: _OUT_OF_PLANE[d.get("axis", "Z")] for d in model.get("diaphragms", [])
              for nid in d["node_ids"] if nid not in connected}
    for n in model["nodes"]:
        m, i = float(n.pop("mass")), float(n.pop("inertia"))
        am = {"ux": m, "uy": m, "uz": m, "rx": i, "ry": i, "rz": i}
        if new_schema_rules:
            for c in (("uz", "rx", "ry") if is_2d else zeroed.get(n["id"], ())):
                am[c] = 0.0
        n["added_mass"] = am
    return Project.model_validate(data)  # validate_structural_model (D3, D6) is not run: (1) is the former model


def load_results(p: Project) -> dict:
    out = {}
    for ms_label, ms in (("default", None), ("model_mass_source", p.model.mass_source),
                         ("lateral_only", p.model.mass_source.model_copy(update={"lateral_only": True}))):
        q = copy.deepcopy(p)
        if ms is None:
            q.model.mass_source = None
        r = calculate_mass_source(q, mass_source=ms)
        out[ms_label] = {
            "nodal_masses": {str(k): list(v) for k, v in r.nodal_masses.items()},
            "total_seismic_weight": r.total_seismic_weight,
            "total_mass": r.total_mass,
            "center_of_mass": list(r.center_of_mass),
            "story_masses": {repr(k): v for k, v in r.story_masses.items()},
            "diaphragm_masses": {k: {"mass": d.mass, "mass_1": d.mass_1, "mass_2": d.mass_2, "weight": d.weight,
                                     "center_of_mass": list(d.center_of_mass),
                                     "rotational_inertia": d.rotational_inertia,
                                     "node_masses": {str(n): list(v) for n, v in d.node_masses.items()}}
                                 for k, d in r.diaphragm_masses.items()},
            "nodal_lumped_masses": {str(k): list(v) for k, v in nodal_lumped_masses(q, r).items()},
            "expected_to_change": ms_label == "lateral_only",
        }
    gen = LoadGenerator()
    elevs = [float(s.elevation) for s in p.model.stories]
    out["calculate_model_seismic_weight"] = gen.calculate_model_seismic_weight(copy.deepcopy(p.model), elevs)
    q = copy.deepcopy(p)
    params = SeismicParameters(sds=1.0, sd1=0.4, site_class="D", risk_category="II", r_factor=8.0, tl=8.0,
                               system_type=None)
    cases, sres = gen.apply_lateral_seismic(q, params=params, direction="both" if p.model.dimension == "3D" else "X")
    cases = cases if isinstance(cases, list) else [cases]
    out["elf"] = {
        "result": {k: v for k, v in vars(sres).items() if isinstance(v, (int, float, str, list, dict, type(None)))},
        "cases": {str(c.id): sorted([[str(pl.node_id), pl.fx, pl.fy, getattr(pl, "fz", 0.0), getattr(pl, "mz", 0.0)]
                                     for pl in c.point_loads]) for c in cases},
    }
    return json.loads(json.dumps(out))  # same key and number types as the fixture


@pytest.mark.parametrize("name", sorted(BASELINE["projects"]))
def test_former_models_reproduce_the_m0_baseline_exactly(name):
    expected = copy.deepcopy(BASELINE["results"][name])
    is_2d = BASELINE["projects"][name]["model"].get("dimension") == "2D"
    actual = load_results(rebuild(BASELINE["projects"][name], new_schema_rules=is_2d))
    for ms in ("default", "model_mass_source", "lateral_only"):
        exp, act = expected[ms], actual[ms]
        assert all(v == 0.0 for v in exp.pop("element_masses").values())
        if is_2d:
            for key in ("nodal_masses", "nodal_lumped_masses"):
                for nid in exp[key]:
                    # Index 2 has no DOF in 2D; it never exceeds index 0, so max(m_vec) (center of mass, story masses,
                    # story weights) is unchanged
                    assert act[key][nid][2] <= act[key][nid][0]
                    act[key][nid][2] = exp[key][nid][2]
        if is_2d and ms != "lateral_only":
            # Former: fl(fl(a + a + a) / 3) of three equal directional totals a, two roundings (at 3a and at /3), which
            # can differ from a by an ulp. New: (a + a) / 2 = a exactly (doubling and halving change only the exponent).
            a = act["total_mass"]
            assert exp["total_mass"] == (a + a + a) / 3.0
            assert exp["total_seismic_weight"] == ((a + a + a) / 3.0) * G
            assert act["total_seismic_weight"] == a * G
            # center_of_mass = fl(N / total) with the same numerator N in both: fl(cm * total) equals N within gamma(2)
            for c_e, c_a in zip(exp["center_of_mass"], act["center_of_mass"]):
                p_e, p_a = c_e * exp["total_mass"], c_a * a
                assert abs(p_e - p_a) <= gamma(2) * (abs(p_e) + abs(p_a))
            act["center_of_mass"] = exp["center_of_mass"]
            act["total_mass"], act["total_seismic_weight"] = exp["total_mass"], exp["total_seismic_weight"]
    assert actual == expected


@pytest.mark.parametrize("name", ["diaphragm_3d", "frame_3d"])
def test_new_schema_rules_change_only_the_removed_components(name):
    former = load_results(rebuild(BASELINE["projects"][name], new_schema_rules=False))
    new = load_results(rebuild(BASELINE["projects"][name], new_schema_rules=True))
    model = BASELINE["projects"][name]["model"]
    n_terms = len(model["nodes"]) + len(model.get("elements", []))  # terms of each directional mass total
    for ms in ("default", "model_mass_source", "lateral_only"):
        f, n = former[ms], new[ms]
        # The removed component: UZ of the unconnected joint CM1 (D6). Under lateral_only the vertical component is not
        # counted in either model. CM1 has no element, so its lumped mass is its nodal mass.
        removed = {"CM1": 8.0} if name == "diaphragm_3d" and ms != "lateral_only" else {}  # 8000 kg = 8 t (kN, m)
        for nid, dm in removed.items():
            for key in ("nodal_masses", "nodal_lumped_masses"):
                assert (f[key][nid][2], n[key][nid][2]) == (dm, 0.0)
                n[key][nid][2] = f[key][nid][2]
        if removed:
            t_f, t_n = f["total_mass"], n["total_mass"]
            # total_mass = fl(fl(tx + ty + tz) / 3), each directional total a recursive sum of n_terms positive terms:
            # |fl - exact| <= gamma(n_terms + 3) * total. The difference of the two totals is (8 t) / 3 within
            # gamma(n_terms + 3) * (t_f + t_n), plus one rounding of the subtraction.
            dm = sum(removed.values())
            assert abs((t_f - t_n) - dm / 3.0) <= gamma(n_terms + 3) * (t_f + t_n) + U * abs(t_f - t_n)
            w_f, w_n = f["total_seismic_weight"], n["total_seismic_weight"]  # one more rounding (x g)
            assert abs((w_f - w_n) - dm * G / 3.0) <= gamma(n_terms + 4) * (w_f + w_n) + U * abs(w_f - w_n)
            # center_of_mass = fl(N / total): N = sum(max(mx, my, mz) x) is the same sum in both models (max is unchanged
            # at CM1, where mx = my = 8 >= mz), so fl(cm * total) equals N within gamma(2) in each model.
            for c_f, c_n in zip(f["center_of_mass"], n["center_of_mass"]):
                p_f, p_n = c_f * t_f, c_n * t_n
                assert abs(p_f - p_n) <= gamma(2) * (abs(p_f) + abs(p_n))
            for key in ("total_mass", "total_seismic_weight", "center_of_mass"):
                n[key] = f[key]
    assert new == former
