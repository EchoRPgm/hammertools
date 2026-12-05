import sys
from pathlib import Path

from srctools import Vec
from srctools.vmf import Entity

from hammertools import autoprop
from hammertools.core import vmf as vmfio


class FakeRes:
    """Materiais do jogo: um lightmapped normal, uma água (fica de fora) e as texturas de 256x128."""
    read = None

    def __init__(self):
        import struct
        self.files = {
            "materials/dev/a.vmt": b'"LightmappedGeneric" { "$basetexture" "dev/a" "$surfaceprop" "metal" }',
            "materials/dev/agua.vmt": b'"Water" { "$basetexture" "dev/a" }',
            "materials/dev/a.vtf": b"VTF\0" + b"\0" * 12 + struct.pack("<HH", 256, 128) + b"\0" * 12,
        }
        self.read = lambda p, limit=None: (self.files.get(p.lower())[:limit] if limit else self.files.get(p.lower())) if p.lower() in self.files else None


def _room_with_details(room, n=4, mat="dev/a"):
    for i in range(n):
        blk = room.make_prism(Vec(i * 64, 0, 0), Vec(i * 64 + 32, 128, 16), mat).solid
        room.add_ent(Entity(room, {"classname": "func_detail"}, solids=[blk]))
    return room


def test_candidates_skip_big_and_water(room):
    _room_with_details(room)
    floor = room.make_prism(Vec(-1024, -1024, -32), Vec(1024, 1024, -16), "dev/a").solid
    room.add_ent(Entity(room, {"classname": "func_detail"}, solids=[floor]))
    agua = room.make_prism(Vec(0, 300, 0), Vec(32, 332, 16), "dev/agua").solid
    room.add_ent(Entity(room, {"classname": "func_detail"}, solids=[agua]))
    c = autoprop.candidates(room, autoprop.Materials(FakeRes()))
    assert len(c) == 4                                   # o piso grande e a água ficam como detail


def test_candidates_skip_hidden(room):
    # Ctrl+H do Hammer: o vbsp não compila o que está em bloco hidden; o auto-prop também não pode virar prop disso
    # (rp_surdonoso: as fontes do Propper que o autor escondeu viravam uma escada de prop na rua)
    _room_with_details(room, n=3)
    escondida = room.make_prism(Vec(0, 300, 0), Vec(32, 332, 16), "dev/a").solid
    room.add_ent(Entity(room, {"classname": "func_detail"}, solids=[escondida], hidden=True))
    brush_escondido = room.make_prism(Vec(64, 300, 0), Vec(96, 332, 16), "dev/a").solid
    brush_escondido.hidden = True
    room.add_ent(Entity(room, {"classname": "func_detail"}, solids=[brush_escondido]))
    c = autoprop.candidates(room, autoprop.Materials(FakeRes()))
    assert len(c) == 3
    assert all(not e.hidden and not s.hidden for e, s in c)


def test_candidates_skip_overlay_and_decal_targets(room):
    # rp_surdonoso: o painel func_detail com o logo do banco (info_overlay) virava prop e o overlay ficava sem face
    _room_with_details(room, n=3)
    painel = room.make_prism(Vec(0, 300, 0), Vec(32, 332, 16), "dev/a").solid
    room.add_ent(Entity(room, {"classname": "func_detail"}, solids=[painel]))
    room.create_ent("info_overlay", material="logo", origin="16 300 8", sides=str(painel.sides[0].id))
    pichado = room.make_prism(Vec(64, 300, 0), Vec(96, 332, 16), "dev/a").solid
    room.add_ent(Entity(room, {"classname": "func_detail"}, solids=[pichado]))
    room.create_ent("infodecal", texture="decals/x", origin="80 299 8")
    c = autoprop.candidates(room, autoprop.Materials(FakeRes()))
    assert len(c) == 3
    assert painel.id not in {s.id for _, s in c} and pichado.id not in {s.id for _, s in c}


def test_choose_meets_both_goals(room):
    _room_with_details(room)
    cands = autoprop.candidates(room, autoprop.Materials(FakeRes()))
    est = autoprop.Estimate(idx_total=80000, verts_total=70000,
                            idx_cost={s.id: 8000 for _, s in cands}, vert_cost={s.id: 4000 for _, s in cands})
    chosen, st = autoprop.choose(est, cands, calib=1.0, vcalib=1.0)
    assert st["suficiente"] and st["tira_idx"] >= st["need_idx"] and st["tira_verts"] >= st["need_verts"]
    est_ok = autoprop.Estimate(idx_total=1000, verts_total=1000)
    assert autoprop.choose(est_ok, cands, 1.0, 1.0)[0] == []          # já cabe: nada a converter


