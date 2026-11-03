"""CLI `ht`: build, list-markers, lint."""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from hammertools.core import vmf as vmfio
from hammertools.generators import REGISTRY, SINGLE, ordered


def cmd_list(args) -> int:
    v = vmfio.load(args.vmf)
    groups = vmfio.group_markers(vmfio.markers(v))
    if not groups:
        print("nenhum marcador ht_* no mapa")
        return 0
    for g in groups.values():
        roles = ", ".join(f"{vmfio.role_of(e)}@{e['origin']}" for e in g.ents)
        print(f"{g.classname:14} {g.name:20} {roles}")
    return 0


def build(src: Path, out: Path, game: str | None = None, cubemaps: bool = False, keep: list | None = None
          ) -> tuple[int, int, list[str]]:
    """Retorna (grupos processados, solids gerados, warnings). `keep` (lista) recebe o VMF gravado, para quem segue
    trabalhando nele não carregar o arquivo de novo."""
    from hammertools.core import models
    models.GAMEDIR = game
    v = vmfio.load(src)
    vmfio.strip_visgroup(v, vmfio.PREVIEW_VISGROUP)  # preview é descartável; o build regenera tudo
    groups = vmfio.group_markers(vmfio.markers(v))
    warnings: list[str] = []
    n_solids = 0
    for g in ordered(groups.values()):
        gen = REGISTRY.get(g.classname)
        if gen is None:
            warnings.append(f"{g.classname}: sem gerador registrado")
            continue
        res = gen(v, g)
        warnings.extend(res.warnings)
        vmfio.add_generated(v, g.name, res.solids, res.ents, vmfio.detail_for(g, res.detail))
        n_solids += len(res.solids)
        for e in g.ents:
            vmfio.park_marker(v, e)
    if cubemaps:
        from hammertools.generators.cubemaps import auto_cubemaps
        n = auto_cubemaps(v)
        vmfio.add_generated(v, "cubemaps_auto", [], [e for e in v.entities if e["classname"] == "env_cubemap" and not e.visgroup_ids], True)
        warnings.append(f"cubemaps automáticos: {n} env_cubemap sob luzes")
    vmfio.save(v, out)
    if keep is not None:
        keep.append(v)
    return len(groups), n_solids, warnings


def preview(src: Path, game: str | None = None) -> tuple[int, int, list[str]]:
    """Gera a geometria DENTRO do mapa fonte (visgroup ht_preview), sem esconder marcadores.
    Roda de novo = apaga o preview anterior e regenera. Retorna (grupos, solids, warnings)."""
    from hammertools.core import models
    models.GAMEDIR = game
    v = vmfio.load(src)
    vmfio.strip_visgroup(v, vmfio.PREVIEW_VISGROUP)
    groups = vmfio.group_markers(vmfio.markers(v))
    warnings: list[str] = []
    n_solids = 0
    for g in ordered(groups.values()):
        gen = REGISTRY.get(g.classname)
        if gen is None:
            warnings.append(f"{g.classname}: sem gerador registrado")
            continue
        res = gen(v, g)
        warnings.extend(res.warnings)
        vmfio.add_preview(v, g.name, res.solids, res.ents, vmfio.detail_for(g, res.detail))
        n_solids += len(res.solids)
    vmfio.save(v, src)
    return len(groups), n_solids, warnings


def clear_preview(src: Path) -> int:
    """Tira o preview do fonte. Só regrava quando havia preview: a gravação passa pelo srctools, que perde o que
    ele não conhece (vertices_plus do Hammer++, CRLF); regravar sempre apagava isso do mapa a cada compilação."""
    if vmfio.PREVIEW_VISGROUP.encode() not in src.read_bytes():
        return 0
    v = vmfio.load(src)
    n = vmfio.strip_visgroup(v, vmfio.PREVIEW_VISGROUP)
    if n:
        vmfio.save(v, src)
    return n


def cmd_gen(args) -> int:
    from hammertools import genserve
    if not args.serve:
        print("uso: ht gen --serve (um pedido JSON por linha; ver hammertools/genserve.py)", file=sys.stderr)
        return 2
    return genserve.serve(args.game or os.environ.get("HT_GAME"))


def cmd_preview(args) -> int:
    src = Path(args.vmf)
    if src.stem.endswith("_built"):
        print("recuse: preview é pro VMF fonte", file=sys.stderr)
        return 2
    if args.clear:
        n = clear_preview(src)
        print(f"{src}: preview removido ({n} objeto(s)); recarregue no Hammer++")
        return 0
    n_groups, n_solids, warnings = preview(src, args.game)
    for w in warnings:
        print(f"aviso: {w}", file=sys.stderr)
    print(f"{src}: preview de {n_groups} marcador(es), {n_solids} brush(es) no visgroup ht_preview (recarregue no Hammer++)")
    return 0


def cmd_build(args) -> int:
    src = Path(args.vmf)
    if src.stem.endswith("_built"):
        print("recuse: não faça build de um _built.vmf, use o VMF fonte", file=sys.stderr)
        return 2
    out = Path(args.out) if args.out else src.with_name(f"{src.stem}_built.vmf")
    out.parent.mkdir(parents=True, exist_ok=True)
    n_groups, n_solids, warnings = build(src, out, args.game, args.cubemaps)
    for w in warnings:
        print(f"aviso: {w}", file=sys.stderr)
    print(f"{out}: {n_groups} marcador(es), {n_solids} brush(es) gerados")
    return 0


def cmd_lint(args) -> int:
    from hammertools import lint
    v = vmfio.load(args.vmf)
    checks = set(lint.ALL_CHECKS)
    if args.only:
        checks = {c.strip() for c in args.only.split(",")}
    if args.skip:
        checks -= {c.strip() for c in args.skip.split(",")}
    bad = checks - set(lint.ALL_CHECKS)
    if bad:
        print(f"checagem desconhecida: {', '.join(sorted(bad))} (válidas: {', '.join(lint.ALL_CHECKS)})", file=sys.stderr)
        return 2
    need_res = checks & {"textures", "models", "leak", "nodraw", "perf"}
    res = lint.Resources.from_game(args.game, args.bsp, args.extra or ()) if need_res else lint.Resources()
    compiled = Path(args.compiled) if args.compiled else None
    if compiled is None and checks & {"phantom", "lightstyles"}:
        guess = Path(args.vmf).with_suffix(".bsp")  # o ht-vbsp copia o .bsp pra junto do fonte
        if guess.exists() and guess.stat().st_mtime >= Path(args.vmf).stat().st_mtime:
            compiled = guess
    # o BSP sai do VMF do build/ (tampas de leak pintadas, cópias lm de material, auto-prop): é contra ele que as faces
    # do BSP se comparam; contra o fonte, as tampas e as cópias viravam "face fantasma"
    built = Path(args.vmf).parent / "build" / Path(args.vmf).name
    compiled_vmf = (vmfio.load(built) if compiled is not None and built.exists()
                    and built.stat().st_mtime >= Path(args.vmf).stat().st_mtime else None)
    rep = lint.run(v, res, checks, grid=args.grid, detail_grid=args.detail_grid, voxel=args.voxel, compiled=compiled,
                   compiled_vmf=compiled_vmf)
    ign = Path(args.ignore) if args.ignore else Path(args.vmf).with_suffix(".lintignore.json")
    if ign.exists():
        import json
        n = lint.apply_ignore(rep, json.loads(ign.read_text()))
        print(f"{n} ocorrência(s) ignorada(s) por {ign.name}")
    if "tjunctions" in rep.ran:
        fixp = Path(args.tjfix) if args.tjfix else Path(args.vmf).with_suffix(".tjfix.json")
        if fixp.exists():
            import json
            lint.apply_tjfix(rep, json.loads(fixp.read_text()), stale=fixp.stat().st_mtime < Path(args.vmf).stat().st_mtime)
    if args.json is not None:
        import json as _json   # "json" é local mais acima nesta função (import condicional do tjfix)
        out = lint.report_json(rep)
        if args.json in ("", "-"):
            print(_json.dumps(out, ensure_ascii=False))
        else:
            Path(args.json).write_text(_json.dumps(out, ensure_ascii=False), encoding="utf-8")
    if args.json not in ("", "-"):
        print(lint.format_report(rep, args.max))
    if args.html is not None:
        out = Path(args.html) if args.html else Path(args.vmf).with_suffix(".lint.html")
        lint.write_html(rep, out, Path(args.vmf).name, args.cluster_radius, args.area_size)
        print(f"relatório: {out}")
        if not args.no_open:
            import webbrowser
            webbrowser.open(out.resolve().as_uri())
    if rep.leak_path and args.pointfile:
        pf = Path(args.vmf).with_suffix(".lin")
        lint.write_pointfile(pf, rep.leak_path)
        print(f"pointfile do leak: {pf} (Hammer++: Map > Load Pointfile)")
    return 1 if rep.errors else 0


def cmd_content(args) -> int:
    """Monta a pasta de conteúdo do mapa (dependências que o jogo ainda não enxerga)."""
    import logging, shutil
    logging.getLogger("srctools").setLevel(logging.ERROR)
    from hammertools import content, lint
    from hammertools.core.gma import find_addons
    gd = lint._find_game(args.game)
    if gd is None:
        print("pasta do jogo não encontrada (use --game)", file=sys.stderr)
        return 2
    vmf_path = Path(args.vmf)
    v = vmfio.load(vmf_path)
    stem = vmf_path.stem.removesuffix("_built")
    out = Path(args.out) if args.out else gd / "addons" / f"{stem}_content"
    # o que o jogo já enxerga (VPKs + jogos montados + addons), SEM a própria pasta de saída
    res_game = lint.Resources.from_game(gd, None, (), addons=True)
    from srctools.game import Game
    fs = Game(gd).get_filesystem()
    for mdir in lint._mountable_games(gd):
        for sub in Game(mdir).get_filesystem().systems:
            fs.add_sys(sub[0] if isinstance(sub, tuple) else sub)
    from hammertools.core.gma import AddonIndex
    gmas = find_addons(gd)
    idx = AddonIndex(gmas)
    out_prefix = str(out.resolve())

    def game_has(p):
        p = content.norm(p)
        if p in idx:
            return True
        try:
            f = fs[p]
            return not str(getattr(f, "path", "")).startswith(out_prefix) and out_prefix not in str(getattr(f.sys, "path", ""))
        except FileNotFoundError:
            return False

    def game_read(p):
        p = content.norm(p)
        try:
            with fs[p].open_bin() as f:
                return f.read()
        except FileNotFoundError:
            return idx.read(p) if p in idx else None

    sources: list = []
    if args.base_only:
        # para versionar/compartilhar o mapa (Git do EchoHammer): só os VPKs do GMod base (garrysmod/ e sourceengine/)
        # contam como "o jogador tem"; o que vem de addons, workshop, arquivos soltos e jogos montáveis (CS:S...) é
        # copiado: quem entra no servidor não tem os mesmos addons nem o CS:S montado
        from hammertools import pack
        base_has, _ = pack.base_filesystem(gd, mount=False)

        def in_base(p):
            return bool(base_has(content.norm(p)))
        installed_has = game_has
        sources.append(content.Source("addons, jogos montáveis e arquivos soltos", lambda p: installed_has(p) and not in_base(p),
                                      lambda p: game_read(p) or b""))
        game_has = in_base
    for b in args.bsp or []:
        sources.append(content.source_bsp(Path(b)))
    for d in args.extra or []:
        sources.append(content.source_dir(Path(d)))
    for g in args.gma or []:
        sources.append(content.source_gma(Path(g)))
    auto = [] if args.no_auto else content.map_bsps_in_addons(gmas, stem, args.all_map_paks)
    sources += auto
    print("fontes:", *(f"  - {s.name}" for s in sources) or ["  (nenhuma)"], sep="\n")
    res = content.resolve(v, game_has, game_read, sources)
    print(f"{res.roots} recursos citados pelo mapa; {len(res.in_game)} arquivos o jogo já tem; {len(res.copy)} a copiar; {len(res.missing)} faltando")
    if args.dry_run:
        for p, src in sorted(res.copy.items())[: args.max]:
            print(f"  + {p}  ({src})")
    else:
        if out.exists() and args.clean:
            shutil.rmtree(out)
        n = content.write(res, sources, out, f"{stem} content")
        print(f"gravados {n} arquivos em {out}")
    if res.missing:
        print("faltando (em nenhuma fonte):")
        for m in sorted(res.missing)[: args.max]:
            print(f"  - {m}")
        if len(res.missing) > args.max:
            print(f"  ... +{len(res.missing) - args.max}")
    return 0


def _seal_report(r) -> list[str]:
    lines = []
    for lo, hi in r.boxes:
        c = (lo + hi) / 2
        lines.append(f"  tampa {hi.x - lo.x:.0f}x{hi.y - lo.y:.0f}x{hi.z - lo.z:.0f}  setpos {c.x:.0f} {c.y:.0f} {c.z:.0f}")
    return lines


