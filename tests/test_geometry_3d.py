"""
Tests for 3D/2D geometry sensing and story elevation detection in struct_load.
"""

import pytest
from struct_core import Diaphragm, ElasticMaterial, Node, ShellElement, ShellSection, Story, StructuralModel
from struct_load.engine.geometry import (
    detect_model_dimensionality,
    detect_stories,
    get_beam_elevation,
    get_beam_length,
    get_beam_span_and_orientation,
    is_horizontal_beam,
    resolve_base_elevation,
)
from helpers import build_3d_frame_model


def test_detect_dimensionality():
    model_3d = build_3d_frame_model()
    assert detect_model_dimensionality(model_3d) == "3d"

    # 2D frame (z=0 for all nodes)
    nodes_2d = [
        Node(id=1, x=0.0, y=0.0, z=0.0),
        Node(id=2, x=6.0, y=0.0, z=0.0),
        Node(id=3, x=0.0, y=3.5, z=0.0),
        Node(id=4, x=6.0, y=3.5, z=0.0),
    ]
    model_2d = StructuralModel(nodes=nodes_2d, elements=[])
    assert detect_model_dimensionality(model_2d) == "2d"


def test_detect_dimensionality_coplanar_shells_and_diaphragms_are_3d():
    """Models with dimension=None whose nodes are coplanar (span_z=0) are still 3D when
    they carry shell_elements or diaphragms (3D-only entities in struct_core/fem2d); plain
    coplanar 2D X-Y and X-Z frames without shells or diaphragms stay 2D."""
    nodes_xy = [
        Node(id=1, x=0.0, y=0.0, z=0.0),
        Node(id=2, x=4.0, y=0.0, z=0.0),
        Node(id=3, x=4.0, y=4.0, z=0.0),
        Node(id=4, x=0.0, y=4.0, z=0.0),
    ]
    shell_model = StructuralModel(
        nodes=nodes_xy,
        materials=[ElasticMaterial(id="C", E=25.0e6, nu=0.2, unit_weight=24.0)],
        shell_sections=[ShellSection(id="S", material_id="C", thickness=0.2)],
        shell_elements=[ShellElement(id="SH1", node_ids=[1, 2, 3, 4], section_id="S")],
    )
    assert detect_model_dimensionality(shell_model) == "3d"
    assert detect_stories(shell_model) == []

    diaphragm_model = StructuralModel(
        nodes=[Node(id=i, x=n.x, y=n.y, z=3.5) for i, n in enumerate(nodes_xy, start=1)],
        diaphragms=[Diaphragm(id="D1", node_ids=[1, 2, 3, 4], axis="z")],
    )
    assert detect_model_dimensionality(diaphragm_model) == "3d"
    assert detect_stories(diaphragm_model) == []

    plain_xy = StructuralModel(nodes=nodes_xy, elements=[])
    plain_xz = StructuralModel(
        vertical_axis="z",
        nodes=[
            Node(id=1, x=0.0, y=0.0, z=0.0),
            Node(id=2, x=6.0, y=0.0, z=0.0),
            Node(id=3, x=0.0, y=0.0, z=3.5),
            Node(id=4, x=6.0, y=0.0, z=3.5),
        ],
        elements=[],
    )
    assert detect_model_dimensionality(plain_xy) == "2d"
    assert detect_model_dimensionality(plain_xz) == "2d"


def test_detect_stories_3d():
    model_3d = build_3d_frame_model()
    stories = detect_stories(model_3d)
    assert stories == [Story(name="Story1", elevation=3.5), Story(name="Story2", elevation=7.0)]

    msgs = []
    assert resolve_base_elevation(model_3d, messages=msgs) == 0.0
    assert any("lowest support elevation" in m for m in msgs)

    model_3d.base_elevation = 0.0
    msgs2 = []
    assert resolve_base_elevation(model_3d, messages=msgs2) == 0.0
    assert msgs2 == []

    # Without base_elevation or supports, resolve_base_elevation refuses instead of defaulting to 0
    model_no_sup = StructuralModel(nodes=[Node(id=1, x=0.0, y=0.0, z=10.0)])
    with pytest.raises(ValueError, match="no base_elevation"):
        resolve_base_elevation(model_no_sup)


def test_is_horizontal_beam_3d():
    model_3d = build_3d_frame_model()
    nodes_map = {n.id: n for n in model_3d.nodes}
    c1 = next(e for e in model_3d.elements if e.id == "C1")
    b1 = next(e for e in model_3d.elements if e.id == "B1")

    assert not is_horizontal_beam(c1, nodes_map, is_3d=True)
    assert is_horizontal_beam(b1, nodes_map, is_3d=True)
    assert get_beam_elevation(b1, nodes_map, is_3d=True) == 3.5

    length, orientation = get_beam_span_and_orientation(b1, nodes_map, is_3d=True)
    assert length == pytest.approx(6.0)
    assert orientation == "x"

    b2 = next(e for e in model_3d.elements if e.id == "B2")
    length2, orientation2 = get_beam_span_and_orientation(b2, nodes_map, is_3d=True)
    assert length2 == pytest.approx(5.0)
    assert orientation2 == "y"
