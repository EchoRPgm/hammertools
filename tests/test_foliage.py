import math
from pathlib import Path

from srctools import Vec

from hammertools.cli import build
from hammertools.core import vmf as vmfio
from hammertools.generators.foliage import _inside
from conftest import base_room


def _rt(v, tmp_path: Path):
    src, out = tmp_path / "m.vmf", tmp_path / "m_built.vmf"
    vmfio.save(v, src)
    _, _, warnings = build(src, out)
    return vmfio.load(out), warnings


def _props(built, model=None):
    return [e for e in built.entities if e["classname"] == "prop_static" and (model is None or e["model"] == model)]


def _area(v, a, b, name="f", **kv):
    kv.setdefault("model1", "models/props_foliage/shrub_01a.mdl")
    v.create_ent("ht_foliage", origin=a, targetname=name, **kv)
    v.create_ent("ht_foliage_end", origin=b, targetname=name)


def test_rectangle_on_floor_spacing_and_determinism(room, tmp_path):
    _area(room, "-256 -256 0", "256 128 0", spacing="48", fade_min="900", fade_max="1200", solid="0")
    built, warnings = _rt(room, tmp_path)
    assert warnings == []
    props = _props(built)
    assert len(props) > 40                                  # 512 x 384 com 48 de espaçamento
    pts = [Vec.from_str(e["origin"]) for e in props]
    for p in pts:
        assert -256 <= p.x <= 256 and -256 <= p.y <= 128
        assert abs(p.z) < 1e-6                              # apoiado no piso da sala (z=0)
    for i, p in enumerate(pts):
        for q in pts[i + 1:]:
            assert math.hypot(p.x - q.x, p.y - q.y) >= 48 - 0.02
    e = props[0]
    assert (e["solid"], e["fademindist"], e["fademaxdist"], e["disableshadows"]) == ("0", "900", "1200", "0")
    assert e["angles"].split()[0] == "0.00" and e["angles"].split()[2] == "0.00"   # em pé, só yaw
    again, _ = _rt(room, tmp_path)
    assert [x["origin"] for x in _props(again)] == [x["origin"] for x in props]  # mesmo VMF, mesmos props


def test_seed_density_and_max_count(room, tmp_path):
    _area(room, "-256 -256 0", "256 256 0", "a", spacing="64")
    _area(room, "-256 -256 0", "256 256 0", "b", spacing="64", seed="2", avoid_props="0")
    built, _ = _rt(room, tmp_path)
    vg = {g.name: g.id for g in vmfio._find_visgroup(built, vmfio.GENERATED_VISGROUP).child_groups}
    a = sorted(e["origin"] for e in _props(built) if vg["a"] in e.visgroup_ids)
    b = sorted(e["origin"] for e in _props(built) if vg["b"] in e.visgroup_ids)
    assert a and b and a != b
    v2 = base_room()
    _area(v2, "-256 -256 0", "256 256 0", spacing="32", density="50", max_count="20")
    built2, _ = _rt(v2, tmp_path)
    assert len(_props(built2)) == 20


def test_only_on_grass_texture(room, tmp_path):
    patch = room.make_prism(Vec(0, 0, 0), Vec(128, 128, 8), "dev/dev_measuregeneric01b")
    patch.top.mat = "nature/grass_ap01"
    room.add_brush(patch.solid)
    _area(room, "-256 -256 0", "256 256 0", spacing="24", materials="GRASS")
    built, warnings = _rt(room, tmp_path)
    props = _props(built)
    assert props and warnings == []
    for e in props:
        p = Vec.from_str(e["origin"])
        assert 0 <= p.x <= 128 and 0 <= p.y <= 128 and abs(p.z - 8) < 1e-6
    room2 = base_room()
    room2.add_brush(room2.make_prism(Vec(0, 0, 0), Vec(128, 128, 8), "nature/grass_ap01").solid)
    _area(room2, "-256 -256 0", "256 256 0", spacing="24", exclude_materials="grass")
    for e in _props(_rt(room2, tmp_path)[0]):
        p = Vec.from_str(e["origin"])
        assert not (0 < p.x < 128 and 0 < p.y < 128)


def test_polygon_with_nodes(room, tmp_path):
    room.create_ent("ht_foliage", origin="0 0 0", targetname="tri", model1="models/props_foliage/shrub_01a.mdl", spacing="32")
    room.create_ent("ht_foliage_node", origin="512 0 0", targetname="tri", order="1")
    room.create_ent("ht_foliage_end", origin="0 512 0", targetname="tri")
    built, warnings = _rt(room, tmp_path)
    props = _props(built)
    assert warnings == [] and len(props) > 30
    tri = [(0, 0), (512, 0), (0, 512)]
    for e in props:
        p = Vec.from_str(e["origin"])
        assert _inside(tri, p.x, p.y)