def cmd_seal(args) -> int:
    """Fecha os vãos de leak com toolsskybox num VMF novo."""
    from hammertools import lint, seal
    src = Path(args.vmf)
    out = Path(args.out) if args.out else src.with_name(src.stem + "_sealed.vmf")
    v = vmfio.load(src)
    res = lint.Resources.from_game(args.game, None, ())
    r = seal.seal(v, res, args.voxel)
    if not r.sealed:
        print(f"não consegui selar: {r.reason}", file=sys.stderr)
        return 1
    if not r.boxes:
        print("não vaza; nada a fazer")
        return 0
    print(f"{r.leaked_before} entidade(s) alcançavam o vazio; {len(r.boxes)} tampa(s) de toolsskybox (voxel {r.voxel:.0f}):")
    print("\n".join(_seal_report(r)))
    vmfio.save(v, out)
    print(f"gravado: {out}  (confira as tampas no jogo; o certo é fechar esses vãos no Hammer)")
    return 0


def cmd_optimize(args) -> int:
    """Junta blocos retangulares fatiados (reduz t-junctions) num VMF novo."""
    from hammertools import optimize
    src = Path(args.vmf)
    out = Path(args.out) if args.out else src.with_name(f"{src.stem}_opt.vmf")
    if out.resolve() == src.resolve():
        print("recuse: a saída não pode ser o próprio fonte", file=sys.stderr)
        return 2
    v = vmfio.load(src)
    before = after = None
    if not args.no_measure:
        from hammertools import lint
        before = lint.run(v, lint.Resources(), {"tjunctions"}).data.get("tjunctions_total", 0)
    classify = optimize.default_classify
    try:
        from hammertools import lint as _lint
        seals = _lint.Resources.from_game(args.game).material_seals
        nonseal = _lint.NONSEAL_TOOLS
        if seals is not None:
            def classify(m: str) -> str:
                if m in nonseal or (m.startswith("tools/") and m != _lint.NODRAW):
                    return m
                return "solid" if m.startswith("tools/") or seals(m) else "translucent"
    except Exception as e:  # sem jogo: modo conservador
        print(f"aviso: sem os materiais do jogo ({e}); só junta brushes com o mesmo conjunto de materiais", file=sys.stderr)
    res = optimize.optimize(v, classify)
    if not args.no_measure:
        after = lint.run(v, lint.Resources(), {"tjunctions"}).data.get("tjunctions_total", 0)
    n = sum(res.merged.values())
    print(f"{res.boxes} caixas alinhadas de {res.solids} brushes; {n} junção(ões): "
          + (", ".join(f"{k} {c}" for k, c in res.merged.most_common()) or "nenhuma"))
    if before is not None:
        pct = 100 * (before - after) / before if before else 0
        print(f"t-junctions (índices estimados): {before} -> {after} ({pct:.0f}% a menos; limite do vbsp 65536)")
    if args.dry_run:
        return 0
    vmfio.save(v, out)
    print(f"gravado: {out}")
    return 0


def _content_dirs(gd: Path, stem: str) -> list[Path]:
    """Addons de conteúdo do mapa: <mapa>_content ou um cujo nome (sem _content) é prefixo do mapa
    (rp_surdonoso_w_content serve o rp_surdonoso_w_new). O mais específico primeiro."""
    addons = gd / "addons"
    exact = addons / f"{stem}_content"
    found = [exact] if exact.is_dir() else []
    if addons.is_dir():
        for d in sorted(addons.iterdir(), key=lambda p: -len(p.name)):
            if d.is_dir() and d.name.lower().endswith("_content") and d != exact and stem.lower().startswith(d.name[:-8].lower()):
                found.append(d)
    return found or [exact]


def cmd_pack(args) -> int:
    """Embute no BSP compilado o conteúdo que o mapa usa e o GMod base não tem."""
    from hammertools import autoprop, content, lint, pack
    src = Path(args.vmf)
    bsp_in = Path(args.bsp) if args.bsp else src.with_suffix(".bsp")
    if not bsp_in.exists():
        print(f"não achei o BSP compilado ({bsp_in}); use --bsp", file=sys.stderr)
        return 2
    out = Path(args.out) if args.out else bsp_in.with_name(f"{bsp_in.stem}_packed.bsp")
    gd = lint._find_game(args.game)
    # o que foi compilado é o build/ (auto-prop, tampas de leak...): é dele que saem as referências
    built = src.parent / "build" / src.name
    refs = built if built.exists() and built.stat().st_mtime >= src.stat().st_mtime else src
    if refs != src:
        print(f"referências de {refs} (o VMF que o ht-vbsp compilou)")
    dirs = [Path(d) for d in (args.source or [])] or _content_dirs(gd, src.stem)
    sources = [content.source_dir(d) for d in dirs if Path(d).is_dir()]
    sources += [content.source_gma(Path(g)) for g in (args.gma or [])]
    # modelos e materiais gerados pelo auto-prop ficam soltos no jogo (studiomdl grava lá)
    ap = autoprop.safe(src.stem)
    for rel in (f"models/{autoprop.MODEL_DIR}/{ap}", f"materials/models/{autoprop.MODEL_DIR}/{ap}"):
        if (gd / rel).is_dir():
            sources.append(content.source_subdir(gd, rel))
    # versões publicadas do mapa (Workshop e garrysmod/maps): o pakfile delas tem o conteúdo que já foi junto
    if not args.no_published:
        from hammertools.core.gma import find_addons
        pub = content.map_bsps_in_addons(find_addons(gd), src.stem)
        skip = {bsp_in.resolve(), out.resolve()}
        for b in sorted((gd / "maps").glob("*.bsp")) if (gd / "maps").is_dir() else []:
            st = b.stem.lower()
            if b.resolve() not in skip and (src.stem.lower().startswith(st) or st.startswith(src.stem.lower())):
                pub.append(content.source_bsp(b))
        if pub:
            print("BSPs publicados como fonte: " + ", ".join(s.name for s in pub))
        sources += pub
    if not sources:
        # nada a embutir não é erro (o pack roda no fim da compilação do EchoHammer, mapa sem conteúdo próprio)
        print(f"nada a embutir: nenhuma fonte de conteúdo ({', '.join(map(str, dirs))}); `ht content` monta uma, ou passe --source")
        return 0
    has, read = pack.base_filesystem(gd, mount=not args.no_css)
    inplace = out.resolve() == bsp_in.resolve()
    target = out.with_name(out.name + ".tmp") if inplace else out
    r = pack.pack(vmfio.load(refs), bsp_in, target, sources, has, read, dry_run=args.dry_run)
    if inplace and not args.dry_run:
        os.replace(target, out)
    from collections import Counter
    kinds = Counter(p.split("/")[0] for p in r.added)
    print(f"{len(r.added)} arquivo(s) embutidos ({r.bytes_added / 1e6:.1f} MB): " + ", ".join(f"{k} {n}" for k, n in kinds.most_common()))
    print(f"{r.kept} já estavam no pakfile; {len(r.missing)} dependência(s) não achadas em nenhuma fonte")
    for m in sorted(r.missing)[: args.max]:
        print(f"  faltando: {m}")
    if not args.dry_run:
        print(f"gravado: {out} ({out.stat().st_size / 1e6:.1f} MB)")
    return 0


def _out_path(args, suffix: str) -> Path:
    src = Path(args.vmf)
    out = Path(args.out) if args.out else src.with_name(f"{src.stem}_{suffix}.vmf")
    if out.resolve() == src.resolve():
        raise SystemExit("recuse: a saída não pode ser o próprio fonte")
    return out


def cmd_rename(args) -> int:
    from hammertools import rename
    v = vmfio.load(args.vmf)
    r = rename.rename(v, args.pattern, args.replacement)
    for old, new in sorted(r.mapping.items()):
        print(f"  {old} -> {new}")
    print(f"{len(r.mapping)} nome(s); {r.entities} entidade(s), {r.keyvalues} keyvalue(s), {r.outputs} output(s) atualizados")
    for line in r.review:
        print(f"  revisar (curinga): {line}")
    if r.mapping and not args.dry_run:
        out = _out_path(args, "renomeado")
        vmfio.save(v, out)
        print(f"gravado: {out}")
    return 0


def cmd_retexture(args) -> int:
    from hammertools import retexture
    table = retexture.load_table(args.table) if args.table else []
    table += [tuple(x.split("=", 1)) for x in (args.set or [])]
    table = [(a.lower().replace("\\", "/"), b) for a, b in table]
    if not table:
        print("nada a trocar: use --table arquivo.toml ([materiais] \"origem\" = \"destino\") ou --set origem=destino", file=sys.stderr)
        return 2
    size_of = None
    if args.rescale:
        from hammertools import lint
        res = lint.Resources.from_game(args.game, args.bsp)
        size_of = lambda m: lint.texture_size(res, m)
    v = vmfio.load(args.vmf)
    r = retexture.retexture(v, table, size_of)
    for src, n in r.used.items():
        print(f"  {src}: {n}")
    print(f"{r.faces} face(s) e {r.entities} entidade(s) trocadas")
    if not args.dry_run:
        out = _out_path(args, "retex")
        vmfio.save(v, out)
        print(f"gravado: {out}")
    return 0


def cmd_lightmap(args) -> int:
    from hammertools import lightmap
    v = vmfio.load(args.vmf)
    mixed = lightmap.report(v)
    print(f"{len(mixed)} material(is) com escalas de lightmap misturadas (emendas de luz visíveis):")
    for m, c in sorted(mixed.items(), key=lambda kv: -sum(kv[1].values()))[: args.max]:
        print(f"  {m}: " + ", ".join(f"{k} ({n} faces)" for k, n in c.most_common()))
    rules = [(a, int(b)) for a, b in (x.split("=", 1) for x in (args.set or []))]
    if not rules and not args.uniform:
        return 0
    n = lightmap.normalize(v, rules, uniform=args.uniform)
    print(f"{n} face(s) mudaram de escala")
    if not args.dry_run:
        out = _out_path(args, "lightmap")
        vmfio.save(v, out)
        print(f"gravado: {out}")
    return 0


def cmd_detail(args) -> int:
    from hammertools import fix, lint
    v = vmfio.load(args.vmf)
    n = fix.fix_small_world(v, lint.Resources.from_game(args.game))
    print(f"{n} brush(es) de mundo pequenos/finos longe do vazio -> func_detail")
    if n and not args.dry_run:
        out = _out_path(args, "detail")
        vmfio.save(v, out)
        print(f"gravado: {out}  (compile e confira leak: o ht-vbsp avisa)")
    return 0


def cmd_diff(args) -> int:
    from hammertools import diffvmf
    a, b = vmfio.load(args.a), vmfio.load(args.b)
    if args.markdown:
        print(diffvmf.markdown(diffvmf.compare(a, b), args.titulo or f"Diff do mapa `{Path(args.b).name}`"), end="")
        return 0
    lines = diffvmf.diff(a, b)
    print("\n".join(lines) if lines else "sem diferenças")
    return 0


def cmd_overlay(args) -> int:
    from hammertools import overlay
    a, b = vmfio.load(args.a), vmfio.load(args.b)
    res = overlay.compare(a, b, tol=args.tol)
    print("\n".join(overlay.report(res, args.top)))
    if args.png:
        box = None
        if args.box:
            box = tuple(args.box)
        elif args.em:
            x, y, r = args.em
            box = (x - r, y - r, x + r, y + r)
        w, h, upp = overlay.render(res, args.png, box, args.escala, args.zmin, args.zmax)
        print(f"imagem {args.png} ({w}x{h}, {upp:.2f} u/px; cinza igual, laranja mudou, vermelho só em A, azul só em B)")
    return 0


def cmd_fix(args) -> int:
    """Consertos automáticos seguros num VMF novo (hoje: material de modelo em brush -> cópia LightmappedGeneric)."""
    from hammertools import fix, lint
    src = Path(args.vmf)
    out = Path(args.out) if args.out else src.with_name(f"{src.stem}_fix.vmf")
    if out.resolve() == src.resolve():
        print("recuse: a saída não pode ser o próprio fonte", file=sys.stderr)
        return 2
    res = lint.Resources.from_game(args.game, args.bsp)
    v = vmfio.load(src)
    r = fix.fix_model_shaders(v, res, args.prefix or f"{src.stem}_fix")
    for old, new in r.replaced.items():
        print(f"  {old} -> {new}")
    print(f"{len(r.replaced)} material(is) de modelo trocados em {r.faces} face(s) de brush")
    if not args.no_fade:
        print(f"{fix.fix_fades(v, res)} prop_static ganharam distância de desaparecer")
    if args.detail_small:
        print(f"{fix.fix_small_world(v, res)} brush(es) de mundo pequenos -> func_detail")
    if args.nodraw_hidden:
        print(f"{fix.nodraw_hidden_detail(v)} face(s) de detail escondidas -> nodraw")
    if args.dry_run:
        return 0
    content = Path(args.content) if args.content else lint._find_game(args.game) / "addons" / f"{src.stem}_content"
    for p in fix.write_materials(r, content):
        print(f"  gravado {p}")
    vmfio.save(v, out)
    print(f"gravado: {out}  (os .vmt novos precisam ir junto com o mapa: pasta de conteúdo ou pakfile)")
    return 0