def test_choose_order_does_not_depend_on_candidate_order_or_float_noise(room):
    """A soma dos custos em ponto flutuante mudava na última casa entre processos (PYTHONHASHSEED) e a ordem dos
    prop_static no build/ mudava a cada compilação: BSP diferente com o mesmo mapa, cache do vvis/vrad sem acerto."""
    _room_with_details(room, n=8)
    cands = autoprop.candidates(room, autoprop.Materials(FakeRes()))
    # células de 512u: os 8 blocos caem em 1 célula; espalha para ter vários grupos com o mesmo custo
    for i, (_, s) in enumerate(cands):
        s.localise(Vec(i * 1024, 0, 0))
    base = {s.id: 1000.0 for _, s in cands}
    noisy = {sid: c + (1e-12 if k % 2 else 0) for k, (sid, c) in enumerate(base.items())}
    est = lambda cost: autoprop.Estimate(idx_total=80000, verts_total=1000, idx_cost=cost, vert_cost={})
    a, _ = autoprop.choose(est(base), cands, 1.0, 1.0)
    b, _ = autoprop.choose(est(noisy), list(reversed(cands)), 1.0, 1.0)
    assert [c.cell for c in a] == [c.cell for c in b] and len(a) > 1


def test_smd_rotated_and_origin_inside_detail(room):
    _room_with_details(room, n=1)
    mats = autoprop.Materials(FakeRes())
    (e, s), = autoprop.candidates(room, mats)
    cl = autoprop.Cluster((0, 0, 0), [(e, s)])
    origin, _name, files, vmts = autoprop.build_files(cl, mats, "m")
    lo, hi = s.get_bbox()
    assert lo.x <= origin.x <= hi.x and lo.y <= origin.y <= hi.y and lo.z <= origin.z <= hi.z
    pts = [tuple(map(float, l.split()[1:4])) for l in files["ref.smd"].splitlines() if l.startswith("0 ") and len(l.split()) == 12]
    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
    assert max(ys) - min(ys) == 32 and max(xs) - min(xs) == 128   # bloco 32 x 128 sai girado -90° (o studiomdl gira +90)
    assert "VertexLitGeneric" in vmts["dev_a"] and '"$surfaceprop" "metal"' in vmts["dev_a"]
    assert '$surfaceprop "metal"' in files["model.qc"] and "$staticprop" in files["model.qc"]


