import math
from pathlib import Path

from srctools import Vec
from srctools.vmf import Entity

from hammertools.cli import build
from hammertools.core import vmf as vmfio
from conftest import base_room


def _rt(v, tmp_path: Path):
    src, out = tmp_path / "m.vmf", tmp_path / "m_built.vmf"
    vmfio.save(v, src)
    _, _, warnings = build(src, out)
    return vmfio.load(out), warnings


def _ents(built, classname, name):
    return [e for e in built.entities if e["classname"] == classname
            and (e.get("targetname") or "").startswith(f"{name}_l")]


def _area(v, a, b, name="rl", **kv):
    v.create_ent("ht_roomlight", origin=a, targetname=name, **kv)
    v.create_ent("ht_roomlight_end", origin=b, targetname=name)


def _light_value(e):
    return int(e["_light"].split()[-1])


def test_grid_grows_with_area_and_lights_follow_ceiling(room, tmp_path):
    _area(room, "-256 -256 0", "256 256 0", spacing="192")
    built, warnings = _rt(room, tmp_path)
    assert warnings == []
    spots, fills = _ents(built, "light_spot", "rl"), _ents(built, "light", "rl")
    props = [e for e in built.entities if e["classname"] == "prop_static"
             and e["model"] == "models/props_c17/light_cagelight01_on.mdl"]
    assert len(spots) == len(fills) == len(props) == 9        # 512x512 com espaçamento 192 -> 3x3
    for s, f, p in zip(spots, fills, props):
        assert _light_value(s) == 560 and _light_value(f) == 240   # 800 total: 70% spot, 30% omni
        assert s["_quadratic_attn"] == "1" and f["_quadratic_attn"] == "1"
        assert s["pitch"] == "-90"                                 # reto pra baixo
        assert s["_distance"] == f["_distance"] == "1536"          # 3x a altura do teto (512)
        sp, pp = Vec.from_str(s["origin"]), Vec.from_str(p["origin"])
        assert abs(sp.z - 504) < 1e-6 and abs(pp.z - 512) < 1e-6   # luz -8 do teto, luminária no teto
    pts = sorted((round(Vec.from_str(s["origin"]).x), round(Vec.from_str(s["origin"]).y)) for s in spots)
    assert pts == sorted((x, y) for x in (-171, 0, 171) for y in (-171, 0, 171))


def test_small_area_single_centered_light(room, tmp_path):
    _area(room, "-50 -40 0", "50 40 0", spacing="192")
    built, warnings = _rt(room, tmp_path)
    assert warnings == []
    spots = _ents(built, "light_spot", "rl")
    assert len(spots) == 1
    assert Vec.from_str(spots[0]["origin"]).x == 0 and Vec.from_str(spots[0]["origin"]).y == 0


def test_brightness_scales_with_ceiling_height(room, tmp_path):
    """Mesma área com teto a 128: força = 0.015*h^2 arredondado e clampado; cone automático cobre o espaçamento."""
    room.add_brush(room.make_prism(Vec(-512, -512, 128), Vec(512, 512, 192), "dev/dev_measuregeneric01b").solid)
    _area(room, "-256 -256 0", "256 256 0", spacing="192")
    built, _ = _rt(room, tmp_path)
    s = _ents(built, "light_spot", "rl")[0]
    f = _ents(built, "light", "rl")[0]
    assert _light_value(s) == 172 and _light_value(f) == 74     # total 246 (0.015*128^2), 70/30
    assert s["_light"].startswith("255 244 220 ")
    assert s["_distance"] == "384"
    h, spc = 128.0, 192.0
    cone = max(25.0, min(60.0, math.degrees(math.atan(0.75 * spc / h))))
    assert abs(float(s["_cone"]) - cone) < 0.06 and abs(float(s["_inner_cone"]) - round(cone * 0.6, 1)) < 0.01