def cmd_prop(args) -> int:
    """Propper: solids escolhidos viram prop_static (o mesmo gerador do auto-prop). O EchoHammer chama com --json e
    aplica as entidades no editor; sem --json grava <mapa>_prop.vmf."""
    import json
    from hammertools import autoprop, compile as _compile, lint
    src = Path(args.vmf)
    gd = lint._find_game(args.game)
    if gd is None:
        print("não achei o jogo (gameinfo.txt): use --game ou HT_GAME", file=sys.stderr)
        return 2
    studiomdl = _compile.find_tool(gd, "studiomdl")
    if studiomdl is None:
        print("studiomdl não encontrado em bin/ do jogo (defina HT_STUDIOMDL)", file=sys.stderr)
        return 2
    ids = [int(x) for x in ",".join(args.solids).replace(" ", ",").split(",") if x.strip()]
    map_name = args.map_name or src.stem
    v = vmfio.load(src)
    work = autoprop.work_dir(src.parent / "build" / "ht_prop", f"prop:{src.resolve()}")
    r = autoprop.convert(v, ids, gd, map_name, studiomdl, work)
    if args.json:
        o = r.origin
        print(json.dumps({"model": r.model, "origin": f"{o.x:g} {o.y:g} {o.z:g}" if o else "", "entities": r.entities,
                          "removed": r.removed, "skipped": {str(k): m for k, m in r.skipped.items()},
                          "warnings": r.warnings}, ensure_ascii=False))
        return 0 if r.entities else 1
    for sid, why in r.skipped.items():
        print(f"  solid {sid} fica como brush: {why}")
    for w in r.warnings:
        print(f"aviso: {w}")
    if not r.entities:
        return 1
    print(f"{len(r.removed)} solid(s) -> {r.model} + {sum(e['classname'] == 'prop_static' for e in r.entities) - 1} modelo(s) de colisão")
    gone = set(r.removed)
    for s in [s for s in v.brushes if s.id in gone]:
        v.remove_brush(s)
    for e in list(v.entities):
        if e.solids and any(s.id in gone for s in e.solids):
            e.solids = [s for s in e.solids if s.id not in gone]
            if not e.solids:
                v.remove_ent(e)
    from srctools.vmf import Entity
    for kv in r.entities:
        v.add_ent(Entity(v, dict(kv)))
    out = _out_path(args, "prop")
    vmfio.save(v, out)
    print(f"gravado: {out}")
    return 0


def main(argv=None) -> int:
    from hammertools import __version__, setup_hammer, update
    ap = argparse.ArgumentParser(prog="ht", description="hammertools: marcadores ht_* -> geometria")
    ap.add_argument("--version", action="version", version=f"hammertools {__version__}")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("update", help="atualiza pelo último release do GitHub (automático 1x por dia no fim dos comandos)")
    p.add_argument("--check", action="store_true", help="só diz se há versão nova")
    p.add_argument("--auto", choices=("on", "off"), help="liga/desliga o auto-update")
    p.add_argument("--token", help="grava o token de leitura do GitHub (repo privado)")
    p.set_defaults(fn=update.cmd_update)
    p = sub.add_parser("setup", help="integra ao Hammer++ do GMod: FGD, atalho do lint e sequências 'ht lint'/'ht final'")
    p.add_argument("--game", help="pasta GarrysMod (padrão: a da Steam)")
    p.add_argument("--refresh", action="store_true", help=argparse.SUPPRESS)
    p.set_defaults(fn=setup_hammer.cmd_setup)
    p = sub.add_parser("build", help="gera geometria dos marcadores num novo VMF")
    p.add_argument("vmf"); p.add_argument("-o", "--out"); p.add_argument("--game", help="pasta com gameinfo.txt (ou env HT_GAME) pra ler modelos")
    p.add_argument("--cubemaps", action="store_true", help="também planta um env_cubemap sob cada luz (sem repetir vizinhos)"); p.set_defaults(fn=cmd_build)
    p = sub.add_parser("preview", help="gera a geometria dentro do próprio VMF fonte (visgroup ht_preview) pra ver no Hammer++")
    p.add_argument("vmf"); p.add_argument("--game", help="pasta com gameinfo.txt (ou env HT_GAME)")
    p.add_argument("--clear", action="store_true", help="só remove o visgroup ht_preview do fonte"); p.set_defaults(fn=cmd_preview)
    p = sub.add_parser("gen", help="geradores ht_* como serviço para editores (EchoHammer): --serve lê JSON por linha")
    p.add_argument("--serve", action="store_true", help="um pedido JSON por linha no stdin, uma resposta por linha")
    p.add_argument("--game", help="pasta com gameinfo.txt (ou env HT_GAME)"); p.set_defaults(fn=cmd_gen)
    p = sub.add_parser("list-markers", help="lista marcadores ht_* do mapa")
    p.add_argument("vmf"); p.set_defaults(fn=cmd_list)
    p = sub.add_parser("lint", help="checagens pré-compile (texturas, modelos, leak, nodraw, duplicados, sobreposição, grid, I/O)")
    p.add_argument("vmf")
    p.add_argument("--game", help="pasta com gameinfo.txt (padrão: HT_GAME ou a instalação do GMod)")
    p.add_argument("--bsp", help="BSP compilado do mapa: conta os arquivos embutidos (pakfile) como existentes")
    p.add_argument("--extra", action="append", help="pasta extra com materials/ e models/ (repetível)")
    p.add_argument("--only", help="só estas checagens, separadas por vírgula")
    p.add_argument("--skip", help="pular estas checagens")
    p.add_argument("--grid", type=float, default=1.0)
    p.add_argument("--detail-grid", action="store_true", help="também checa grade em func_detail")
    p.add_argument("--voxel", type=float, help="resolução do teste de leak/nodraw (padrão automático)")
    p.add_argument("--pointfile", action="store_true", help="grava <mapa>.lin com o caminho do leak")
    p.add_argument("--max", type=int, default=15, help="máximo de itens listados por categoria")
    p.add_argument("--json", nargs="?", const="-", default=None, metavar="ARQUIVO",
                   help="resultado estruturado (pro EchoHammer e outras ferramentas); sem arquivo ou '-' = stdout "
                        "(e não imprime o texto)")
    p.add_argument("--html", nargs="?", const="", default=None, metavar="ARQUIVO",
                   help="gera o relatório geral (painel de prioridades + abas por checagem) e abre no navegador; padrão <mapa>.lint.html")
    p.add_argument("--no-open", action="store_true", help="com --html: só grava, não abre o navegador")
    p.add_argument("--cluster-radius", type=float, default=256.0, help="com --html: distância máxima (u) pra juntar ocorrências na aba 'Por região'")
    p.add_argument("--ignore", help="regiões a ignorar (padrão <mapa>.lintignore.json): {\"regions\": [{\"box\": [[x,y,z],[x,y,z]], \"checks\": [\"nodraw\"], \"motivo\": \"...\"}]}")
    p.add_argument("--compiled", help="BSP compilado deste VMF, pra checagem de faces fantasma (padrão: <mapa>.bsp se for mais novo que o VMF)")
    p.add_argument("--tjfix", help="registro da compilação (padrão <mapa>.tjfix.json, gravado pelo ht-vbsp): marca as t-junctions resolvidas")
    p.add_argument("--area-size", type=float, default=1024.0, help="com --html: tamanho (u) do bloco de área do filtro/agrupamento por área")
    p.set_defaults(fn=cmd_lint)
    p = sub.add_parser("content", help="monta a pasta de conteúdo do mapa (dependências que o jogo não tem) em garrysmod/addons/<mapa>_content")
    p.add_argument("vmf")
    p.add_argument("-o", "--out", help="pasta de saída (padrão: <jogo>/addons/<mapa>_content)")
    p.add_argument("--game", help="pasta com gameinfo.txt (padrão: HT_GAME ou a instalação do GMod)")
    p.add_argument("--bsp", action="append", help="BSP com conteúdo embutido (repetível)")
    p.add_argument("--extra", action="append", help="pasta com materials/ models/ sound/ (repetível)")
    p.add_argument("--gma", action="append", help="addon .gma como fonte (repetível)")
    p.add_argument("--no-auto", action="store_true", help="não usar automaticamente BSPs de mapa com nome parecido dentro dos addons")
    p.add_argument("--all-map-paks", action="store_true", help="usar o conteúdo embutido de TODOS os mapas dos addons")
    p.add_argument("--clean", action="store_true", help="apaga a pasta de saída antes de gravar")
    p.add_argument("--dry-run", action="store_true", help="só lista, não grava")
    p.add_argument("--base-only", action="store_true",
                   help="só o GMod base (VPKs de garrysmod/ e sourceengine/) conta como instalado: copia também o que vem de addons, workshop e jogos montáveis como o CS:S (conteúdo do jogador)")
    p.add_argument("--max", type=int, default=30)
    p.set_defaults(fn=cmd_content)
    p = sub.add_parser("rename", help="renomeia entidades por regex e atualiza outputs e keyvalues que apontam pra elas")
    p.add_argument("vmf"); p.add_argument("pattern", help="regex do nome inteiro, ex.: 'porta_(\\d+)'")
    p.add_argument("replacement", help="ex.: 'door_\\1'"); p.add_argument("-o", "--out"); p.add_argument("--dry-run", action="store_true")
    p.set_defaults(fn=cmd_rename)
    p = sub.add_parser("retexture", help="troca materiais por tabela (blockout -> final)")
    p.add_argument("vmf"); p.add_argument("--table", help="TOML com [materiais] \"origem\" = \"destino\" (curinga permitido)")
    p.add_argument("--set", action="append", help="origem=destino (repetível)"); p.add_argument("-o", "--out")
    p.add_argument("--rescale", action="store_true", help="ajusta a escala pra textura nova ocupar o mesmo espaço (lê o tamanho dos .vtf)")
    p.add_argument("--game"); p.add_argument("--bsp"); p.add_argument("--dry-run", action="store_true")
    p.set_defaults(fn=cmd_retexture)
    p = sub.add_parser("lightmap", help="relatório e padronização da escala de lightmap por material")
    p.add_argument("vmf"); p.add_argument("--set", action="append", help="material=escala (curinga permitido), ex.: 'nature/*=32'")
    p.add_argument("--uniform", action="store_true", help="material sem regra usa a escala mais comum dele no mapa")
    p.add_argument("-o", "--out"); p.add_argument("--dry-run", action="store_true"); p.add_argument("--max", type=int, default=20)
    p.set_defaults(fn=cmd_lightmap)
    p = sub.add_parser("detail", help="mapa pronto: brushes de mundo pequenos/finos longe do vazio -> func_detail")
    p.add_argument("vmf"); p.add_argument("--game"); p.add_argument("-o", "--out"); p.add_argument("--dry-run", action="store_true")
    p.set_defaults(fn=cmd_detail)
    p = sub.add_parser("overlay", help="sobrepõe duas versões do mapa por âncoras (ids iguais), converte A para as coordenadas de B e mostra as diferenças (texto e PNG de cima)")
    p.add_argument("a")
    p.add_argument("b")
    p.add_argument("--png", help="vista de cima com as diferenças coloridas")
    p.add_argument("--box", nargs=4, type=float, metavar=("X0", "Y0", "X1", "Y1"), help="recorte (coordenadas de B)")
    p.add_argument("--em", nargs=3, type=float, metavar=("X", "Y", "RAIO"), help="recorte em volta de um ponto (coordenadas de B)")
    p.add_argument("--zmin", type=float)
    p.add_argument("--zmax", type=float)
    p.add_argument("--escala", type=float, default=0.0, help="unidades por pixel (padrão: 2400 px no lado maior)")
    p.add_argument("--tol", type=float, default=1.0, help="tolerância em unidades para 'igual'")
    p.add_argument("--top", type=int, default=20, help="regiões listadas")
    p.set_defaults(fn=cmd_overlay)
    p = sub.add_parser("diff", help="diferenças legíveis entre dois VMFs por ID (entidades, keyvalues, outputs, brushes, materiais)")
    p.add_argument("a"); p.add_argument("b")
    p.add_argument("--markdown", action="store_true", help="resumo em Markdown (resumo do job e comentário de PR no GitHub)")
    p.add_argument("--titulo", help="título do resumo em Markdown")
    p.set_defaults(fn=cmd_diff)
    p = sub.add_parser("pack", help="embute no BSP compilado o conteúdo que o mapa usa e o GMod base não tem (pakfile)")
    p.add_argument("vmf"); p.add_argument("--bsp", help="BSP compilado (padrão: <mapa>.bsp)")
    p.add_argument("-o", "--out", help="padrão: <bsp>_packed.bsp; igual ao --bsp grava no próprio arquivo")
    p.add_argument("--game"); p.add_argument("--source", action="append", help="pasta com materials/ models/ sound/ (padrão: <jogo>/addons/<mapa>_content; os modelos do auto-prop entram sempre)")
    p.add_argument("--gma", action="append", help="addon .gma como fonte")
    p.add_argument("--no-published", action="store_true", help="não usa os BSPs publicados do mapa (Workshop, garrysmod/maps) como fonte")
    p.add_argument("--no-css", action="store_true", help="embute também o que vem do CS:S (por padrão conta como montado)")
    p.add_argument("--dry-run", action="store_true"); p.add_argument("--max", type=int, default=20)
    p.set_defaults(fn=cmd_pack)
    p = sub.add_parser("fix", help="consertos automáticos seguros num VMF novo (material de modelo em brush, fade de props; --detail-small)")
    p.add_argument("vmf"); p.add_argument("-o", "--out", help="padrão: <mapa>_fix.vmf")
    p.add_argument("--game"); p.add_argument("--bsp", help="BSP com conteúdo embutido (pra achar os .vmt)")
    p.add_argument("--content", help="pasta onde gravar os .vmt novos (padrão: <jogo>/addons/<mapa>_content)")
    p.add_argument("--prefix", help="pasta dos materiais novos dentro de materials/ (padrão: <mapa>_fix)")
    p.add_argument("--no-fade", action="store_true", help="não mexe na distância de desaparecer dos prop_static")
    p.add_argument("--detail-small", action="store_true", help="converte brushes de mundo pequenos/finos longe do vazio em func_detail")
    p.add_argument("--nodraw-hidden", action="store_true", help="nodraw nas faces de detail escondidas por outros brushes (menos faces/vértices)")
    p.add_argument("--dry-run", action="store_true")
    p.set_defaults(fn=cmd_fix)
    p = sub.add_parser("prop", help="Propper: solids escolhidos viram prop_static compilado (mesmo gerador do auto-prop)")
    p.add_argument("vmf"); p.add_argument("--solids", action="append", required=True, help="ids dos solids (vírgula; repetível)")
    p.add_argument("--game", help="pasta com gameinfo.txt (padrão: HT_GAME ou a instalação do GMod)")
    p.add_argument("--map-name", help="mapa dono dos modelos (pasta models/ht_prop/<mapa>; padrão: nome do VMF)")
    p.add_argument("-o", "--out", help="padrão: <mapa>_prop.vmf")
    p.add_argument("--json", action="store_true", help="não grava VMF: imprime as entidades a criar e os solids a tirar")
    p.set_defaults(fn=cmd_prop)
    p = sub.add_parser("seal", help="fecha os vãos de leak com toolsskybox num VMF novo (o ht-vbsp faz sozinho ao vazar)")
    p.add_argument("vmf"); p.add_argument("-o", "--out"); p.add_argument("--game", help="pasta com gameinfo.txt (ou env HT_GAME)")
    p.add_argument("--voxel", type=float, help="resolução (padrão: a mesma do lint)")
    p.set_defaults(fn=cmd_seal)
    p = sub.add_parser("optimize", help="junta blocos retangulares fatiados com a mesma textura (menos t-junctions) num VMF novo")
    p.add_argument("vmf"); p.add_argument("-o", "--out", help="padrão: <mapa>_opt.vmf")
    p.add_argument("--game", help="pasta com gameinfo.txt (padrão: HT_GAME ou a instalação do GMod): diz quais materiais são translúcidos/água")
    p.add_argument("--dry-run", action="store_true", help="só mede, não grava")
    p.add_argument("--no-measure", action="store_true", help="não calcula t-junctions antes/depois (mais rápido)")
    p.set_defaults(fn=cmd_optimize)
    from hammertools import compile as _compile
    _compile.add_parser(sub)
    args = ap.parse_args(argv)
    rc = args.fn(args)
    if args.cmd not in ("update", "setup"):
        update.auto()
    return rc