def test_slope_limit_and_align(room, tmp_path):
    # rampa de 45° (z = x) de x 0..256
    from hammertools.core import brush
    ramp = brush.from_planes(room, [
        ((0, 0, 0), (-1, 0, 1), "nature/grass_ap01"), ((0, 0, 0), (0, 0, -1), "tools/toolsnodraw"),
        ((256, 0, 0), (1, 0, 0), "tools/toolsnodraw"), ((0, 256, 0), (0, 1, 0), "tools/toolsnodraw"),
        ((0, -256, 0), (0, -1, 0), "tools/toolsnodraw"),
    ])
    room.add_brush(ramp)
    _area(room, "-256 -128 0", "256 128 0", "flat", spacing="48", max_slope="30")
    _area(room, "16 -128 0", "240 128 0", "lean", spacing="48", max_slope="60", align="1", ray_up="512", avoid_props="0")
    built, _ = _rt(room, tmp_path)
    vg = {g.name: g.id for g in vmfio._find_visgroup(built, vmfio.GENERATED_VISGROUP).child_groups}
    flat = [Vec.from_str(e["origin"]) for e in _props(built) if vg["flat"] in e.visgroup_ids]
    assert flat and all(p.x <= 0.01 for p in flat)          # rampa de 45° > 30°: só no piso
    lean = [e for e in _props(built) if vg["lean"] in e.visgroup_ids]
    assert lean
    for e in lean:
        p = Vec.from_str(e["origin"])
        assert abs(p.z - p.x) < 0.05                        # em cima da rampa (z = x)
        pitch, yaw, roll = map(float, e["angles"].split())
        from srctools.math import Angle, Vec as V
        up = V(0, 0, 1) @ Angle(pitch, yaw, roll)
        assert abs(up.x + math.sqrt(0.5)) < 0.01 and abs(up.z - math.sqrt(0.5)) < 0.01  # normal da rampa


def test_on_generated_terrain_even_when_listed_first(room, tmp_path):
    _area(room, "-448 -448 0", "448 448 0", spacing="64", ray_up="256")   # antes do terreno no VMF
    room.create_ent("ht_terrain", origin="-512 -512 0", targetname="t", tile="512", power="3", amplitude="96", thickness="16")
    room.create_ent("ht_terrain_end", origin="512 512 0", targetname="t")
    built, warnings = _rt(room, tmp_path)
    props = _props(built)
    assert warnings == [] and len(props) > 50
    from hammertools.core import geom
    tris = [t for s in built.brushes for t in geom.disp_triangles(s)]
    for e in props[:25]:
        p = Vec.from_str(e["origin"])
        hits = [t for t in (geom.ray_triangle(Vec(p.x, p.y, 1000), Vec(0, 0, -1), tri) for tri in tris) if t is not None]
        assert hits and abs((1000 - min(hits)) - p.z) < 0.05  # no relevo, não no plano z=0
    assert max(Vec.from_str(e["origin"]).z for e in props) > 10


def test_avoids_existing_props_and_warns_without_models(room, tmp_path):
    room.create_ent("prop_static", origin="0 0 0", model="models/props_c17/oildrum001.mdl")
    _area(room, "-128 -128 0", "128 128 0", spacing="32")
    room.create_ent("ht_foliage", origin="0 0 0", targetname="vazio")
    room.create_ent("ht_foliage_end", origin="64 64 0", targetname="vazio")
    built, warnings = _rt(room, tmp_path)
    assert any("vazio" in w and "nenhum modelo" in w for w in warnings)
    for e in _props(built, "models/props_foliage/shrub_01a.mdl"):
        p = Vec.from_str(e["origin"])
        assert math.hypot(p.x, p.y) >= 24 - 0.02


def test_marquee_vs_buried_points(room, tmp_path):
    """Raio que nasce dentro da marquise (64..200) sai pelo fundo dela e acha o piso: vale. Raio que nasce dentro
    de uma parede que desce até o piso: o ponto está enterrado e fica sem prop (não planta dentro de prédio)."""
    room.add_brush(room.make_prism(Vec(-64, -64, 64), Vec(64, 64, 200), "dev/dev_measuregeneric01b").solid)
    room.add_brush(room.make_prism(Vec(200, -256, 0), Vec(264, 256, 300), "dev/dev_measuregeneric01b").solid)
    _area(room, "-128 -128 0", "320 128 0", spacing="24", ray_up="128", avoid_props="0")
    built, _ = _rt(room, tmp_path)
    pts = [Vec.from_str(e["origin"]) for e in _props(built)]
    assert {round(p.z, 2) for p in pts} == {0.0}
    assert any(abs(p.x) < 60 and abs(p.y) < 60 for p in pts)          # debaixo da marquise
    assert not any(200 < p.x < 264 for p in pts)                      # dentro da parede
    assert any(p.x > 264 for p in pts)                                # depois da parede
