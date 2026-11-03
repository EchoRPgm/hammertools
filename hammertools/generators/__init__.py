"""Registro de geradores: classname do marcador -> função generate(vmf, group) -> Result."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable

from srctools import VMF
from srctools.vmf import Entity, Solid

from hammertools.core.vmf import Group


@dataclass
class Result:
    solids: list[Solid] = field(default_factory=list)
    ents: list[Entity] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    detail: bool = True  # solids viram um func_detail por grupo (não cortam visibilidade); o marcador pode forçar com detail=0/1


Generator = Callable[[VMF, Group], Result]
REGISTRY: dict[str, Generator] = {}
SINGLE: set[str] = set()  # geradores de marcador único (sem *_end)
LATE: set[str] = set()  # rodam depois dos outros (ht_foliage apoia no terreno/escadas já gerados)


def register(classname: str, single: bool = False, late: bool = False):
    def deco(fn: Generator) -> Generator:
        REGISTRY[classname] = fn
        if single:
            SINGLE.add(classname)
        if late:
            LATE.add(classname)
        return fn
    return deco


def ordered(groups) -> list:
    """Grupos na ordem de execução: os LATE por último, o resto na ordem do VMF."""
    return sorted(groups, key=lambda g: g.classname in LATE)


from hammertools.generators import arch, cubemaps, door, elevator, fence, foliage, ladder, lights, pipe, railing, roomlight, rope, spawnroom, stairs, stairs_curve, terrain, zone  # noqa: E402,F401  (registram ht_*)