if __name__ == "__main__":
    sys.exit(main())


# ---------------------------------------------------------------------------
# ht-vbsp: substituto transparente do vbsp.exe pro gameconfig do Hammer++.
# Hammer chama: <BSP> -game <gamedir> <path\file>. Aqui: ht build no fonte ->
# build\<file>.vmf, vbsp real sobre o gerado, e .bsp/.prt/.lin/.log copiados de
# volta pra <path>\<file>.* pra vvis/vrad/copy do próprio Hammer seguirem normais.
# ---------------------------------------------------------------------------
import os
import shutil
import subprocess


def _find_real_vbsp(gamedir: Path | None) -> Path | None:
    env = os.environ.get("HT_VBSP")
    if env and Path(env).exists():
        return Path(env)
    if gamedir:
        for rel in ("bin/win64/vbsp.exe", "bin/vbsp.exe", "bin/win64/vbsp", "bin/vbsp"):
            cand = gamedir.parent / rel
            if cand.exists():
                return cand
    return None


def _wine_cmd(cmd: list[str]) -> list[str]:
    """Fora do Windows, um .exe (vbsp do GMod de Windows) roda pelo Wine: caminhos absolutos viram Z:\\... (o Wine monta
    a raiz / em Z:). No Windows, ou para programa nativo, o comando fica igual."""
    if os.name == "nt" or not cmd or not cmd[0].lower().endswith(".exe"):
        return cmd
    wine = shutil.which("wine") or shutil.which("wine64")
    if wine is None:
        return cmd
    conv = lambda a: "Z:" + a.replace("/", "\\") if a.startswith("/") else a
    return [wine, cmd[0], *map(conv, cmd[1:])]


SHADER_WARNED = False


def _shader_warning(text: str) -> None:
    """vbsp sem as DLLs de shader (cópia dos compiladores incompleta, comum pelo Wine): toda face sai SURF_NOLIGHT e o
    vrad termina "ok" com o mapa sem luz."""
    global SHADER_WARNED
    if not SHADER_WARNED and "couldn't load shader dll" in text.lower():
        SHADER_WARNED = True
        print("\nht-vbsp: ATENÇÃO: o vbsp não carregou as DLLs de shader (stdshader_*.dll, game_shader_generic_garrysmod.dll "
              "ao lado do vbsp.exe): TODAS as faces vão sair sem luz (o vrad termina sem erro e o mapa fica sem lightmap). "
              "Copie essas DLLs do bin/win64 do GMod de Windows.\n", flush=True)


def _run_streaming(cmd: list[str]) -> tuple[int, str]:
    """Roda repassando a saída em tempo real (janela de compilação do Hammer) e devolve (rc, texto)."""
    cmd = _wine_cmd(cmd)
    env = dict(os.environ, WINEDEBUG=os.environ.get("WINEDEBUG", "-all"))
    p = subprocess.Popen(cmd, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors="replace", bufsize=1)
    lines = []
    for line in p.stdout:
        sys.stdout.write(line)
        sys.stdout.flush()
        lines.append(line)
    text = "".join(lines)
    _shader_warning(text)
    return p.wait(), text


_CLAMPED: dict[str, tuple[int, int]] = {}   # VMF -> (mtime, tamanho) da última conferência de limite de coordenadas


def _clamp_extents(vmf: Path) -> None:
    """O que passou do limite de coordenadas (inclusive tampas de leak criadas depois do primeiro corte) é cortado,
    senão o engine recusa o mapa ("Map coordinate extents are too large"). VMF igual ao da última conferência não é
    carregado de novo (~2 s por carga num VMF de 30 MB, e várias passadas recompilam o mesmo arquivo)."""
    if not vmf.exists():
        return
    st = vmf.stat()
    if _CLAMPED.get(str(vmf)) == (st.st_mtime_ns, st.st_size):
        return
    from hammertools import extents
    v = vmfio.load(vmf)
    if any(extents.clamp(v).values()):
        vmfio.save(v, vmf)
        st = vmf.stat()
    _CLAMPED[str(vmf)] = (st.st_mtime_ns, st.st_size)


def _run_vbsp(cmd: list[str]) -> tuple[int, str]:
    """Uma passada do vbsp no build/ (com o limite de coordenadas conferido antes)."""
    _clamp_extents(Path(cmd[-1]).with_suffix(".vmf"))
    return _run_streaming(cmd)


# --------------------------------------------------------------------------- tentativas em paralelo
# Quando o conserto de um teto tem uma alternativa conhecida para o caso de falhar (conversão de t-junction ->
# -notjunc; nodraw -> nodraw + optimize), a alternativa compila AO MESMO TEMPO numa cópia do build/
# (build/paralelo/<nome>/), em vez de esperar a primeira falhar: a escolha é a mesma da ordem em série, só sem a
# espera. A primeira tentativa mostra a saída; a reserva fica calada e é encerrada se não for usada.
# HT_PARALLEL=0 volta para uma de cada vez.
PARALLEL_EXTS = (".bsp", ".prt", ".lin", ".log")


def _parallel_enabled() -> bool:
    return os.environ.get("HT_PARALLEL") != "0"


class _Background:
    """Uma passada do vbsp numa cópia do build/, sem mostrar a saída enquanto roda."""

    def __init__(self, real: Path, opts: list[str], out: Path, name: str, vmf_src: Path):
        import threading
        self.dir = out.parent / "paralelo" / name
        shutil.rmtree(self.dir, ignore_errors=True)
        self.dir.mkdir(parents=True)
        self.out = self.dir / out.name
        shutil.copy2(vmf_src, self.out)
        _clamp_extents(self.out)
        cmd = _wine_cmd([str(real), *opts, str(self.out.with_suffix(""))])
        env = dict(os.environ, WINEDEBUG=os.environ.get("WINEDEBUG", "-all"))
        self.p = subprocess.Popen(cmd, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                                  errors="replace")
        self.lines: list[str] = []
        self.t = threading.Thread(target=lambda: self.lines.extend(self.p.stdout), daemon=True)
        self.t.start()

    def wait(self) -> tuple[int, str]:
        rc = self.p.wait()
        self.t.join()
        text = "".join(self.lines)
        _shader_warning(text)
        return rc, text

    def adopt(self, out: Path) -> None:
        """Os arquivos desta tentativa passam a ser os do build/ (VMF incluído: o resto da compilação lê o par certo)."""
        for ext in (".vmf", *PARALLEL_EXTS):
            f, dest = self.out.with_suffix(ext), out.with_suffix(ext)
            if ext == ".log" and f.exists() and dest.exists():
                with open(dest, "a", encoding="utf-8", errors="replace") as fo:   # o vbsp acumula o log por mapa
                    fo.write(f.read_text(encoding="utf-8", errors="replace"))
            elif f.exists():
                shutil.move(f, dest)
            elif ext == ".lin":
                dest.unlink(missing_ok=True)    # o vbsp apaga o pointfile velho ao começar
        self.discard()

    def discard(self) -> None:
        if self.p.poll() is None:
            self.p.kill()
            self.p.wait()
        self.t.join(timeout=5)
        shutil.rmtree(self.dir, ignore_errors=True)
        try:
            self.dir.parent.rmdir()     # build/paralelo some quando não sobra tentativa
        except OSError:
            pass


LEAK_REFINE = 30    # recompilações guiadas pelo pointfile depois do selo grosso (cada uma acha uma fresta; o cache evita refazer)


def _leaktest(cmd: list[str]) -> list[str]:
    """Mesma passada com -leaktest: vazando, o vbsp para logo depois de gravar o pointfile (rp_surdonoso: 23 s em vez
    de ~70 s da passada inteira, que montava um BSP vazado que ninguém usa); selado, compila igual."""
    if any(a.lower() == "-leaktest" for a in cmd):
        return cmd
    return [*cmd[:-1], "-leaktest", cmd[-1]]


import re as _re
from srctools import Vec
from hammertools import diffvmf

_LEAKED = _re.compile(r"Entity (\S+) \(\s*([-\d.]+) ([-\d.]+) ([-\d.]+)\s*\) leaked!")


def _drop_void_lighting(v, text: str, out: Path) -> list:
    """info_lighting do auto-prop que o vbsp acusou como leak (na saída desta passada; sem ela, a última linha do
    .log): tira a entidade e o lightingorigin dos props que apontavam para ela. [(classe, origem)]."""
    hits = _LEAKED.findall(text)
    if not hits:
        log = out.with_suffix(".log")
        try:
            hits = _LEAKED.findall(log.read_text(errors="replace"))[-1:]
        except OSError:
            hits = []
    removed = []
    for cls, x, y, z in hits:
        p = Vec(float(x), float(y), float(z))
        if cls == "prop_static":
            # prop do auto-prop no vazio (grupo de brushes fora do mapa, ex.: oculto pelo autor e mostrado depois): o
            # visível, os de colisão na mesma origem e o ponto de luz dele saem; ninguém vê geometria no vazio
            group = [e for e in v.by_class["prop_static"] if ((diffvmf._vec(e.get("origin")) or Vec(1e9, 0, 0)) - p).mag() <= 1
                     and e.get("model", "").lower().startswith("models/ht_prop/")]
            for e in group:
                name = e.get("lightingorigin")
                if name:
                    for luz in list(v.by_class["info_lighting"]):
                        if luz.get("targetname") == name:
                            v.remove_ent(luz)
                v.remove_ent(e)
                removed.append(("prop_static", p))
            continue
        if cls != "info_lighting":
            continue
        for e in list(v.by_class["info_lighting"]):
            o = diffvmf._vec(e.get("origin"))
            name = e.get("targetname", "")
            if o is None or (o - p).mag() > 1 or not name.startswith("ht_luz_"):
                continue
            for prop in v.by_class["prop_static"]:
                if prop.get("lightingorigin") == name:
                    del prop["lightingorigin"]
            v.remove_ent(e)
            removed.append(("info_lighting", p))
    return removed


