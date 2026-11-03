"""ht_roomlight: iluminação de ambiente num retângulo (cantos opostos no chão).

Grade de pontos entre ht_roomlight e ht_roomlight_end: quanto maior a área, mais pontos
(células centradas de ~`spacing`). Cada ponto acha o teto por raio vertical pra cima e recebe
prop_static (luminária) + light_spot reto pra baixo (~70% da força) + light omni de
preenchimento (~30%). A força é deduzida da altura local (atenuação quadrática): claro sem
exagerar. Sem teto achado (céu, fora de sala), a luz fica a `height` acima do piso.
Roda LATE, depois dos geradores de geometria, pra achar teto de terreno/escadas gerados.
"""
from __future__ import annotations

import math

from srctools import VMF, Vec
from srctools.vmf import Solid

from hammertools.core import geom
from hammertools.core.vmf import Group, origin
from hammertools.generators import Result, register

DEFAULTS = {
    "spacing": 192.0, "height": 128.0, "height_max": 1024.0, "max_count": 64,
    "color": "255 244 220", "brightness": "", "cone": 0.0, "with_prop": "1",
    "model": "models/props_c17/light_cagelight01_on.mdl", "yaw": 0.0,
    "prop_z": 0.0, "light_z": -8.0,
}
E_ALVO = 0.015          # iluminância-alvo no piso (calibrado no padrão do ht_lights)
I_MIN, I_MAX = 60, 800  # travas da força total por ponto
SPOT_SHARE = 0.7        # fração da força na spot; o omni leva o resto
CONE_MIN, CONE_MAX = 25.0, 60.0
H_MIN = 32.0            # altura mínima pro cálculo (evita divisão por ~0)
SOLID_ENTS = {"func_detail", "func_brush", "func_wall", "func_lod"}
CELL = 256.0            # balde da busca espacial (XY), como no foliage


def _f(ent, k):
    try:
        return float(ent.get(k) or DEFAULTS[k])
    except ValueError:
        return float(DEFAULTS[k])


class Ceilings:
    """Primeiro teto acima de cada ponto: brushes de mundo/entidade sólida, por baldes XY.
    Sólidos só de ferramentas (skybox, clip, nodraw) não são teto. Deslocamento usa o plano-base."""

    def __init__(self, vmf: VMF, lo: tuple[float, float], hi: tuple[float, float]):
        self.brushes: list[tuple[list[tuple[float, float, float, float]], tuple]] = []
        self.buckets: dict[tuple[int, int], list[int]] = {}
        solids: list[Solid] = list(vmf.brushes) + [s for e in vmf.entities if e["classname"] in SOLID_ENTS for s in e.solids]
        for s in solids:
            try:
                blo, bhi = s.get_bbox()
            except Exception:
                continue
            if blo.x > hi[0] or bhi.x < lo[0] or blo.y > hi[1] or bhi.y < lo[1]:
                continue
            if all(side.mat.lower().startswith("tools/") for side in s.sides):
                continue  # skybox, clip, trigger, nodraw puro: não é teto
            planes = []
            for side in s.sides:
                n, p = geom.outward(side)
                planes.append((n.x, n.y, n.z, n.dot(p)))
            i = len(self.brushes)
            self.brushes.append((planes, (blo, bhi)))
            for cx in range(int(math.floor(blo.x / CELL)), int(math.floor(bhi.x / CELL)) + 1):
                for cy in range(int(math.floor(blo.y / CELL)), int(math.floor(bhi.y / CELL)) + 1):
                    self.buckets.setdefault((cx, cy), []).append(i)

    def up(self, x: float, y: float, z_floor: float, z_limit: float) -> float | None:
        """Z da face de baixo do primeiro brush sólido acima de z_floor; None se não houver."""
        best: float | None = None
        for i in self.buckets.get((int(math.floor(x / CELL)), int(math.floor(y / CELL))), ()):
            planes, (blo, bhi) = self.brushes[i]
            if not (blo.x - 0.01 <= x <= bhi.x + 0.01 and blo.y - 0.01 <= y <= bhi.y + 0.01):
                continue
            z_enter, z_exit = -math.inf, math.inf
            for nx, ny, nz, d in planes:
                # dentro do plano: nx*x + ny*y + nz*z <= d
                rest = d - nx * x - ny * y
                if abs(nz) < 1e-9:
                    if rest < -1e-4:
                        break  # fora de uma face vertical: o raio não passa por este brush
                    continue
                zp = rest / nz
                if nz < 0:            # face virada pra baixo: entra por ela subindo
                    z_enter = max(z_enter, zp)
                else:                 # face virada pra cima: sai por ela
                    z_exit = min(z_exit, zp)
            else:
                if z_exit <= z_enter + 1e-4:
                    continue          # sólido degenerado pro raio
                if z_enter <= z_floor + 0.01:
                    continue          # raio nasce dentro do brush (embaixo de algo): não é teto deste ponto
                if z_enter > z_limit:
                    continue          # teto acima do alcance da busca
                if best is None or z_enter < best:
                    best = z_enter
        return best


