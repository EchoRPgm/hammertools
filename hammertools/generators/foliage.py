"""ht_foliage: espalha prop_static (folhagem, árvores, pedras) numa área, apoiados no chão.

Área: retângulo entre ht_foliage e ht_foliage_end (cantos opostos) ou, com ht_foliage_node (keyvalue `order`),
o polígono início -> nodes -> fim. Pontos por Poisson disc (distância mínima `spacing`, aspecto natural sem
grade), cada um desce num raio vertical até o primeiro brush de mundo / func_detail / displacement. Filtros:
inclinação máxima, texturas aceitas/recusadas, props que já existem por perto. Tudo determinístico pela
`seed` e pelo targetname: o mesmo VMF gera os mesmos props em todo compile.

Roda depois dos outros geradores (LATE), pra apoiar em terreno/escada gerados e não empilhar com outro
ht_foliage que já passou.
"""
from __future__ import annotations

import math
import random

from srctools import VMF, Vec
from srctools.math import Matrix
from srctools.vmf import Solid

from hammertools.core import geom
from hammertools.core.vmf import Group, origin
from hammertools.generators import Result, register

DEFAULTS = {
    "spacing": 64.0, "density": 100.0, "max_count": 0, "seed": 1,
    "random_yaw": "1", "yaw": 0.0, "tilt": 0.0, "align": 0.0, "z_offset": 0.0, "max_slope": 35.0,
    "materials": "", "exclude_materials": "", "avoid_props": "1", "ray_up": 128.0, "ray_down": 1024.0,
    "skin_max": 0, "solid": "6", "shadows": "1", "fade_min": -1.0, "fade_max": 0.0,
}
N_MODELS = 6
SOLID_ENTS = {"func_detail", "func_brush", "func_wall", "func_lod"}
PROP_CLASSES = {"prop_static", "prop_dynamic", "prop_dynamic_override", "prop_physics", "prop_physics_multiplayer"}
CELL = 256.0          # balde da busca espacial (XY)
MAX_POINTS = 20000    # trava de segurança por grupo
CLEARANCE = 8.0       # vão livre mínimo entre o fundo do brush onde o raio nasce e o chão achado


def _f(ent, k):
    try:
        return float(ent.get(k) or DEFAULTS[k])
    except ValueError:
        return float(DEFAULTS[k])


def _area(group: Group) -> list[tuple[float, float]] | None:
    start, end = group.by_role("start"), group.by_role("end")
    if start is None or end is None:
        return None
    a, b = origin(start), origin(end)
    nodes = sorted((e for e in group.ents if e["classname"].endswith("_node")), key=lambda e: float(e.get("order", 0)))
    if nodes:
        return [(p.x, p.y) for p in [a] + [origin(n) for n in nodes] + [b]]
    return [(min(a.x, b.x), min(a.y, b.y)), (max(a.x, b.x), min(a.y, b.y)),
            (max(a.x, b.x), max(a.y, b.y)), (min(a.x, b.x), max(a.y, b.y))]


def _inside(poly: list[tuple[float, float]], x: float, y: float) -> bool:
    hit = False
    j = len(poly) - 1
    for i in range(len(poly)):
        (xi, yi), (xj, yj) = poly[i], poly[j]
        if (yi > y) != (yj > y) and x < (xj - xi) * (y - yi) / (yj - yi) + xi:
            hit = not hit
        j = i
    return hit