def _fix_leak(real: Path, cmd: list[str], out: Path, gamedir) -> tuple[int, str, dict]:
    """vbsp vazou: fecha no build/ só o que é fresta (lasca fora do grid, rachadura até seal.CRACK_MAX) e tira enfeite
    solto no vazio; vão de verdade vira aviso com setpos (tampa automática ali ocupa espaço do mapa). O selo grosso
    (toolsskybox no corte mínimo do voxel) só com --ht-seal-grosso."""
    from hammertools import lint, seal
    lt = _leaktest(cmd)     # rodadas de caça ao leak param no leak; a que selar já sai completa
    print("\nht-vbsp: LEAK: fechando os vãos automaticamente (só no build/; o fonte não muda) ...", flush=True)
    v = vmfio.load(out)
    try:
        res = lint.Resources.from_game(str(gamedir) if gamedir else None, None, ())
    except Exception as e:  # selo automático nunca derruba o compile
        print(f"ht-vbsp: selo automático falhou ({e}); siga o pointfile (Map > Load Pointfile)", flush=True)
        return 0, "leaked", {"erro": str(e)}
    # 1º lascas de vértice fora do grid, todas de uma vez (o vbsp só mostra uma por compile): nodraw no vão, sem
    # efeito visual. Mapa cujo leak é só isso nem chega no selo grosso
    boxes = seal.close_slivers(v, res)
    rc, text = 0, "leaked"
    if boxes:
        print(f"ht-vbsp: {len(boxes)} lasca(s) de até {seal.SLIVER_GAP:g}u entre brushes fechadas com nodraw\n", flush=True)
        vmfio.save(v, out)
        rc, text = _run_vbsp(lt)
    # 2º selo grosso, só com --ht-seal-grosso (corte mínimo entre as entidades e o vazio, toolsskybox em voxel de até
    # 88u): a tampa fica onde o corte é menor, que pode ser dentro de cômodo ou no meio de passagem; é remendo
    seal.WIDE.clear()
    if "leaked" in text.lower() and os.environ.get("HT_SEAL_GROSSO") == "1":
        try:
            r = seal.seal(v, res)
        except Exception as e:
            print(f"ht-vbsp: selo automático falhou ({e}); siga o pointfile (Map > Load Pointfile)", flush=True)
            return rc, text, {"erro": str(e)}
        if r.boxes:
            boxes += r.boxes
            print(f"ht-vbsp: AVISO: o mapa tem vão de verdade; {len(r.boxes)} tampa(s) de toolsskybox "
                  f"({r.leaked_before} entidade(s) alcançavam o vazio). Tampa no meio de cômodo aparece como céu: "
                  "feche o vão no Hammer (Map > Load Pointfile)", flush=True)
            print("\n".join(_seal_report(r)) + "\n", flush=True)
            vmfio.save(v, out)
            rc, text = _run_vbsp(lt)
        # a grade grossa não vê a fresta: segue pro refino pelo pointfile
    # fresta menor que o voxel: o caminho que o vbsp gravou (.lin) diz onde; tampa com grade fina e recompila
    removed_ents = []
    caminhos = set()
    for _ in range(LEAK_REFINE):
        lin = out.with_suffix(".lin")
        if "leaked" not in text.lower() or not lin.exists():
            break
        # ponto de luz do auto-prop (info_lighting ht_luz_*) que o vbsp acusou no vazio: sai do build/ e o prop volta
        # a usar a própria origem. Não é enfeite pela regra do selo (pode haver parede a menos de 256u) e nenhuma
        # tampa resolve: o ponto está fora do mapa (forro mostrado pela otimização do rp_surdonoso)
        luz = _drop_void_lighting(v, text, out)
        if luz:
            removed_ents += luz
            print(f"ht-vbsp: {len(luz)} entidade(s) do auto-prop no vazio tirada(s) do build/ (ponto de luz: o prop usa "
                  "a própria origem; prop gerado: geometria fora do mapa): "
                  + ", ".join(f"{c} {o.x:.0f} {o.y:.0f} {o.z:.0f}" for c, o in luz), flush=True)
            vmfio.save(v, out)
            rc, text = _run_vbsp(lt)
            continue
        # v é o que está em out: cada rodada grava antes de recompilar (sem recarregar o VMF de 30 MB a cada uma)
        pts = seal.read_pointfile(lin)
        # o mesmo caminho do pointfile depois de uma rodada de tampas = a tampa não o fechou: refazer as mesmas
        # tampas não tem progresso e CADA rodada é uma compilação inteira. O cache guardava o resultado, não a
        # tentativa inútil, então a compilação seguinte refazia o ciclo inteiro até LEAK_REFINE
        caminho = tuple((round(p.x), round(p.y), round(p.z)) for p in pts)
        if caminho in caminhos:
            print("ht-vbsp: o vbsp segue pelo MESMO caminho do pointfile depois das tampas: sem progresso, paro as "
                  "rodadas (as tampas continuam no cache). Feche o vão no Hammer (Map > Load Pointfile) ou recompile "
                  "com --ht-seal-grosso.", flush=True)
            break
        caminhos.add(caminho)
        made = seal.seal_at_pointfile(v, res, pts)
        # outros bolsões perto do mesmo caminho, sem esperar o vbsp mostrar um por compilação
        coarse = seal.coarse_classifier(v, res)
        region = seal.path_region(pts, coarse) if coarse else None
        dropped = []
        if region is not None:
            pockets = seal.seal_pockets(v, res, region, coarse=coarse)
            if pockets:
                print(f"ht-vbsp: {len(pockets)} tampa(s) em bolsões com fresta perto do caminho do leak", flush=True)
            made += pockets
            dropped, other = seal.drop_outside_visuals(v, res, coarse, region)
            if dropped:
                removed_ents += dropped
                print(f"ht-vbsp: {len(dropped)} entidade(s) de enfeite no vazio tirada(s) do build/ (no vazio não "
                      "iluminam nem aparecem):", flush=True)
                print("\n".join(f"  {c}  setpos {o.x:.0f} {o.y:.0f} {o.z:.0f}" for c, o in dropped), flush=True)
            for c, o in other:
                print(f"ht-vbsp: AVISO: {c} no vazio (não é enfeite, fica): setpos {o.x:.0f} {o.y:.0f} {o.z:.0f}", flush=True)
        if not made and not dropped:
            break
        vmfio.save(v, out)
        boxes += made
        print(f"ht-vbsp: fresta no caminho do leak: {len(made)} tampa(s) finas de nodraw:", flush=True)
        print("\n".join(_seal_report(seal.SealResult(boxes=made))) + "\n", flush=True)
        rc, text = _run_vbsp(lt)
    r = seal.SealResult(boxes=boxes)
    still = "leaked" in text.lower()
    if still and lt is not cmd:
        # sem selar: a passada inteira, para sair o BSP vazado como antes (o -leaktest para sem gravar o BSP)
        rc, text = _run_vbsp(cmd)
    if still and seal.WIDE:
        print("ht-vbsp: vão(s) de verdade no caminho do leak (mais largo que "
              f"{seal.CRACK_MAX:g}u: não tampo sozinho, a tampa ocuparia espaço do mapa). Feche no Hammer:", flush=True)
        seen = set()
        for lo, hi in seal.WIDE:
            c = (lo + hi) / 2
            key = tuple(round(x / 64) for x in c)
            if key in seen:
                continue
            seen.add(key)
            d = hi - lo
            print(f"  {d.x:.0f}x{d.y:.0f}x{d.z:.0f}u  setpos {c.x:.0f} {c.y:.0f} {c.z:.0f}", flush=True)
        if os.environ.get("HT_SEAL_GROSSO") != "1":
            print("ht-vbsp: (--ht-seal-grosso tampa com toolsskybox mesmo assim, como remendo)", flush=True)
    print("ht-vbsp: " + ("AINDA VAZA depois das tampas; siga o pointfile" if still else
                         "selado. Feche esses vãos no Hammer quando puder (as tampas só existem no build/)") + "\n", flush=True)
    return rc, text, {"selado": not still, "tampas": [[list(map(round, lo)), list(map(round, hi))] for lo, hi in r.boxes],
                      "removidas": [[c, [round(o.x), round(o.y), round(o.z)]] for c, o in removed_ents]}


def _fix_verts(real: Path, args: list[str], out: Path) -> tuple[int, str, dict]:
    """Estourou o teto de vértices únicos (65536, formato do BSP). Em ordem, recompilando depois de cada passo, só no
    build/: (1) nodraw nas faces de detail escondidas por outros brushes (o vbsp não descarta essas); (2) junta blocos
    fatiados de mesma textura (ht optimize). O passo 2 (sobre o 1) compila junto com o 1 numa cópia do build/: a
    escolha é a da ordem em série, sem esperar o 1 falhar. Devolve (rc, saída do vbsp, registro)."""
    from hammertools import fix, optimize
    rep = {"nodraw": 0, "merged": 0, "ok": False}
    print("\nht-vbsp: estourou o teto de vértices do vbsp (65536). Reduzindo só no build/:", flush=True)
    rc, text = 1, "too many unique verts"
    opts = list(args[:-1])
    v = vmfio.load(out)
    rep["nodraw"] = n1 = fix.nodraw_hidden_detail(v)
    print(f"ht-vbsp: {n1} face(s) de detail escondidas -> nodraw" + ("; recompilando." if n1 else "."), flush=True)
    step1 = out.with_name(out.stem + "_preverts.vmf")      # build antes de qualquer passo
    shutil.copy2(out, step1)
    nodraw_vmf = out.with_name(out.stem + "_nodraw.vmf")   # build com o passo 1 (base do passo 2)
    vmfio.save(v, nodraw_vmf)
    from hammertools import extents
    extents.clamp(v)        # em série o passo 2 lia o build já conferido pela passada do 1
    rep["merged"] = n2 = sum(optimize.optimize(v).merged.values())
    print(f"ht-vbsp: {n2} bloco(s) fatiados juntados" + ("; recompilando." if n2 else "."), flush=True)
    opt_vmf = out.with_name(out.stem + "_optimize.vmf")
    if n2:
        vmfio.save(v, opt_vmf)
    del v
    spare = None
    try:
        if n1:
            if n2 and _parallel_enabled():
                spare = _Background(real, opts, out, "optimize", opt_vmf)
                print("ht-vbsp: (o passo optimize compila em paralelo, para o caso do nodraw não bastar)", flush=True)
            shutil.copy2(nodraw_vmf, out)
            rc, text = _run_vbsp([str(real), *opts, str(out.with_suffix(""))])
            if "leaked" in text.lower():        # o passo reabriu um leak (selo automático): volta e para
                shutil.copy2(step1, out)
                print("ht-vbsp: nodraw reabriu um leak; desfeito.", flush=True)
                n2 = 0
            elif "too many unique verts" not in text.lower():
                rep["ok"] = True
                print("ht-vbsp: coube nos vértices depois de: nodraw.", flush=True)
                n2 = 0
        if n2:
            if spare:
                rc, text = spare.wait()
                sys.stdout.write(text)
                sys.stdout.flush()
                spare.adopt(out)
                spare = None
            else:
                shutil.copy2(opt_vmf, out)
                rc, text = _run_vbsp([str(real), *opts, str(out.with_suffix(""))])
            if "leaked" in text.lower():
                shutil.copy2(nodraw_vmf if n1 else step1, out)
                print("ht-vbsp: optimize reabriu um leak; desfeito.", flush=True)
            elif "too many unique verts" not in text.lower():
                rep["ok"] = True
                print("ht-vbsp: coube nos vértices depois de: optimize.", flush=True)
    finally:
        if spare:
            spare.discard()
        for f in (nodraw_vmf, opt_vmf):
            f.unlink(missing_ok=True)
    if not rep["ok"]:
        print("ht-vbsp: ainda passa do teto de vértices; o próximo passo é tirar geometria do BSP (ht prop) ou simplificar o mapa.", flush=True)
    return rc, text, rep


PHANTOM_MIN_AREA = 16.0     # o laço confere e desfaz se vazar; lasca sem brush de outra textura no plano fica pro lint
PHANTOM_ROUNDS = 2
PHANTOM_CACHE_KEEP = 4


def _phantom_key(out: Path) -> str | None:
    """Chave da checagem de faces fantasma: geometria do BSP (bspcache, sem entidades), planos e materiais de todos os
    brushes do VMF do build/ e o código da checagem. None = sem cache (HT_NO_CACHE=1 ou erro)."""
    import hashlib
    import re
    from hammertools import bspcache, bspcheck
    if not bspcache.enabled():
        return None
    try:
        from srctools.bsp import BSP
        h = hashlib.blake2b(digest_size=20)
        for m in re.finditer(rb'"(?:plane|material)" "([^"]*)"', out.read_bytes()):
            h.update(m.group(1))
            h.update(b"|")
        return bspcache._h("phantom", bspcache.geometry_digest(BSP(str(out.with_suffix(".bsp")))), h.hexdigest(),
                           Path(bspcheck.__file__).read_bytes(), PHANTOM_MIN_AREA)
    except Exception:  # noqa: BLE001  sem cache, checa de novo
        return None


def _phantom_cache(out: Path, key: str | None, found: list | None = None) -> list | None:
    """Lê (found=None) ou grava o resultado da checagem de faces fantasma no cache do build/."""
    import json
    from srctools import Vec
    if key is None:
        return None
    f = out.parent / "cache" / "phantom.json"
    try:
        data = json.loads(f.read_text()) if f.exists() else {}
    except (OSError, ValueError):
        data = {}
    vec = lambda p: [p.x, p.y, p.z]
    if found is None:
        hit = data.get(key)
        if hit is None:
            return None
        return [{**p, "center": Vec(*p["center"]), "normal": Vec(*p["normal"]), "points": [Vec(*q) for q in p["points"]]}
                for p in hit["found"]]
    data.pop(key, None)
    data[key] = {"found": [{**p, "center": vec(p["center"]), "normal": vec(p["normal"]),
                            "points": [vec(q) for q in p["points"]]} for p in found]}
    for k in list(data)[:-PHANTOM_CACHE_KEEP]:
        del data[k]
    try:
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(json.dumps(data))
    except OSError:
        pass
    return None