def test_apply_swaps_detail_for_props_with_fake_studiomdl(room, tmp_path, monkeypatch):
    _room_with_details(room)
    game = tmp_path / "game"
    (game.parent / "bin").mkdir(parents=True)
    vbsp = game.parent / "bin" / "vbsp"
    vbsp.write_text("")
    (game.parent / "bin" / "studiomdl").write_text("")
    out = tmp_path / "build" / "m.vmf"
    out.parent.mkdir()
    room.create_ent("prop_static", model="models/props_c17/oildrum001.mdl", origin="0 0 0",
                    disablevertexlighting="0")   # prop do próprio mapa, com o "0" que o Hammer++ grava em todo prop
    vmfio.save(room, out)
    from hammertools import lint
    monkeypatch.setattr(lint.Resources, "from_game", classmethod(lambda cls, *a, **k: FakeRes()))
    monkeypatch.setattr(autoprop, "estimate", lambda v: autoprop.Estimate(80000, 70000,
                        {s.id: 9000 for e in v.by_class["func_detail"] for s in e.solids},
                        {s.id: 9000 for e in v.by_class["func_detail"] for s in e.solids}))

    def fake_studiomdl(cmd, cwd):   # "compila": cria o .mdl onde o studiomdl criaria
        qc = Path(cmd[-1]).read_text()
        name = qc.split('"')[1]
        (game / "models" / name).parent.mkdir(parents=True, exist_ok=True)
        (game / "models" / name).write_text("mdl")
        return 0
    info = autoprop.apply(out, game, vbsp, 1.0, 1.0, log=lambda m: None, run=fake_studiomdl)
    v = vmfio.load(out)
    props = [e for e in v.entities if e["classname"] == "prop_static"]
    assert info["models"] == len([p for p in props if p["solid"] == "0" and "ht_prop" in p["model"]]) >= 1 and info["falhas"] == 0
    gen = [p for p in props if "ht_prop" in p["model"]]
    assert all(p["model"].startswith("models/ht_prop/m/") for p in gen)
    assert len(v.by_class["func_detail"]) < 4
    visual = [p for p in gen if p["solid"] == "0"]
    coll = [p for p in gen if p["solid"] == "6"]
    # o visível não tem colisão (o studiomdl fundia peças e tampava portas) nem faz sombra
    assert visual and all(p["disableshadows"] == "1" for p in visual)
    # a colisão vem de modelos à parte, nunca desenhados nem iluminados, e faz a sombra (forma exata dos brushes)
    assert coll and all(p["fademaxdist"] == "1" and p["disableshadows"] == "0" and p["disablevertexlighting"] == "1" for p in coll)
    assert {p["origin"] for p in coll} <= {p["origin"] for p in visual}
    # cada visível acende pelo próprio info_lighting (fora de brush), não pelo centro do modelo
    luzes = {e["targetname"]: e for e in v.by_class["info_lighting"]}
    assert all(p["lightingorigin"] in luzes for p in visual)
    # luz por vértice só nos gerados: o prop do mapa continua iluminado como antes (mapa não escurece)
    own = [p for p in props if "ht_prop" not in p["model"]]
    assert own and all(p["disablevertexlighting"] == "1" for p in own)
    qcs = [q.read_text() for q in (tmp_path / "build").rglob("model.qc")]
    assert any("$collisionmodel" not in q and "ref.smd" in q for q in qcs)
    assert any("$collisionmodel" in q and "$maxconvexpieces" in q for q in qcs)
    assert (game / "materials" / "models" / "ht_prop" / "m" / "dev_a.vmt").exists()
    # de novo com o mesmo conteúdo: tudo do cache, nenhuma chamada ao studiomdl
    vmfio.save(room, out)
    calls = []
    autoprop.apply(out, game, vbsp, 1.0, 1.0, log=lambda m: None, run=lambda c, d: calls.append(c) or 0)
    assert calls == []


def test_model_vmt_keeps_backslash_paths_literal():
    """VMT com barra invertida (custom_textures\\txt_chao): o Source não tem escapes; com escapes o \\t virava TAB e o
    prop gerado aparecia com o xadrez roxo (8 materiais do rp_surdonoso)."""
    res = FakeRes()
    res.files["materials/custom_textures/txt_chao.vmt"] = b'"LightmappedGeneric"\n{\n"$basetexture" "custom_textures\\txt_chao"\n}\n'
    res.files["materials/dunc_temp/vegas/w.vmt"] = b'"LightmappedGeneric" { "$basetexture" "dunc_temp\\vegas\\w" "$bumpmap" "dunc_temp\\vegas\\w_n" }'
    mats = autoprop.Materials(res)
    a = mats.model_vmt("custom_textures/txt_chao")
    b = mats.model_vmt("dunc_temp/vegas/w")
    assert '"$basetexture" "custom_textures/txt_chao"' in a
    assert '"$basetexture" "dunc_temp/vegas/w"' in b 
    assert "\t" not in a.replace('\t"$', '"$') and "\x0b" not in b


def test_model_vmt_sem_bumpmap():
    """Prop com $bumpmap não usa a luz por vértice assada: a calçada que virou prop ficava de outro tom e sem a
    sombra do poste ao lado da face de lightmap (rp_surdonoso_w_new, 2659 -9641 -316)."""
    res = FakeRes()
    res.files["materials/c/p.vmt"] = (b'"LightmappedGeneric" { "$basetexture" "c/p" "$bumpmap" "c/p_normal" '
                                      b'"$envmap" "env_cubemap" "$normalmapalphaenvmapmask" "1" }')
    v = autoprop.Materials(res).model_vmt("c/p")
    assert '"$basetexture" "c/p"' in v and '"$envmap"' in v
    assert "$bumpmap" not in v and "$normalmapalphaenvmapmask" not in v


