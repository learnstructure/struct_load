from struct_core import MassSource
import pytest
from struct_core import BeamElement, ElasticMaterial, Node, RectangularSection, StructuralModel, Support
from struct_load import calculate_mass_source, calculate_self_weight


@pytest.mark.parametrize("obj", [1., .5])
def test_section_weight_and_mass(obj):
    model = StructuralModel(
        dimension="3D",
        nodes=[Node(id=0, x=0, y=0), Node(id=1, x=4, y=0)],
        materials=[ElasticMaterial(id="m", E=25e6, unit_weight=24)],
        sections=[RectangularSection(id="s", material_id="m", b=.3, h=.5,
                                     stiffness_modifiers={"A": .1, "mass": .8, "weight": .6})],
        elements=[BeamElement(id="b", start_node=0, end_node=1, section_id="s",
                              stiffness_modifiers={"mass": obj, "weight": obj})],
        supports=[Support.fixed_3d(0)],
    )
    assert -calculate_self_weight(model, units="kN, m").element_loads[0].wz == pytest.approx(3.6 * .6 * obj)
    assert calculate_mass_source(model, mass_source=MassSource(include_element_mass=True, include_added_mass=True), units="kN, m").total_mass["X"] == pytest.approx(14.4 * .8 * obj / 9.80665)