def _grid(lo: Vec, hi: Vec, spacing: float) -> list[Vec]:
    """Células centradas cobrindo o retângulo: max(1, ceil(L/S)) por eixo (mais área = mais pontos)."""
    nx = max(1, math.ceil((hi.x - lo.x) / spacing - 1e-9))
    ny = max(1, math.ceil((hi.y - lo.y) / spacing - 1e-9))
    return [Vec(lo.x + (i + 0.5) * (hi.x - lo.x) / nx,
                lo.y + (j + 0.5) * (hi.y - lo.y) / ny, lo.z)
            for j in range(ny) for i in range(nx)]


def _brightness(start, h: float) -> tuple[str, int]:
    """(cor, força total). `brightness` no marcador manda (R G B I ou só I); senão, auto por h."""
    color = start.get("color", DEFAULTS["color"]).strip()
    custom = start.get("brightness", DEFAULTS["brightness"]).strip()
    if custom:
        parts = custom.split()
        if len(parts) == 4:
            return " ".join(parts[:3]), int(float(parts[3]))
        if len(parts) == 1:
            return color, int(float(parts[0]))
    return color, max(I_MIN, min(I_MAX, round(E_ALVO * h * h)))


@register("ht_roomlight", late=True)
def generate(vmf: VMF, group: Group) -> Result:
    res = Result()
    start, end = group.by_role("start"), group.by_role("end")
    if start is None or end is None:
        res.warnings.append(f"{group.name}: precisa de ht_roomlight e ht_roomlight_end (cantos opostos no chão)")
        return res
    a, b = origin(start), origin(end)
    lo, hi = Vec(min(a.x, b.x), min(a.y, b.y), a.z), Vec(max(a.x, b.x), max(a.y, b.y), a.z)
    if hi.x - lo.x <= 0 or hi.y - lo.y <= 0:
        res.warnings.append(f"{group.name}: área degenerada")
        return res
    spacing = max(16.0, _f(start, "spacing"))
    pts = _grid(lo, hi, spacing)
    max_count = int(_f(start, "max_count"))
    if len(pts) > max_count:
        total = len(pts)
        pts = pts[:max_count]
        res.warnings.append(f"{group.name}: a área geraria {total} pontos; truncado para {max_count}. "
                            "Aumente o spacing ou o max_count")

    height, height_max = _f(start, "height"), _f(start, "height_max")
    ceilings = Ceilings(vmf, (lo.x, lo.y), (hi.x, hi.y))
    with_prop = start.get("with_prop", DEFAULTS["with_prop"]) == "1"
    model = (start.get("model") or DEFAULTS["model"]).replace("\\", "/")
    yaw = _f(start, "yaw")
    prop_z, light_z = _f(start, "prop_z"), _f(start, "light_z")

    sem_teto = 0
    for i, p in enumerate(pts):
        z_teto = ceilings.up(p.x, p.y, p.z, p.z + height_max)
        if z_teto is None:
            sem_teto += 1
            z_teto = p.z + height
        base = Vec(p.x, p.y, z_teto)
        h = max(H_MIN, z_teto - p.z)
        color, total = _brightness(start, h)
        ispot = round(total * SPOT_SHARE)
        ifill = total - ispot
        dist = str(max(128, min(2048, round(3 * h))))
        cone = _f(start, "cone")
        if cone <= 0:
            cone = max(CONE_MIN, min(CONE_MAX, math.degrees(math.atan(0.75 * spacing / h))))
        inner = round(cone * 0.6, 1)
        lpos = base + Vec(0, 0, light_z)
        res.ents.append(vmf.create_ent(
            "light_spot", origin=lpos, targetname=f"{group.name}_l{i}",
            _light=f"{color} {ispot}", pitch="-90", angles=f"0 {yaw:.3f} 0",
            _cone=f"{cone:.1f}", _inner_cone=f"{inner:.1f}", _exponent="1",
            _quadratic_attn="1", _distance=dist,
        ))
        res.ents.append(vmf.create_ent(
            "light", origin=lpos, targetname=f"{group.name}_l{i}",
            _light=f"{color} {ifill}", _quadratic_attn="1", _distance=dist,
        ))
        if with_prop:
            res.ents.append(vmf.create_ent(
                "prop_static", origin=base + Vec(0, 0, prop_z), angles=f"0 {yaw:.3f} 0",
                model=model, solid="6",
            ))
    if sem_teto:
        res.warnings.append(f"{group.name}: {sem_teto} de {len(pts)} ponto(s) sem teto no raio "
                            f"(até {height_max:g}u): luz a {height:g}u do piso; confira a área")
    return res