def test_only_nodraw_among_tool_materials_goes_into_props():
    """toolsinvisibleladder virava colisão sólida dentro do prop (escada de mão que não sobe e parede invisível)."""
    res = FakeRes()
    res.files["materials/glass/janela.vmt"] = b'"LightmappedGeneric" { "$basetexture" "dev/a" "%compilenonsolid" "1" }'
    mats = autoprop.Materials(res)
    assert mats.usable("TOOLS/TOOLSNODRAW")
    for m in ("tools/toolsinvisibleladder", "tools/toolsplayerclip", "tools/toolsskip", "tools/toolstrigger", "glass/janela"):
        assert not mats.usable(m), m
    assert mats.usable("dev/a") and mats.surfaceprop("dev/a") == "metal"



def test_contact_colors_never_put_touching_brushes_together():
    """Batente esquerdo, verga e batente direito se tocam: no mesmo modelo de colisão viravam um casco só (porta)."""
    from srctools import VMF
    v = VMF()
    def box(lo, hi):
        return v.make_prism(Vec(*lo), Vec(*hi)).solid
    jamb_l, lintel, jamb_r = box((0, 0, 0), (8, 8, 100)), box((0, 0, 100), (60, 8, 108)), box((52, 0, 0), (60, 8, 100))
    far = box((500, 500, 0), (508, 508, 8))
    colors = autoprop.contact_colors([jamb_l, lintel, jamb_r, far])
    assert colors[0] != colors[1] and colors[2] != colors[1]
    assert len(set(colors)) == 2           # os batentes não se tocam: podem dividir o modelo


def test_same_group_in_any_order_gives_same_origin_and_model(room):
    """A ordem dos solids no grupo mudava entre compilações: com degraus iguais a origem mudava e o cache reaproveitava o
    modelo da outra origem (escada 128u abaixo, dentro da parede, no rp_surdonoso)."""
    _room_with_details(room, n=4)
    mats = autoprop.Materials(FakeRes())
    cands = autoprop.candidates(room, mats)
    a = autoprop.build_files(autoprop.Cluster((0, 0, 0), list(cands)), mats, "m")
    b = autoprop.build_files(autoprop.Cluster((0, 0, 0), list(reversed(cands))), mats, "m")
    assert a[0] == b[0] and a[1] == b[1] and a[2] == b[2]
    ca = autoprop.collision_models(autoprop.Cluster((0, 0, 0), list(cands)), a[0], mats, "m")
    cb = autoprop.collision_models(autoprop.Cluster((0, 0, 0), list(reversed(cands))), b[0], mats, "m")
    assert [n for n, _ in ca] == [n for n, _ in cb]


def _fake_studiomdl(game):
    def run(cmd, cwd):   # "compila": cria o .mdl onde o studiomdl criaria
        name = Path(cmd[-1]).read_text().split('"')[1]
        (game / "models" / name).parent.mkdir(parents=True, exist_ok=True)
        (game / "models" / name).write_text("mdl")
        return 0
    return run


def test_convert_picked_solids_with_collision_split(room, tmp_path):
    """ht prop: os solids escolhidos (mundo e detail) viram um visível + colisão separada, sem mexer no VMF."""
    _room_with_details(room, n=2)
    world = room.make_prism(Vec(200, 0, 0), Vec(232, 32, 32), "dev/a").solid
    room.add_brush(world)
    clip = room.make_prism(Vec(300, 0, 0), Vec(332, 32, 32), "tools/toolsplayerclip").solid
    room.add_brush(clip)
    agua = room.make_prism(Vec(400, 0, 0), Vec(432, 32, 32), "dev/agua").solid
    room.add_brush(agua)
    details = [s.id for e in room.by_class["func_detail"] for s in e.solids]
    game = tmp_path / "game"
    before = len(list(room.brushes))
    r = autoprop.convert(room, [*details, world.id, clip.id, agua.id, 999999], game, "Mapa X",
                         Path("studiomdl"), tmp_path / "work", autoprop.Materials(FakeRes()), _fake_studiomdl(game))
    assert sorted(r.removed) == sorted([*details, world.id])
    assert set(r.skipped) == {clip.id, agua.id, 999999}           # clip e água ficam como brush
    assert any("selar" in w for w in r.warnings)                   # tirou brush do mundo
    assert r.model.startswith("models/ht_prop/mapa_x/") and r.entities[0]["model"] == r.model
    props = [e for e in r.entities if e["classname"] == "prop_static"]
    assert props[0] is r.entities[0] and props[0]["solid"] == "0" and all(e["solid"] == "6" for e in props[1:])
    assert len(props) >= 2 and len({e["origin"] for e in props}) == 1
    # ponto de luz acima das faces de cima, ligado ao visível
    (luz,) = [e for e in r.entities if e["classname"] == "info_lighting"]
    assert props[0]["lightingorigin"] == luz["targetname"]
    assert len(list(room.brushes)) == before                        # o VMF não muda: quem aplica é o chamador


