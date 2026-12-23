"""The public member axes are those of the fem3d and fem2d stiffness matrices."""

import pytest
from struct_core import BeamElement, ElasticMaterial, Node, RectangularSection, StructuralModel, Support
from struct_load import member_local_axes


@pytest.mark.parametrize("roll", [0.0, 30.0, 90.0])
@pytest.mark.parametrize("end", [(0.0, 0.0, 3.0), (0.0, 0.0, -3.0), (4.0, 0.0, 0.0), (0.0, 5.0, 0.0), (3.0, 4.0, 2.0)])
def test_the_axes_are_those_of_fem3d(end, roll):
    adapters = pytest.importorskip("fem3d.adapters")
    nodes = [Node(id=1, x=0.0, y=0.0, z=0.0), Node(id=2, x=end[0], y=end[1], z=end[2])]
    model = StructuralModel(
        dimension="3D", nodes=nodes, supports=[Support.fixed_3d(1)],
        materials=[ElasticMaterial(id="M", E=1.0e7, nu=0.2, unit_weight=0.0)],
        sections=[RectangularSection(id="S", b=0.3, h=0.9, material_id="M")],
        elements=[BeamElement(id="E", start_node=1, end_node=2, section_id="S", roll_angle=roll)])
    solver = adapters.model_from_core(model, units="kN, m")
    (element,) = solver.elements.values() if isinstance(solver.elements, dict) else solver.elements
    _, *axes = member_local_axes(*nodes, is_2d=False, roll_angle_deg=roll)
    for ours, theirs in zip(axes, element.rotation_matrix_3x3(), strict=True):
        assert ours == pytest.approx(tuple(theirs), abs=1e-12)