def _fix_phantoms(real: Path, opts: list[str], out: Path) -> tuple[int, dict]:
    """Faces do mundo desenhadas errado (fantasma: superfície que não existe no VMF; vazada: textura de outro brush
    coplanar). Causa no vbsp: FindPortalSide usa a textura da primeira face coplanar da folha. Conserto: no plano
    do problema, os brushes de mundo de textura minoritária viram func_detail (faces próprias, sem esse caminho),
    só no build/, e recompila com as mesmas opções; até 2 rodadas, volta pro anterior se falhar ou vazar."""
    from hammertools import bspcheck
    saved = [".bsp", ".prt", ".lin", ".log", ".vmf"]
    rep = {"found": 0, "detail": [], "left": 0}

    def problems():
        # a checagem leva ~20 s no rp_surdonoso e é função só do BSP e dos brushes do build/: mesmo conteúdo = mesma
        # resposta (cache em build/cache/phantom.json, chave = geometria do BSP + planos/materiais do VMF)
        key = _phantom_key(out)
        hit = _phantom_cache(out, key)
        if hit is not None:
            print(f"ht-vbsp: faces fantasma: mesma geometria de uma compilação anterior, resultado do cache ({len(hit)}).", flush=True)
            return hit
        found = [f for f in bspcheck.world_face_problems(vmfio.load(out), out.with_suffix(".bsp")) if f["area"] >= PHANTOM_MIN_AREA]
        _phantom_cache(out, key, found)
        return found
    try:
        found = problems()
    except Exception as e:  # BSP ilegível: não arrisca
        return 0, {"erro": str(e)}
    rep["found"] = rep["left"] = len(found)
    for _ in range(PHANTOM_ROUNDS):
        if not found:
            break
        for f in found:
            c = f["center"]
            what = "fantasma" if f["kind"] == "fantasma" else f"vazada (devia ser {f['expected']})"
            print(f"ht-vbsp: face {what} {f['material']} (~{f['area']:.0f}u²) em setpos {c.x:.0f} {c.y:.0f} {c.z + 64:.0f}", flush=True)
        v = vmfio.load(out)
        ids = bspcheck.detail_candidates(v, found)
        if not ids:
            print("ht-vbsp: nenhum brush de mundo pra separar ali; fica pro lint.", flush=True)
            break
        for ext in saved:  # guarda o resultado bom atual
            if out.with_suffix(ext).exists():
                shutil.copy2(out.with_suffix(ext), out.with_name(out.stem + "_ok" + ext))
        bspcheck.to_detail(v, ids)
        vmfio.save(v, out)
        print(f"ht-vbsp: {len(ids)} acabamento(s) de mundo -> func_detail ({', '.join(map(str, ids))}); recompilando.", flush=True)
        rc, text = _run_vbsp([str(real), *opts, str(out.with_suffix(""))])
        low = text.lower()
        if rc != 0 or not out.with_suffix(".bsp").exists() or "too many" in low or "leaked" in low:
            print("ht-vbsp: a recompilação falhou ou vazou; fico com a compilação anterior.", flush=True)
            for ext in saved:
                f = out.with_name(out.stem + "_ok" + ext)
                if f.exists():
                    shutil.move(f, out.with_suffix(ext))
            return 0, rep
        rep["detail"] += ids
        found = problems()
        rep["left"] = len(found)
    for ext in saved:
        f = out.with_name(out.stem + "_ok" + ext)
        if f.exists():
            f.unlink()
    if rep["found"]:
        print(f"ht-vbsp: faces do mundo com problema: {rep['found']} achada(s), {rep['left']} restante(s) (detail só no build/).", flush=True)
    return 0, rep


TJ_STEPS = (100, 200, 400, 800, 1600, 3200)
LIMIT = 65536            # índices de t-junction e vértices únicos (vbsp)
MAX_MODELS = 1024        # MAX_MAP_MODELS
TJ_INDEX_GOAL = 0.90     # meta: sobrar 10% de índices pra editar o mapa sem estourar de novo
TJ_VERT_CAP = 0.97       # trava: não passar de 97% dos vértices
TJ_MODEL_CAP = 0.90      # trava: não passar de 90% dos modelos


def _brush_models(v) -> int:
    """Modelos que o BSP vai ter: o mundo + cada entidade de brush (func_detail vira mundo, não conta)."""
    return 1 + sum(1 for e in v.entities if e.solids and e["classname"] != "func_detail")


TJ_MEMORY_DROP = 0.95    # a estimativa precisa cair 5% pra valer recalcular em vez de repetir o que deu certo


TJ_CALIB_DEFAULT = 0.5   # índices reais / estimativa do lint (a estimativa passa do real ~2x); aprendida por mapa
TJ_VERT_HEADROOM = 0.95  # com vértices acima disso, converter detail em func_brush (que gasta vértice) não cabe


def _tj_record(out: Path) -> dict:
    """Registro da última compilação deste mapa (<mapa>.tjfix.json, ao lado do fonte = pai do build/)."""
    import json
    rec = out.parent.parent / (out.stem + ".tjfix.json")
    try:
        return json.loads(rec.read_text()) if rec.exists() else {}
    except (OSError, ValueError):
        return {}


def _fix_tjunctions(real: Path, args: list[str], out: Path, text: str = "") -> tuple[int, dict]:
    """Estourou o teto de t-junctions: CALCULA quantos func_detail converter em func_brush (a BSP do modelo corta as
    faces e a t-junction some) e compila UMA vez. O estouro real vem da mensagem do vbsp; o custo de cada func_detail,
    da estimativa do lint, reescalada pelo real. k = menor prefixo (dos mais caros) que tira o bastante pra ficar na
    meta de 90%, limitado antes de compilar pela trava de modelos. Não coube = -notjunc. Mexe só no build/."""
    from hammertools import optimize
    from hammertools.lint import bsp_counts
    base = out.with_name(out.stem + "_base.vmf")
    shutil.copy2(out, base)
    v0 = vmfio.load(base)
    cost, est_total = optimize.detail_tjunction_costs(v0)
    ranked = sorted(cost, key=lambda k: -cost[k])
    models0 = _brush_models(v0)
    # o número da mensagem do vbsp ("65553 indices") é só onde ele parou ao bater no teto, não o total: o total vem
    # da estimativa do lint vezes a calibração aprendida nas compilações que fecharam (índices reais / estimativa)
    rec = _tj_record(out)
    calib = float(rec.get("calib", TJ_CALIB_DEFAULT))
    real_idx = est_total * calib
    print(f"\nht-vbsp: estourou o teto de t-junctions do vbsp ({LIMIT} índices); total estimado ~{real_idx:.0f} "
          f"(estimativa {est_total:.0f} x calibração {calib:.2f}). {len(ranked)} func_detail causam t-junctions.", flush=True)
    k = 0
    spare = None
    verts = rec.get("vertices")
    falhou = rec.get("conv_falhou")
    if verts and verts > TJ_VERT_HEADROOM * LIMIT:
        print(f"ht-vbsp: sem folga de vértices ({verts}/{LIMIT} = {verts / LIMIT:.0%}): converter detail em func_brush gasta "
              "vértice e não cabe. O caminho para caber nos dois tetos é tirar geometria do BSP (detail -> prop_static).", flush=True)
    elif falhou and os.environ.get("HT_TJ_RETRY") != "1" and est_total >= 0.85 * float(falhou.get("est", est_total)):
        # a mesma tentativa já falhou com esta estimativa: refazer é mais uma compilação pra chegar no mesmo
        # -notjunc. Só tenta de novo se a estimativa caiu 15%+ (o mapa mudou de verdade) ou com HT_TJ_RETRY=1
        print(f"ht-vbsp: a conversão já foi tentada com ~{float(falhou['est']):.0f} de estimativa e não coube; "
              f"{est_total:.0f} não muda o suficiente, não refaço. Indo direto pro -notjunc (HT_TJ_RETRY=1 "
              "recalcula).", flush=True)
    elif ranked:
        need = real_idx - TJ_INDEX_GOAL * LIMIT
        acc = 0.0
        for k, eid in enumerate(ranked, 1):
            acc += cost[eid] * calib
            if acc >= need:
                break
        if acc < need:
            print(f"ht-vbsp: nem convertendo todos os {len(ranked)} func_detail cabe (tira ~{acc:.0f} de ~{need:.0f}).", flush=True)
            k = 0
        else:
            # trava de modelos, prevista sem compilar (busca binária no k)
            lo, hi = 0, k
            while lo < hi:
                mid = (lo + hi + 1) // 2
                n_mid = optimize.detail_to_brush(vmfio.load(base), ranked[:mid])
                if models0 + n_mid <= TJ_MODEL_CAP * MAX_MODELS:
                    lo = mid
                else:
                    hi = mid - 1
            if lo < k:
                print(f"ht-vbsp: o cálculo pede {k} func_detail, mas a trava de modelos deixa {lo}; não cabe.", flush=True)
                lo = 0
            k = lo
            if k:
                print(f"ht-vbsp: cálculo: tirar ~{need:.0f} índices (meta {TJ_INDEX_GOAL:.0%}) -> converter {k} func_detail.", flush=True)
    if k > 0:
        v = vmfio.load(base)
        n = optimize.detail_to_brush(v, ranked[:k])
        vmfio.save(v, out)
        if _parallel_enabled():
            # o -notjunc (o que vem se a conversão não couber) já compila ao lado, numa cópia do build original
            spare = _Background(real, [*args[:-1], "-notjunc"], out, "notjunc", base)
        print(f"ht-vbsp: uma compilação: {k} func_detail -> {n} func_brush (~{models0 + n} modelos)"
              + (" (o -notjunc de reserva compila em paralelo)" if spare else ""), flush=True)
        rc, text2 = _run_vbsp([str(real), *args[:-1], str(out.with_suffix(""))])
        low = text2.lower()
        ok = rc == 0 and out.with_suffix(".bsp").exists() and "too many" not in low and "max_map" not in low
        c = {}
        if ok:
            try:
                c = bsp_counts(out.with_suffix(".bsp"))
            except Exception:
                c = {}
            if c and (c["vertices"] > TJ_VERT_CAP * LIMIT or c["models"] > TJ_MODEL_CAP * MAX_MODELS):
                print(f"ht-vbsp: compilou mas passou das travas (vértices {c['vertices']}, modelos {c['models']}).", flush=True)
                ok = False
        if ok:
            folga = (f": índices {c['indices']}/{LIMIT}, vértices {c['vertices']}/{LIMIT}, modelos {c['models']}/{MAX_MODELS}" if c else "")
            print(f"\nht-vbsp: t-junctions consertadas com {k} func_detail -> {n} func_brush{folga} "
                  "(só no build/, o fonte continua com func_detail).\n", flush=True)
            chosen = set(ranked[:k])
            solids = [s.id for e in v0.by_class["func_detail"] if e.id in chosen for s in e.solids]
            res = {"result": "convertido", "func_detail": k, "func_brush": n, "solids": solids,
                   "detail_ids": ranked[:k], "est_idx": est_total}
            if c and c.get("indices"):
                res["calib"] = round(c["indices"] / max(1.0, est_total - sum(cost[e] for e in ranked[:k])), 4)
            if spare:
                spare.discard()
            return 0, res
        print("ht-vbsp: a conversão calculada não coube; sem mais tentativas.", flush=True)
    shutil.copy2(base, out)
    print("\nht-vbsp: recompilando com -notjunc (as t-junctions deste mapa não cabem no teto do vbsp).\n"
          "ht-vbsp: efeito colateral possível: brilhos finos nas emendas (veja a aba T-junctions do `ht lint --html`).\n", flush=True)
    if spare:
        print("ht-vbsp: usando o -notjunc que já compilava em paralelo.\n", flush=True)
        rc, text_nj = spare.wait()
        sys.stdout.write(text_nj)
        sys.stdout.flush()
        spare.adopt(out)
    else:
        rc, text_nj = _run_vbsp([str(real), *args[:-1], "-notjunc", str(out.with_suffix(""))])
    # conv_falhou: a tentativa que não coube, com a estimativa em que falhou — a próxima compilação não refaz
    # a mesma conversão (k=0: nenhuma tentativa aconteceu, então não há o que lembrar)
    return rc, {"result": "notjunc", "_text": text_nj, "est_idx": est_total,
                **({"conv_falhou": {"est": est_total, "k": k}} if k else {})}


def _autoprop(out: Path, gamedir, real: Path, rec: dict, v=None) -> dict:
    """Roda o auto-prop no build/ com a calibração do registro; nunca derruba a compilação."""
    from hammertools import autoprop
    if gamedir is None:
        return {"models": 0, "erro": "sem -game"}
    # a calibração da escolha que deu certo é reusada (a escolha é determinística: mesmo mapa = mesmos props, modelos
    # e tampas de leak do cache); a "aprendida" no mapa já com props não vale para o mapa inteiro, então só serve de
    # piso e nunca fica abaixo do padrão conservador
    ap = rec.get("autoprop") or {}
    calib = float(rec.get("ap_calib") or max(float(rec.get("calib") or 0), autoprop.CALIB_IDX))
    vcalib = float(rec.get("ap_vcalib") or 0)
    if not vcalib and ap.get("vcalib_used"):
        vcalib = float(ap["vcalib_used"])
    if not vcalib and rec.get("vertices") and rec.get("result") == "notjunc" and not ap:
        # primeira vez: o mapa compilado da última vez é quase o mesmo -> real / estimativa de agora
        est = autoprop.estimate(v if v is not None else vmfio.load(out))
        vcalib = rec["vertices"] / max(1, est.verts_total)
    try:
        vcalib = vcalib or autoprop.CALIB_VERTS
        r = autoprop.apply(out, Path(gamedir), Path(real), calib, vcalib, log=lambda m: print(m, flush=True), v=v)
        r["calib_used"], r["vcalib_used"] = round(calib, 4), round(vcalib, 4)
        return r
    except Exception as e:  # noqa: BLE001
        print(f"ht-vbsp: auto-prop falhou ({e}); compilando sem.", flush=True)
        return {"models": 0, "erro": str(e)}