def poisson(poly: list[tuple[float, float]], r: float, rng: random.Random, k: int = 30) -> list[tuple[float, float]]:
    """Bridson: pontos dentro do polígono, nenhum par a menos de r."""
    xs, ys = [p[0] for p in poly], [p[1] for p in poly]
    x0, y0, x1, y1 = min(xs), min(ys), max(xs), max(ys)
    cs = r / math.sqrt(2)
    grid: dict[tuple[int, int], tuple[float, float]] = {}
    pts: list[tuple[float, float]] = []

    def cell(p):
        return int((p[0] - x0) // cs), int((p[1] - y0) // cs)

    def ok(p):
        if not (x0 <= p[0] <= x1 and y0 <= p[1] <= y1) or not _inside(poly, *p):
            return False
        cx, cy = cell(p)
        for gx in range(cx - 2, cx + 3):
            for gy in range(cy - 2, cy + 3):
                q = grid.get((gx, gy))
                if q is not None and (q[0] - p[0]) ** 2 + (q[1] - p[1]) ** 2 < r * r:
                    return False
        return True

    seed = None
    for _ in range(200):  # primeiro ponto: sorteia até cair dentro (polígono côncavo/fino)
        p = (rng.uniform(x0, x1), rng.uniform(y0, y1))
        if _inside(poly, *p):
            seed = p
            break
    if seed is None:
        return pts
    active = [seed]
    pts.append(seed)
    grid[cell(seed)] = seed
    while active and len(pts) < MAX_POINTS:
        i = rng.randrange(len(active))
        base = active[i]
        for _ in range(k):
            ang, dist = rng.uniform(0, 2 * math.pi), rng.uniform(r, 2 * r)
            p = (base[0] + math.cos(ang) * dist, base[1] + math.sin(ang) * dist)
            if ok(p):
                pts.append(p)
                grid[cell(p)] = p
                active.append(p)
                break
        else:
            active[i] = active[-1]
            active.pop()
    return pts


class Ground:
    """Superfícies onde a folhagem pode apoiar, com busca por baldes XY. Raio sempre vertical pra baixo."""

    def __init__(self, vmf: VMF, lo: tuple[float, float], hi: tuple[float, float]):
        self.brushes: list[tuple[list[tuple[float, float, float, float, str]], tuple]] = []
        self.tris: list[tuple[tuple[Vec, Vec, Vec], str]] = []
        self.buckets: dict[tuple[int, int], list[tuple[str, int]]] = {}
        solids: list[Solid] = list(vmf.brushes) + [s for e in vmf.entities if e["classname"] in SOLID_ENTS for s in e.solids]
        for s in solids:
            try:
                blo, bhi = s.get_bbox()
            except Exception:
                continue
            if blo.x > hi[0] or bhi.x < lo[0] or blo.y > hi[1] or bhi.y < lo[1]:
                continue
            disp = [side for side in s.sides if side.is_disp]
            if disp:
                mat = disp[0].mat
                for tri in geom.disp_triangles(s):
                    self.tris.append((tri, mat))
                    tx, ty = [v.x for v in tri], [v.y for v in tri]
                    self._put(("t", len(self.tris) - 1), min(tx), min(ty), max(tx), max(ty))
                continue
            if all(side.mat.lower().startswith("tools/") for side in s.sides):
                continue  # clip, trigger, skybox, hint, nodraw puro: não é chão
            planes = []
            for side in s.sides:
                n, p = geom.outward(side)
                planes.append((n.x, n.y, n.z, n.dot(p), side.mat))
            self.brushes.append((planes, (blo, bhi)))
            self._put(("b", len(self.brushes) - 1), blo.x, blo.y, bhi.x, bhi.y)

    def _put(self, ref, x0, y0, x1, y1):
        for cx in range(int(math.floor(x0 / CELL)), int(math.floor(x1 / CELL)) + 1):
            for cy in range(int(math.floor(y0 / CELL)), int(math.floor(y1 / CELL)) + 1):
                self.buckets.setdefault((cx, cy), []).append(ref)

    def down(self, x: float, y: float, z_top: float, z_bottom: float) -> tuple[float, Vec, str] | str | None:
        """(z do impacto, normal da superfície, material) do primeiro chão abaixo de z_top; None sem chão;
        "dentro" se o raio nasce dentro de um brush (parede, prédio, rampa alta) e não sai dele num vão livre:
        o chão de baixo estaria enterrado. Marquise: o raio sai pelo fundo dela e o piso abaixo vale."""
        best: tuple[float, Vec, str] | None = None
        z_free = math.inf  # abaixo daqui o raio está fora dos brushes onde nasceu
        for kind, i in self.buckets.get((int(math.floor(x / CELL)), int(math.floor(y / CELL))), ()):
            if kind == "b":
                planes, (blo, bhi) = self.brushes[i]
                if not (blo.x - 0.01 <= x <= bhi.x + 0.01 and blo.y - 0.01 <= y <= bhi.y + 0.01):
                    continue
                z_in, z_out, face = math.inf, -math.inf, None
                for nx, ny, nz, d, mat in planes:
                    # ponto (x, y, z) está do lado de dentro do plano se nx*x + ny*y + nz*z <= d
                    rest = d - nx * x - ny * y
                    if abs(nz) < 1e-9:
                        if rest < -1e-4:
                            break  # fora de uma face vertical: o raio não passa por este brush
                        continue
                    zp = rest / nz
                    if nz > 0:  # face virada pra cima: dentro abaixo dela, o raio entra aqui
                        if zp < z_in:
                            z_in, face = zp, (Vec(nx, ny, nz), mat)
                    elif zp > z_out:
                        z_out = zp
                else:
                    if face is None or z_in < z_out - 1e-4:
                        continue
                    if z_in > z_top + 1e-4:
                        if z_out < z_top:
                            z_free = min(z_free, z_out)
                        continue
                    if z_in < z_bottom:
                        continue
                    if best is None or z_in > best[0]:
                        best = (z_in, face[0], face[1])
            else:
                tri, mat = self.tris[i]
                t = geom.ray_triangle(Vec(x, y, z_top), Vec(0, 0, -1), tri)
                if t is None:
                    continue
                z = z_top - t
                if z < z_bottom or (best is not None and z <= best[0]):
                    continue
                n = Vec.cross(tri[1] - tri[0], tri[2] - tri[0]).norm()
                best = (z, n if n.z >= 0 else -n, mat)
        if z_free < math.inf and (best is None or best[0] > z_free - CLEARANCE):
            return "dentro"
        return best


def _mat_match(mat: str, patterns: list[str]) -> bool:
    m = mat.lower().replace("\\", "/")
    return any(p in m for p in patterns)


def _patterns(s: str) -> list[str]:
    return [p.strip().lower().replace("\\", "/") for p in s.replace(",", ";").split(";") if p.strip()]


def _angles(normal: Vec, align: float, yaw: float, tilt: float, rng: random.Random) -> tuple[float, float, float]:
    up = (Vec(0, 0, 1) * (1 - align) + normal * align).norm()
    if tilt > 0:
        axis_ang = rng.uniform(0, 2 * math.pi)
        axis = Vec(math.cos(axis_ang), math.sin(axis_ang), 0)
        a = math.radians(rng.uniform(0, tilt))
        up = (up * math.cos(a) + Vec.cross(axis, up) * math.sin(a) + axis * axis.dot(up) * (1 - math.cos(a))).norm()
    f0 = Vec(math.cos(math.radians(yaw)), math.sin(math.radians(yaw)), 0)
    fwd = f0 - up * f0.dot(up)
    if fwd.mag() < 1e-6:
        fwd = Vec(1, 0, 0) - up * up.x
    fwd = fwd.norm()
    ang = Matrix.from_basis(x=fwd, y=Vec.cross(up, fwd), z=up).to_angle()
    return ang.pitch, ang.yaw, ang.roll


@register("ht_foliage", late=True)
def generate(vmf: VMF, group: Group) -> Result:
    res = Result()
    poly = _area(group)
    if poly is None:
        res.warnings.append(f"{group.name}: precisa de ht_foliage e ht_foliage_end (cantos opostos) com o mesmo targetname")
        return res
    start = group.by_role("start")
    models: list[tuple[str, float]] = []
    for i in range(1, N_MODELS + 1):
        m = (start.get(f"model{i}") or "").strip()
        if m:
            models.append((m.replace("\\", "/"), max(0.0, _float(start.get(f"weight{i}"), 1.0))))
    models = [(m, w) for m, w in models if w > 0]
    if not models:
        res.warnings.append(f"{group.name}: nenhum modelo (preencha Modelo 1..{N_MODELS})")
        return res

    spacing = max(4.0, _f(start, "spacing"))
    rng = random.Random(f"{int(_f(start, 'seed'))}:{group.name}")
    pts = poisson(poly, spacing, rng)
    if len(pts) >= MAX_POINTS:
        res.warnings.append(f"{group.name}: área grande demais para o espaçamento; parei em {MAX_POINTS} pontos")
    density = min(100.0, max(0.0, _f(start, "density")))
    pts = [p for p in pts if rng.random() * 100 < density]
    max_count = int(_f(start, "max_count"))
    if max_count > 0 and len(pts) > max_count:
        rng.shuffle(pts)
        pts = pts[:max_count]

    zs = [origin(e).z for e in group.ents]
    z_top, z_bottom = max(zs) + _f(start, "ray_up"), min(zs) - _f(start, "ray_down")
    xs, ys = [p[0] for p in poly], [p[1] for p in poly]
    ground = Ground(vmf, (min(xs), min(ys)), (max(xs), max(ys)))

    avoid = []
    if start.get("avoid_props", DEFAULTS["avoid_props"]) == "1":
        r = spacing * 0.75
        for e in vmf.entities:
            if e["classname"] in PROP_CLASSES and e.get("origin"):
                o = origin(e)
                if min(xs) - r <= o.x <= max(xs) + r and min(ys) - r <= o.y <= max(ys) + r:
                    avoid.append((o.x, o.y))
    only, never = _patterns(start.get("materials", "")), _patterns(start.get("exclude_materials", ""))
    min_nz = math.cos(math.radians(min(90.0, max(0.0, _f(start, "max_slope")))))
    total_w = sum(w for _, w in models)
    random_yaw = start.get("random_yaw", DEFAULTS["random_yaw"]) == "1"
    yaw0, tilt, align = _f(start, "yaw"), max(0.0, _f(start, "tilt")), min(1.0, max(0.0, _f(start, "align")))
    z_off, skin_max = _f(start, "z_offset"), int(_f(start, "skin_max"))
    kv_common = {"solid": start.get("solid") or DEFAULTS["solid"],
                 "fademindist": f"{_f(start, 'fade_min'):g}", "fademaxdist": f"{_f(start, 'fade_max'):g}",
                 "disableshadows": "0" if start.get("shadows", DEFAULTS["shadows"]) == "1" else "1"}

    skipped = {"sem chão": 0, "dentro de brush": 0, "inclinação": 0, "textura": 0, "perto de prop": 0}
    for x, y in pts:
        # sorteios sempre na mesma ordem por ponto, pra um filtro não mudar o resto da área
        pick, yaw_r, skin = rng.uniform(0, total_w), rng.uniform(0, 360), rng.randint(0, max(0, skin_max))
        sub = random.Random(rng.random())
        if avoid and any((ax - x) ** 2 + (ay - y) ** 2 < (spacing * 0.75) ** 2 for ax, ay in avoid):
            skipped["perto de prop"] += 1
            continue
        hit = ground.down(x, y, z_top, z_bottom)
        if hit is None or hit == "dentro":
            skipped["sem chão" if hit is None else "dentro de brush"] += 1
            continue
        z, normal, mat = hit
        if normal.z < min_nz - 1e-6:
            skipped["inclinação"] += 1
            continue
        if (only and not _mat_match(mat, only)) or (never and _mat_match(mat, never)):
            skipped["textura"] += 1
            continue
        acc = 0.0
        model = models[-1][0]
        for m, w in models:
            acc += w
            if pick < acc:
                model = m
                break
        p, yw, r = _angles(normal, align, yaw_r if random_yaw else yaw0, tilt, sub)
        kv = dict(kv_common, origin=f"{x:.2f} {y:.2f} {z + z_off:.2f}", angles=f"{p:.2f} {yw:.2f} {r:.2f}", model=model)
        if skin_max > 0:
            kv["skin"] = str(skin)
        res.ents.append(vmf.create_ent("prop_static", **kv))

    if not res.ents:
        why = ", ".join(f"{k}: {v}" for k, v in skipped.items() if v) or "área pequena para o espaçamento"
        res.warnings.append(f"{group.name}: nenhum prop colocado ({why})")
    return res


def _float(s, default: float) -> float:
    try:
        return float(s) if s not in (None, "") else default
    except ValueError:
        return default