def test_convert_reports_studiomdl_failure(room, tmp_path):
    _room_with_details(room, n=1)
    ids = [s.id for e in room.by_class["func_detail"] for s in e.solids]
    r = autoprop.convert(room, ids, tmp_path / "game", "m", Path("studiomdl"), tmp_path / "work",
                         autoprop.Materials(FakeRes()), lambda c, d: 1)
    assert not r.entities and not r.removed and not r.model and any("studiomdl falhou" in w for w in r.warnings)


def test_isolate_prop_light_only_with_generated_props(room, monkeypatch):
    monkeypatch.delenv("HT_ALL_PROP_LIGHT", raising=False)
    own = room.create_ent("prop_static", model="models/props_c17/oildrum001.mdl", disablevertexlighting="0")
    assert autoprop.isolate_prop_light(room) == 0 and own["disablevertexlighting"] == "0"
    room.create_ent("prop_static", model="models/ht_prop/m/abc.mdl")
    assert autoprop.isolate_prop_light(room) == 1 and own["disablevertexlighting"] == "1"
    own["disablevertexlighting"] = "0"
    monkeypatch.setenv("HT_ALL_PROP_LIGHT", "1")                  # perfil final: luz por vértice em tudo
    assert autoprop.isolate_prop_light(room) == 0 and own["disablevertexlighting"] == "0"


def test_cli_prop_writes_new_vmf(room, tmp_path, monkeypatch, capsys):
    from hammertools import cli, lint
    _room_with_details(room, n=2)
    src = tmp_path / "m.vmf"
    vmfio.save(room, src)
    ids = [s.id for e in room.by_class["func_detail"] for s in e.solids]
    game = tmp_path / "garrysmod"
    game.mkdir()
    (game / "gameinfo.txt").write_text("")
    (tmp_path / "bin").mkdir()
    (tmp_path / "bin" / "studiomdl").write_text("")
    monkeypatch.setattr(lint.Resources, "from_game", classmethod(lambda cls, *a, **k: FakeRes()))
    real = autoprop.compile_jobs
    monkeypatch.setattr(autoprop, "compile_jobs", lambda j, m, g, s, run=None: real(j, m, g, s, _fake_studiomdl(game)))
    monkeypatch.setattr("hammertools.update.auto", lambda: None)
    assert cli.main(["prop", str(src), "--solids", ",".join(map(str, ids)), "--game", str(game), "--json"]) == 0
    import json
    out = json.loads(capsys.readouterr().out)
    assert sorted(out["removed"]) == sorted(ids) and out["entities"][0]["model"] == out["model"]
    assert cli.main(["prop", str(src), "--solids", str(ids[0]), "--game", str(game)]) == 0
    v = vmfio.load(tmp_path / "m_prop.vmf")
    assert len(v.by_class["func_detail"]) == 1 and any("ht_prop" in e["model"] for e in v.by_class["prop_static"])


def test_tessellate_divide_faces_grandes_sem_mudar_area_nem_orientacao():
    from srctools import Vec
    from hammertools import autoprop
    quad = [Vec(0, 0, 0), Vec(192, 0, 0), Vec(192, 192, 0), Vec(0, 192, 0)]
    tris = autoprop.tessellate(quad)
    area = sum(Vec.cross(b - a, c - a).mag() / 2 for a, b, c in tris)
    assert abs(area - 192 * 192) < 1e-6
    assert all(Vec.cross(b - a, c - a).z >= 0 for a, b, c in tris)        # mesma orientação do polígono
    assert max(max((b - a).mag(), (c - b).mag(), (a - c).mag()) for a, b, c in tris) <= 48 * 1.5
    pts = {(round(p.x, 3), round(p.y, 3)) for t in tris for p in t}
    assert (96.0, 0.0) in pts and (48.0, 0.0) in pts                     # aresta dividida em partes iguais
    small = [Vec(0, 0, 0), Vec(32, 0, 0), Vec(32, 32, 0)]
    assert autoprop.tessellate(small) == [(small[0], small[1], small[2])]