def _tj_plan(src: Path, out: Path, v=None) -> tuple[str, list[int], float] | None:
    """O que deu certo na última compilação deste mapa (<mapa>.tjfix.json), se o mapa não mudou o bastante pra
    valer recalcular (a estimativa de índices não caiu {TJ_MEMORY_DROP}). ("notjunc"|"convertido", ids, estimativa)."""
    import json
    rec = src.with_suffix(".tjfix.json")
    if os.environ.get("HT_TJ_RETRY") == "1" or not rec.exists():
        return None
    try:
        info = json.loads(rec.read_text())
    except (OSError, ValueError):
        return None
    if info.get("result") not in ("notjunc", "convertido") or "est_idx" not in info:
        return None
    from hammertools import optimize
    _, est = optimize.detail_tjunction_costs(v if v is not None else vmfio.load(out))
    if est < TJ_MEMORY_DROP * float(info["est_idx"]):
        print(f"ht-vbsp: t-junctions estimadas caíram ({info['est_idx']:.0f} -> {est:.0f}); recalculando.", flush=True)
        return None
    return info["result"], list(info.get("detail_ids", [])), est


SPAWN_CLASSES = {"info_player_start", "info_player_deathmatch", "info_player_teamspawn", "info_player_combine",
                 "info_player_rebel", "info_player_terrorist", "info_player_counterterrorist"}


# opções do ht-vbsp na linha de comando (o vbsp real não as vê): o mesmo que as variáveis de ambiente HT_*
VBSP_FLAGS = {
    "--ht-no-autoprop": ("HT_AUTOPROP", "0", "não converte detail em prop_static para caber nos tetos"),
    "--ht-no-pack-props": ("HT_PACK_PROPS", "0", "não embute no BSP os modelos gerados pelo auto-prop"),
    "--ht-no-seal": ("HT_NO_SEAL", "1", "não fecha leaks sozinho"),
    "--ht-seal-grosso": ("HT_SEAL_GROSSO", "1", "vão de verdade também é tampado (toolsskybox no corte mínimo; remendo)"),
    "--ht-no-phantom": ("HT_NO_PHANTOM", "1", "não conserta faces fantasma / textura vazada"),
    "--ht-no-align": ("HT_NO_ALIGN", "1", "não alinha a textura de faces vizinhas no mesmo plano e material"),
    "--ht-tj-retry": ("HT_TJ_RETRY", "1", "recalcula as t-junctions em vez de repetir o que deu certo"),
    "--ht-serial": ("HT_PARALLEL", "0", "tentativas de conserto (-notjunc, optimize) uma de cada vez, sem cópia paralela"),
    "--ht-keep-preview": ("HT_KEEP_PREVIEW", "1", "mantém o preview dos geradores no fonte"),
    "--ht-no-update": ("HT_NO_UPDATE", "1", "não procura versão nova do hammertools antes de compilar"),
}


def vbsp_main(argv=None) -> int:
    """Uma compilação por mapa de cada vez: duas no mesmo build/ se atrapalham (uma apaga o cache da outra)."""
    args = list(sys.argv[1:] if argv is None else argv)
    if "--ht-help" in args:
        print("opções do ht-vbsp (antes do caminho do mapa; o resto vai para o vbsp):")
        for f, (env, _, desc) in VBSP_FLAGS.items():
            print(f"  {f:22} {desc} (= {env})")
        return 0
    for f, (env, val, _) in VBSP_FLAGS.items():
        if f in args:
            args.remove(f)
            os.environ[env] = val
    if not args:
        return _vbsp_main(args)
    m = Path(args[-1])
    lock = (m if m.suffix.lower() == ".vmf" else m.with_suffix(".vmf")).with_suffix(".ht-vbsp.lock")
    # filho do auto-update: a trava é do processo pai (aviso explícito, ou o pai é quem a segura: o auto-update de
    # versões antigas não avisa)
    held = os.environ.get("HT_VBSP_LOCK_HELD") or str(os.getppid())
    if lock.exists() and lock.read_text().strip() == held:
        return _vbsp_main_retry(args, m)
    if lock.exists():
        try:
            pid = int(lock.read_text().strip() or "0")
            os.kill(pid, 0)
            print(f"ht-vbsp: já há uma compilação deste mapa rodando (pid {pid}); espere ela terminar "
                  f"(ou apague {lock.name} se ela travou).", file=sys.stderr)
            return 3
        except (ValueError, ProcessLookupError, PermissionError, OSError):
            pass   # trava velha de um processo que já morreu
    try:
        lock.write_text(str(os.getpid()))
    except OSError:
        lock = None
    try:
        return _vbsp_main_retry(args, m)
    finally:
        if lock is not None:
            lock.unlink(missing_ok=True)


def _vbsp_main_retry(args: list[str], m: Path) -> int:
    rc = _vbsp_main(list(args))
    # primeira compilação de um mapa (clone novo, sem <mapa>.tjfix.json): o auto-prop só liga lendo o registro, e
    # o registro só nasce no fim desta compilação. Se ela falhou por vértice sem auto-prop, uma segunda rodada no
    # mesmo F9 já o usa — senão quem acabou de clonar o projeto via o primeiro compile falhar (teste e2e na VM)
    if rc != 0 and os.environ.get("HT_AUTOPROP") != "0" and "-onlyents" not in {a.lower() for a in args}:
        import json
        rec_f = m.with_suffix(".tjfix.json")
        try:
            rec = json.loads(rec_f.read_text()) if rec_f.exists() else {}
        except ValueError:
            rec = {}
        if rec.get("falhou") and rec.get("verts") and not rec["verts"].get("ok") and "autoprop" not in rec:
            print("\nht-vbsp: não coube nos vértices e o auto-prop ainda não tinha registro deste mapa: "
                  "recompilando já com ele.\n", flush=True)
            rc = _vbsp_main(list(args))
    return rc


