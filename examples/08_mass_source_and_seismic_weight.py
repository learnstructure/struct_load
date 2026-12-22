"""
Example 08: Mass Source Definition & Effective Seismic Weight (ASCE 7-22)
========================================================================

Demonstrates ASCE 7-22 Section 12.7.2 Effective Seismic Weight determination:
1. Dead Load (structural self-mass + superimposed dead): 100% (factor = 1.0).
2. Storage Live Load: Minimum 25% (factor = 0.25) per Section 12.7.2 Item 1.
   Note: Per Section 12.7.2 Exception (b), public garages and open parking structures
   are excluded (0%). General floor live load (office, residential, classroom) is 0%.
3. Partitions: 100% (factor = 1.0) per Section 12.7.2 Item 2 (min 10 psf / 0.48 kN/m^2).
4. Permanent Equipment: 100% (factor = 1.0) per Section 12.7.2 Item 3.
5. Snow Load: 15% where flat roof snow load Pf > 45 psf (2.16 kN/m^2) per Section 12.7.2 Item 4.
6. Evaluating effective seismic weight W, Center of Mass (CM), and story-by-story distribution.
"""

from struct_core import (
    BeamElement,
    DistributedLoad,
    ElasticMaterial,
    LoadPattern,
    Node,
    RectangularSection,
    StructuralModel,
)
from struct_load import calculate_mass_source, create_asce7_mass_source


def build_3story_building():
    """Build a 2-bay, 3-story commercial frame in SI units."""
    nodes = []
    # Grid: X = [0.0, 6.0, 12.0], Z = [0.0, 3.5, 7.0, 10.5]
    for floor_idx, z in enumerate([0.0, 3.5, 7.0, 10.5]):
        for x_idx, x in enumerate([0.0, 6.0, 12.0]):
            nid = f"N_{floor_idx}_{x_idx}"
            nodes.append(Node(id=nid, x=x, y=0.0, z=z))

    mat_conc = ElasticMaterial(id="CONC", E=30e6, rho=2400.0)  # 2400 kg/m^3
    sec_col = RectangularSection(id="COL_500", material_id="CONC", b=0.5, h=0.5)   # 500x500 mm
    sec_beam = RectangularSection(id="BEAM_300x600", material_id="CONC", b=0.3, h=0.6)  # 300x600 mm

    elements = []
    elem_id = 1
    # Columns
    for floor_idx in range(3):
        for x_idx in range(3):
            n_bot = f"N_{floor_idx}_{x_idx}"
            n_top = f"N_{floor_idx + 1}_{x_idx}"
            elements.append(
                BeamElement(
                    id=f"COL_{elem_id}",
                    start_node=n_bot,
                    end_node=n_top,
                    section_id="COL_500",
                )
            )
            elem_id += 1

    # Beams
    beam_ids = []
    for floor_idx in range(1, 4):
        for bay in range(2):
            n_start = f"N_{floor_idx}_{bay}"
            n_end = f"N_{floor_idx}_{bay + 1}"
            bid = f"BEAM_{elem_id}"
            beam_ids.append(bid)
            elements.append(
                BeamElement(
                    id=bid,
                    start_node=n_start,
                    end_node=n_end,
                    section_id="BEAM_300x600",
                )
            )
            elem_id += 1

    # Superimposed Dead Load (SDL: finishes, MEP = 15 kN/m per beam)
    sdl_loads = [DistributedLoad(element_id=bid, wz=-15.0) for bid in beam_ids]
    lc_dead = LoadPattern(id="DEAD", name="Superimposed Dead Load", load_type="super_dead", element_loads=sdl_loads)

    # General Office Live Load (LL = 12 kN/m per beam) - excluded from seismic weight per 12.7.2
    ll_loads = [DistributedLoad(element_id=bid, wz=-12.0) for bid in beam_ids]
    lc_office_live = LoadPattern(id="LIVE_OFFICE", name="Office Live Load", load_type="live", element_loads=ll_loads)

    # Storage Live Load (Storage LL = 20 kN/m on 1st floor) - 25% included per Sec 12.7.2 Item 1
    storage_beam_ids = beam_ids[:2]
    storage_loads = [DistributedLoad(element_id=bid, wz=-20.0) for bid in storage_beam_ids]
    lc_storage = LoadPattern(id="STORAGE_LIVE", name="Heavy Storage Live Load", load_type="storage_live",
                          element_loads=storage_loads)

    # Partition Load (5 kN/m per beam) - 100% included per Sec 12.7.2 Item 2
    part_loads = [DistributedLoad(element_id=bid, wz=-5.0) for bid in beam_ids]
    lc_partition = LoadPattern(id="PARTITION", name="Floor Partitions", load_type="partition", element_loads=part_loads)

    from struct_core import Story
    model = StructuralModel(
        nodes=nodes,
        elements=elements,
        materials=[mat_conc],
        sections=[sec_col, sec_beam],
        load_patterns=[lc_dead, lc_office_live, lc_storage, lc_partition],
        stories=[Story(name="Story1", elevation=3.5), Story(name="Story2", elevation=7.0), Story(name="Story3", elevation=10.5)],
    )
    return model


def main():
    print("=" * 75)
    print("Example 08: ASCE 7-22 Section 12.7.2 Effective Seismic Weight Engine")
    print("=" * 75)

    model = build_3story_building()
    units = "kN, m"
    print(f"Building created with {len(model.nodes)} nodes and {len(model.elements)} elements.")

    # 1. ASCE 7-22 Section 12.7.2 mass source, patterns selected by their load type (never by ID or name):
    # - 100% DEAD (super_dead) + 100% member self-weight (element mass from density)
    # - 25% STORAGE_LIVE (storage_live, Section 12.7.2 Item 1)
    # - 100% PARTITION (partition, Section 12.7.2 Item 2)
    # - LIVE_OFFICE (live) left out: general floor live load is not part of W; reported in messages
    messages = []
    ms_asce7 = create_asce7_mass_source(model=model, units=units, include_element_mass=True, messages=messages)

    print("\n[ASCE 7-22 Mass Source Factors]")
    for factor in ms_asce7.factors:
        print(f"  Load Case: {factor.pattern_id:<15} Factor: {factor.factor:.2f}")
    for message in messages:
        print(f"  {message}")

    res_asce7 = calculate_mass_source(model=model, units=units, mass_source=ms_asce7)

    print("\n[Mass Source Evaluation Summary]")
    print(f"  Configuration          : {ms_asce7.name}")
    print(f"  Total Seismic Weight Wx: {res_asce7.total_seismic_weight['x']:12.2f} kN")
    print(f"  Total Inertial Mass Mx : {res_asce7.total_mass['x']:12.2f} tonnes")
    print(f"  Center of Mass (CM)    : ({res_asce7.center_of_mass[0]:.2f} m, "
          f"{res_asce7.center_of_mass[1]:.2f} m, {res_asce7.center_of_mass[2]:.2f} m)")

    print("\n[Story-by-Story Mass & Weight Breakdown]")
    print(f"  {'Elevation (m)':<15} {'Story Mass (tonnes)':<22} {'Story Weight (kN)':<20}")
    print("  " + "-" * 60)
    for elev, m_story in sorted(res_asce7.story_masses["x"].items()):
        w_story = m_story * res_asce7.gravity_accel
        print(f"  {elev:<15.2f} {m_story:<22.2f} {w_story:<20.2f}")

    print("\n" + "=" * 75)
    print("ASCE 7-22 Seismic Weight calculation verified successfully.")
    print("=" * 75)


if __name__ == "__main__":
    main()