def test_excluded_le_nao_converter(tmp_path):
    from hammertools import autoprop
    p = tmp_path / "m.autoprop.json"
    assert autoprop.excluded(p) == set()
    p.write_text('{"nao_converter": [12, "34"]}')
    assert autoprop.excluded(p) == {12, 34}
    p.write_text("lixo")
    assert autoprop.excluded(p) == set()


def test_lighting_point_fica_acima_da_face_de_cima_e_fora_de_brush(room):
    # escada de vários andares: o centro da caixa cai dentro da laje; o ponto de luz sai da maior face de cima livre
    slab = room.make_prism(Vec(-64, -64, 96), Vec(64, 64, 112), "dev/a").solid          # laje do mundo
    room.add_brush(slab)
    low = room.make_prism(Vec(-32, -32, 0), Vec(32, 32, 8), "dev/a").solid               # degrau sob a laje
    big = room.make_prism(Vec(200, 0, 0), Vec(328, 128, 16), "dev/a").solid              # patamar livre, maior
    cl = autoprop.Cluster((0, 0, 0), [(None, low), (None, big)])
    p = autoprop.lighting_point(cl, autoprop.SolidIndex(room))
    assert p == Vec(264, 64, 16 + autoprop.LIGHT_LIFT)
    # hint/skip e clip por cima não tapam a luz
    room.add_brush(room.make_prism(Vec(190, -10, 20), Vec(340, 140, 60), "tools/toolshint").solid)
    room.add_brush(room.make_prism(Vec(190, -10, 20), Vec(340, 140, 60), "tools/toolsplayerclip").solid)
    assert autoprop.lighting_point(cl, autoprop.SolidIndex(room)) == p
    # o patamar coberto por outro brush: cai para o degrau
    room.add_brush(room.make_prism(Vec(190, -10, 20), Vec(340, 140, 60), "dev/a").solid)
    assert autoprop.lighting_point(cl, autoprop.SolidIndex(room)) == Vec(0, 0, 8 + autoprop.LIGHT_LIFT)
    # tudo coberto: sem ponto (o prop fica com o illumposition)
    room.add_brush(room.make_prism(Vec(-40, -40, 9), Vec(40, 40, 40), "dev/a").solid)
    assert autoprop.lighting_point(cl, autoprop.SolidIndex(room)) is None


def test_prop_keyvalues_liga_o_visivel_ao_info_lighting():
    ents = autoprop.prop_keyvalues("models/ht_prop/m", Vec(1, 2, 3), [("abc", None), ("abc_c", None)], Vec(4, 5, 6))
    vis, col, luz = ents
    assert vis["lightingorigin"] == luz["targetname"] == "ht_luz_abc" and "lightingorigin" not in col
    assert luz["classname"] == "info_lighting" and luz["origin"] == "4 5 6"
    assert len(autoprop.prop_keyvalues("models/ht_prop/m", Vec(1, 2, 3), [("abc", None)])) == 1


def test_cleanup_keeps_models_of_other_builds_of_the_same_map(tmp_path):
    # dois builds do mesmo mapa (worktree principal e a da otimização) dividem models/ht_prop/<mapa>: a limpeza de um
    # não pode apagar o que o outro usa (o vbsp do outro perdia os props visíveis)
    import os
    import time
    from hammertools import autoprop
    d = tmp_path / "models"
    autoprop.write_manifest(d, tmp_path / "a" / "build" / "m.vmf", ["aaaaaaaaaaaa", "aaaaaaaaaaaa_c"])
    autoprop.write_manifest(d, tmp_path / "b" / "build" / "m.vmf", ["bbbbbbbbbbbb"])
    assert autoprop.manifests_in_use(d) == {"aaaaaaaaaaaa", "aaaaaaaaaaaa_c", "bbbbbbbbbbbb"}
    # manifesto do mesmo build é sobrescrito, não somado
    autoprop.write_manifest(d, tmp_path / "b" / "build" / "m.vmf", ["cccccccccccc"])
    assert "bbbbbbbbbbbb" not in autoprop.manifests_in_use(d)
    # build abandonado (manifesto velho) deixa de segurar os modelos
    old = next(p for p in d.glob(".ht_build_*.json") if "aaaa" in p.read_text())
    t = time.time() - (autoprop.MANIFEST_DAYS + 1) * 86400
    os.utime(old, (t, t))
    assert autoprop.manifests_in_use(d) == {"cccccccccccc"} and not old.exists()