def test_low_room_clamps_cone_and_explicit_brightness(room, tmp_path):
    room.add_brush(room.make_prism(Vec(-512, -512, 64), Vec(512, 512, 128), "dev/dev_measuregeneric01b").solid)
    _area(room, "-256 -256 0", "256 256 0", spacing="192")
    _area(room, "300 -256 0", "400 -156 0", "fixo", brightness="255 255 255 300", cone="40")
    built, _ = _rt(room, tmp_path)
    s = _ents(built, "light_spot", "rl")[0]
    assert float(s["_cone"]) == 60.0            # atan(0.75*192/64) = 66 -> clampado
    sf = _ents(built, "light_spot", "fixo")[0]
    ff = _ents(built, "light", "fixo")[0]
    assert sf["_light"] == "255 255 255 210" and ff["_light"] == "255 255 255 90"   # 300 explícito, 70/30
    assert sf["_cone"] == "40.0" and sf["_inner_cone"] == "24.0"


def test_explicit_brightness_intensity_only_uses_color(room, tmp_path):
    _area(room, "-128 -128 0", "128 128 0", brightness="300", color="200 220 255")
    built, _ = _rt(room, tmp_path)
    s = _ents(built, "light_spot", "rl")[0]
    f = _ents(built, "light", "rl")[0]
    assert s["_light"] == "200 220 255 210" and f["_light"] == "200 220 255 90"


def test_no_ceiling_falls_back_to_height_and_warns(tmp_path):
    v = base_room()
    v.entities.clear()          # tira as luzes da sala-padrão
    for s in list(v.brushes):
        v.remove_brush(s)       # tira paredes/teto: só o piso
    v.add_brush(v.make_prism(Vec(-512, -512, 0), Vec(512, 512, 16), "dev/dev_measuregeneric01b").solid)
    _area(v, "-128 -128 16", "128 128 16")
    built, warnings = _rt(v, tmp_path)
    assert any("sem teto" in w for w in warnings)
    s = _ents(built, "light_spot", "rl")[0]
    assert abs(Vec.from_str(s["origin"]).z - (16 + 128 - 8)) < 1e-6   # piso 16 + height 128 - 8
    assert _light_value(s) == 172                                     # força pela altura de fallback


def test_ceiling_in_func_detail_counts_and_solid_below_is_skipped(room, tmp_path):
    s = room.make_prism(Vec(-512, -512, 256), Vec(512, 512, 320), "dev/dev_measuregeneric01b").solid
    room.add_ent(Entity(room, {"classname": "func_detail"}, solids=[s]))
    room.add_brush(room.make_prism(Vec(-32, -32, 0), Vec(32, 32, 64), "dev/dev_measuregeneric01b").solid)  # mesa no centro
    _area(room, "-256 -256 0", "256 256 0", spacing="192")
    built, _ = _rt(room, tmp_path)
    spots = _ents(built, "light_spot", "rl")
    assert len(spots) == 9
    for e in spots:
        assert abs(Vec.from_str(e["origin"]).z - (256 - 8)) < 1e-6     # teto do func_detail, não da mesa
    center = [e for e in spots if abs(Vec.from_str(e["origin"]).x) < 1 and abs(Vec.from_str(e["origin"]).y) < 1]
    assert center                                             # ponto embaixo da mesa usa o teto real


def test_max_count_truncates_and_degenerate_warns(room, tmp_path):
    _area(room, "-512 -512 0", "512 512 0", spacing="16", max_count="3")
    built, warnings = _rt(room, tmp_path)
    assert len(_ents(built, "light_spot", "rl")) == 3
    assert any("truncado" in w for w in warnings)
    v2 = base_room()
    _area(v2, "0 0 0", "0 100 0")
    built2, warnings2 = _rt(v2, tmp_path)
    assert not _ents(built2, "light_spot", "rl")
    assert any("área degenerada" in w for w in warnings2)


def test_deterministic(room, tmp_path):
    _area(room, "-300 -200 0", "300 200 0", spacing="111")
    built, _ = _rt(room, tmp_path)
    again, _ = _rt(room, tmp_path)
    key = lambda v: sorted((e["classname"], e["origin"], e.get("targetname", "")) for e in v.entities
                           if (e.get("targetname") or "").startswith("rl_"))
    assert key(built) == key(again)