def _vbsp_main(args: list[str]) -> int:
    if not args:
        print("uso: ht-vbsp [opções do vbsp] -game <gamedir> <path\\file>", file=sys.stderr)
        return 2
    from hammertools import update
    rc = update.before_compile(args)
    if rc is not None:
        return rc
    map_arg = Path(args[-1])
    src = map_arg if map_arg.suffix.lower() == ".vmf" else map_arg.with_suffix(".vmf")
    gamedir = None
    for i, a in enumerate(args[:-1]):
        if a.lower() == "-game" and i + 1 < len(args):
            gamedir = Path(args[i + 1])
    real = _find_real_vbsp(gamedir)
    if real is None:
        print("ht-vbsp: não achei o vbsp.exe real (defina HT_VBSP)", file=sys.stderr)
        return 2

    out_dir = src.parent / "build"
    out_dir.mkdir(parents=True, exist_ok=True)
    out = out_dir / src.name
    # compile é o "check final": o fonte sai limpo de preview (desligue com HT_KEEP_PREVIEW=1)
    if os.environ.get("HT_KEEP_PREVIEW") != "1":
        n_prev = clear_preview(src)
        if n_prev:
            print(f"ht-vbsp: preview removido do fonte ({n_prev} objeto(s)); recarregue o mapa no Hammer++ antes de salvar de novo")
    kept: list = []
    n_groups, n_solids, warnings = build(src, out, str(gamedir) if gamedir else None, keep=kept)
    # o que o lint acha e tem conserto seguro é consertado aqui, no build/ (o fonte não muda)
    fixed_faces = 0
    try:
        from hammertools import fix as _fix
        fixed_faces = _fix.autofix_build(out, gamedir, src.stem, log=lambda m: print(m, flush=True), v=kept[0])
    except Exception as e:  # noqa: BLE001  conserto automático nunca derruba o compile
        print(f"ht-vbsp: conserto automático falhou ({e}); seguindo sem ele", flush=True)
    from hammertools.lint import active_cordon, cordon_helper_brushes, hidden_count
    # o mesmo objeto segue até a primeira passada do vbsp (cada carga do VMF de 30 MB custa ~2 s; eram 6)
    built = kept[0]
    spawns = [e for e in built.entities if e["classname"].lower() in SPAWN_CLASSES]
    if not spawns:
        print("\nht-vbsp: AVISO: o mapa compilado não tem NENHUM ponto de spawn (info_player_start...): o jogador nasce "
              "na origem do mundo. Confira o ht_spawnroom (início e _end com o mesmo targetname) ou ponha um "
              "info_player_start.\n", flush=True)
    # props do `ht prop` vêm do fonte: o -StaticPropLighting que eles precisam é global, os outros ficam sem luz por vértice
    from hammertools import autoprop as _ap
    if _ap.isolate_prop_light(built):
        vmfio.save(built, out)
    helpers = cordon_helper_brushes(built)
    if helpers:
        for sol in [b for b in built.brushes if b.id in set(helpers)]:
            built.remove_brush(sol)
        vmfio.save(built, out)
        print(f"\nht-vbsp: {len(helpers)} brush(es) de cordon salvos no VMF removidos do build/ ({', '.join(map(str, helpers))}).\n", flush=True)
    # limite de coordenadas do engine: com o mundo encostando em ±16384 o mapa não carrega
    from hammertools import extents
    ext = extents.clamp(built)
    if any(ext.values()):
        vmfio.save(built, out)
        print("\nht-vbsp: perto da borda do mundo (o engine recusa o mapa: \"Map coordinate extents are too large\"):", flush=True)
        for line in extents.report(ext):
            print(f"ht-vbsp: {line}", flush=True)
        print("ht-vbsp: corrigido só no build/; mova essa geometria para dentro no mapa.\n", flush=True)
    n_hidden = hidden_count(built)
    if n_hidden:
        print(f"\nht-vbsp: AVISO: {n_hidden} objeto(s) oculto(s) no Hammer não serão compilados (mostre tudo com "
              "Ctrl+Shift+H se quiser o mapa inteiro).\n", flush=True)
    box = active_cordon(built)
    if box:
        print(f"\nht-vbsp: AVISO: cordon ativo, só a caixa {box[0]}..{box[1]} será compilada (o resto fica de fora e as bordas "
              "dão leak). Desligue em Map > Cordon se quiser o mapa inteiro.\n", flush=True)
    for w in warnings:
        print(f"ht-vbsp aviso: {w}", file=sys.stderr)
    print(f"ht-vbsp: {n_groups} marcador(es) -> {n_solids} brush(es) em {out}")

    # -onlyents precisa do .bsp anterior ao lado do vmf de entrada
    prev = src.with_suffix(".bsp")
    if prev.exists():
        shutil.copy2(prev, out.with_suffix(".bsp"))

    cmd = [str(real), *args[:-1], str(out.with_suffix(""))]
    cache = src.with_suffix(".seal.json")
    from hammertools import seal
    geometry = seal.fingerprint(out.read_text(encoding="utf-8", errors="replace"))
    if cache.exists() and os.environ.get("HT_NO_SEAL") != "1":
        # validade por tampa: a de outra geometria só cai se a VIZINHANÇA dela mudou — uma edição longe não
        # invalida o cache inteiro (antes, qualquer brush movido custava a selagem inteira na compilação seguinte)
        valido = seal.cache_valid(cache, geometry)
        n_ents = len(built.entities)
        used, dropped = seal.apply_cache(built, cache, geometry)
        if used:
            vmfio.save(built, out)
        elif len(built.entities) != n_ents:
            built = vmfio.load(out)     # sem tampa aplicada o build não é regravado: as remoções não valem
        if not valido and not used:
            stale = cache.with_suffix(".velho.json")
            cache.replace(stale)
            print(f"ht-vbsp: cache de tampas {cache.name} é de outra geometria (o mapa mudou); não vale mais, guardado "
                  f"em {stale.name}\n", flush=True)
        else:
            print(f"ht-vbsp: {used} tampa(s) de leak do cache {cache.name}" +
                  (f" ({dropped} velha(s) descartada(s): o mapa mudou ali)" if dropped else "") +
                  ("" if valido else " (o resto do cache é de outra geometria e caiu na conferência local)") +
                  " (apague o arquivo pra refazer do zero)\n", flush=True)
    # auto-prop: o mapa não coube nos tetos da última vez (precisou de -notjunc, passou de 90% dos vértices ou os
    # passos de redução não resolveram): tira geometria de detail do BSP virando prop_static antes de compilar
    # (HT_AUTOPROP=0 desliga). O registro é gravado mesmo quando a compilação falha, senão ele nunca nasce e o
    # auto-prop nunca dispara — o mapa ficava em loop de descoberta até uma compilação fechar sem erro
    ap_info = None
    rec0 = _tj_record(out)
    flags = {a.lower() for a in args}
    if (os.environ.get("HT_AUTOPROP") != "0" and "-onlyents" not in flags and "-notjunc" not in flags and rec0
            and (rec0.get("ap_calib") or rec0.get("result") == "notjunc" or rec0.get("vertices", 0) > 0.90 * LIMIT
                 or (rec0.get("verts") and not rec0["verts"].get("ok")))):
        ap_info = _autoprop(out, gamedir, real, rec0, v=built)
        if ap_info.get("erro"):
            built = vmfio.load(out)     # falhou no meio: o objeto pode ter ficado pela metade, o arquivo não
    # t-junctions: repete o que deu certo da última vez em vez de descobrir de novo compilando
    plan = None if ap_info and ap_info.get("models") else None if "-notjunc" in (a.lower() for a in args) or "-onlyents" in (a.lower() for a in args) else _tj_plan(src, out, v=built)
    planned = None
    if plan and plan[0] == "notjunc":
        args = [*args[:-1], "-notjunc", args[-1]]
        cmd = [str(real), *args[:-1], str(out.with_suffix(""))]
        planned = {"result": "notjunc", "est_idx": plan[2], "memoria": True, **{k: v for k, v in _tj_record(out).items() if k == "calib"}}
        print("ht-vbsp: a última compilação deste mapa precisou de -notjunc e as t-junctions não diminuíram: indo "
              "direto (HT_TJ_RETRY=1 recalcula).\n", flush=True)
    elif plan and plan[0] == "convertido" and plan[1]:
        from hammertools import optimize
        v = built
        ids = [i for i in plan[1] if any(e.id == i for e in v.by_class["func_detail"])]
        n = optimize.detail_to_brush(v, ids)
        vmfio.save(v, out)
        planned = {"result": "convertido", "func_detail": len(ids), "func_brush": n, "detail_ids": ids, "est_idx": plan[2], "memoria": True}
        print(f"ht-vbsp: repetindo a conversão que deu certo: {len(ids)} func_detail -> {n} func_brush.\n", flush=True)
    # limite de coordenadas no objeto que já está na memória (tampas do cache podem passar dele); o arquivo fica igual
    # a ele, então a primeira passada não carrega o VMF de novo só para conferir
    if any(extents.clamp(built).values()):
        vmfio.save(built, out)
    st = out.stat()
    _CLAMPED[str(out)] = (st.st_mtime_ns, st.st_size)
    del built
    sealing = os.environ.get("HT_NO_SEAL") != "1" and "-onlyents" not in flags
    rc, text = _run_vbsp(_leaktest(cmd) if sealing else cmd)
    seal_info = None
    if "leaked" in text.lower() and sealing:
        rc, text, seal_info = _fix_leak(real, cmd, out, gamedir)
    verts_info = None
    if "too many unique verts" in text.lower() and "leaked" not in text.lower():   # vazando, o vbsp mantém todas as faces: contagem sem sentido
        rc, text, verts_info = _fix_verts(real, args, out)
    notjunc = "-notjunc" in (a.lower() for a in args)
    info = {"result": "notjunc" if notjunc else "direto"}
    if verts_info:
        info["verts"] = verts_info
    if seal_info:
        info["seal"] = seal_info
    if planned and "too many t-junctions" not in text.lower():
        info = {**info, **planned}    # só o plano por cima: verts/seal desta rodada continuam no registro
    elif "too many t-junctions" not in text.lower() and not notjunc and "leaked" not in text.lower():
        # fechou direto: aprende a calibração (índices reais / estimativa) para dimensionar a próxima vez
        try:
            from hammertools import optimize
            from hammertools.lint import bsp_counts
            _, est = optimize.detail_tjunction_costs(vmfio.load(out))
            idx = bsp_counts(out.with_suffix(".bsp")).get("indices", 0)
            if est > 0 and idx > 0:
                info["est_idx"], info["calib"] = est, round(idx / est, 4)
        except Exception:
            pass
    if ap_info and ap_info.get("models") and "too many t-junctions" in text.lower() and not notjunc:
        # ainda não coube: a calibração estava baixa; o teto mostra o mínimo real -> mais uma rodada, uma compilação
        from hammertools import autoprop
        est = autoprop.estimate(vmfio.load(out))
        floor = LIMIT / max(1.0, est.idx_total)
        print(f"ht-vbsp: auto-prop: ainda estoura; a calibração sobe para {floor * 1.15:.2f} e converto mais.", flush=True)
        more = _autoprop(out, gamedir, real, {**rec0, "ap_calib": max(floor * 1.15, ap_info.get("calib_used", 0) * 1.15)})
        ap_info["models"] += more.get("models", 0)
        ap_info["calib_min"] = round(floor, 4)
        if more.get("models"):
            rc, text = _run_vbsp(cmd)
    if "too many t-junctions" in text.lower() and not notjunc:
        if planned:
            print("ht-vbsp: a conversão da última vez não coube mais; recalculando.", flush=True)
        rc, fix_info = _fix_tjunctions(real, args, out, text)
        # o vbsp só confere vértices depois das t-junctions: com -notjunc pode estourar o teto só agora
        text_nj = fix_info.pop("_text", "")
        info = {**info, **fix_info}   # mescla: verts/seal desta rodada não somem do registro
        if "too many unique verts" in text_nj.lower() and "leaked" not in text_nj.lower():
            rc, text, verts_info = _fix_verts(real, [*args[:-1], "-notjunc", args[-1]], out)
            info["verts"] = verts_info
    if rc == 0 and "-onlyents" not in (a.lower() for a in args) and os.environ.get("HT_NO_PHANTOM") != "1":
        extra = ["-notjunc"] if info.get("result") == "notjunc" and not notjunc else []
        rc, info["phantom"] = _fix_phantoms(real, [*args[:-1], *extra], out)
    # daqui em diante o build/ não muda mais: registro, cache de tampas, pack e conferência dos props leem o mesmo VMF
    # (carregar um VMF de 30 MB custa ~2 s; eram 4 cargas iguais)
    _final: list = []

    def final_vmf():
        if not _final:
            _final.append(vmfio.load(out))
        return _final[0]
    # registro pro `ht lint` marcar quais t-junctions a compilação resolveu (<mapa>.tjfix.json ao lado do fonte).
    # Grava MESMO quando a compilação falha ("falhou"): sem registro a próxima refaz a descoberta inteira
    # (conversão que não coube, -notjunc, nodraw, optimize = várias rodadas de vbsp, sempre iguais) e o auto-prop
    # não dispara (ele lê este registro) — o mapa ficava preso nesse loop até uma compilação fechar por acaso.
    # Contagens e calibração só de compilação que fechou: a BSP de uma falha pode ser a da compilação anterior
    # (o -onlyents de cima copia o .bsp velho ao lado da entrada) e os índices de -notjunc não passam pelo FixTjuncs
    if "-onlyents" not in (a.lower() for a in args):
        import json, time
        info["quando"] = time.strftime("%Y-%m-%d %H:%M")
        if rc != 0:
            info["falhou"] = True
        if rc == 0:
            try:
                from hammertools.lint import bsp_counts
                info.update(bsp_counts(out.with_suffix(".bsp")))
            except Exception as e:  # BSP ilegível não impede o registro
                info["erro_bsp"] = str(e)
        if ap_info:
            info["autoprop"] = ap_info
            if ap_info.get("models"):
                fixed = info.get("result") != "notjunc"
                info["ap_calib"] = ap_info.get("calib_used") if fixed else round(max(ap_info.get("calib_used", 0) * 1.15, ap_info.get("calib_min", 0) * 1.15), 4)
                info["ap_vcalib"] = ap_info.get("vcalib_used")
        elif rec0.get("ap_calib"):
            info["ap_calib"], info["ap_vcalib"] = rec0["ap_calib"], rec0.get("ap_vcalib")
        try:   # calibração do mapa compilado (estimativa x real), para o próximo auto-prop
            from hammertools import autoprop
            est = autoprop.estimate(final_vmf())
            if est.verts_total and info.get("vertices"):
                info["vcalib"] = round(info["vertices"] / est.verts_total, 4)
            if est.idx_total and info.get("indices") and info.get("result") != "notjunc":
                info["calib"] = round(info["indices"] / est.idx_total, 4)
            elif ap_info and ap_info.get("calib_min"):
                info["calib"] = round(ap_info["calib_min"] * 1.15, 4)
            elif rec0.get("calib"):
                info["calib"] = rec0["calib"]
        except Exception:
            pass
        if "conv_falhou" not in info and info.get("result") == "notjunc" and rec0.get("conv_falhou"):
            info["conv_falhou"] = rec0["conv_falhou"]   # a tentativa que falhou segue valendo enquanto for notjunc
        # falhou sem aprender nada novo (erro que não teve a ver com tetos): não sobrescreve um registro bom
        if rc == 0 or set(info) - {"result", "quando", "falhou", "seal"}:
            src.with_suffix(".tjfix.json").write_text(json.dumps(info))
    # tampas de leak (visgroup ht_seal do build/) viram cache: a próxima compilação começa delas (cada uma com a
    # impressão da própria vizinhança, pra valer mesmo depois de uma edição longe dali)
    if seal_info and os.environ.get("HT_NO_SEAL") != "1":
        from hammertools import seal
        from srctools import Vec
        v_cache = final_vmf()
        plugs = seal.plugs_in(v_cache)
        removed = (seal.cached_removals(cache) if cache.exists() else []) + \
            [(c, Vec(*o)) for c, o in seal_info.get("removidas", [])]
        if plugs or removed:
            seal.save_cache(cache, plugs, removed, geometry, v_cache)
    # modelos do auto-prop vão dentro do BSP (não existem no addon de conteúdo de ninguém); HT_PACK_PROPS=0 desliga
    if rc == 0 and ((ap_info and ap_info.get("models")) or fixed_faces) and gamedir and os.environ.get("HT_PACK_PROPS") != "0" \
            and out.with_suffix(".bsp").exists():
        try:
            from hammertools import pack
            pr = pack.pack_generated(final_vmf(), out.with_suffix(".bsp"), Path(gamedir), src.stem)
            print(f"ht-vbsp: {len(pr.added)} arquivo(s) dos props gerados embutidos no BSP ({pr.bytes_added / 1e6:.1f} MB)"
                  + (f"; {len(pr.missing)} faltando" if pr.missing else ""), flush=True)
        except Exception as e:  # noqa: BLE001
            print(f"ht-vbsp: não consegui embutir os props gerados ({e}); rode `ht pack`", flush=True)
    # regiões (<mapa>.regioes.json): o JSON vai dentro do BSP para o addon de céu do jogo ler
    if rc == 0 and out.with_suffix(".bsp").exists():
        try:
            from hammertools import regioes
            if (reg := regioes.load(src)) is not None:
                name = regioes.embed(out.with_suffix(".bsp"), reg, src.stem)
                print(f"ht-vbsp: regiões embutidas no BSP ({name}: {len(reg['regioes'])} região(ões))", flush=True)
        except Exception as e:  # noqa: BLE001
            print(f"ht-vbsp: não consegui embutir as regiões ({e})", flush=True)
    # água rasa: o reflexo planar renderiza de uma câmera abaixo do fundo e vaza um pontilhado azul na parede
    if rc == 0 and out.with_suffix(".bsp").exists():
        try:
            from hammertools import agua
            mats = agua.fix_shallow_water(out.with_suffix(".bsp"))
            if mats:
                print(f"ht-vbsp: {len(mats)} água(s) rasa(s) (< {agua.RASA} u) sem reflexo planar (a refração fica)", flush=True)
        except Exception as e:  # noqa: BLE001
            print(f"ht-vbsp: não consegui ajustar a água rasa ({e})", flush=True)
    # pasta embutir/ do projeto: o que os addons leem do mapa (minimapa, regiões) vai junto com cada compilação
    if rc == 0 and out.with_suffix(".bsp").exists() and (src.parent / "embutir").is_dir():
        try:
            from hammertools import embutir
            names = embutir.embed_dir(out.with_suffix(".bsp"), src.parent / embutir.PASTA)
            print(f"ht-vbsp: {len(names)} arquivo(s) de {embutir.PASTA}/ embutidos no BSP", flush=True)
        except Exception as e:  # noqa: BLE001
            print(f"ht-vbsp: não consegui embutir {src.parent / 'embutir'} ({e})", flush=True)
    # o vbsp descarta prop_static em silêncio (modelo sem malha): sem o prop de colisão a peça fica atravessável
    if rc == 0 and ap_info and ap_info.get("models") and out.with_suffix(".bsp").exists():
        try:
            from collections import Counter
            from hammertools import autoprop as _ap
            want = Counter(e["model"].lower() for e in final_vmf().by_class["prop_static"]
                           if f"/{_ap.MODEL_DIR}/" in e["model"])
            have = _ap.bsp_static_models(out.with_suffix(".bsp"))
            lost = sum((want - have).values())
            if lost:
                print(f"ht-vbsp: AVISO: o vbsp descartou {lost} prop(s) do auto-prop (ex.: {next(iter(want - have))}); "
                      "a peça some ou fica sem colisão. Rode de novo com --ht-no-autoprop e reporte.", flush=True)
        except Exception as e:  # noqa: BLE001
            print(f"ht-vbsp: não consegui conferir os props no BSP ({e})", flush=True)
    for ext in (".bsp", ".prt", ".lin", ".log"):
        f = out.with_suffix(ext)
        if f.exists():
            shutil.copy2(f, src.with_suffix(ext))
    return rc
