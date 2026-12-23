"""Interfaz común de conectores. Un conector sabe navegar un portal; NO escribe en la
base, NO califica oportunidades, NO presenta propuestas ni guarda credenciales. Todo lo
que persiste pasa por la Sesion que le entrega el motor."""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, ClassVar

from ..config import Portal

if TYPE_CHECKING:
    from ..sesion import Sesion


@dataclass
class Referencia:
    """Qué expediente procesar."""

    portal: str
    numero: str
    url: str | None = None


@dataclass
class DocEsperado:
    """Un documento tal como el portal lo lista (antes de descargarlo)."""

    grupo: str
    nombre: str
    fecha: str | None = None
    descripcion: str | None = None
    url: str | None = None
    ref: Any = field(default=None, repr=False, compare=False)  # p. ej. el Locator del enlace

    def clave(self) -> tuple[str, str, str]:
        return (self.grupo, self.nombre, self.fecha or "")


@dataclass
class Resultado:
    """Lo que el conector observó y obtuvo en esta ejecución.

    esperados: archivos que el portal anuncia (None si el portal no da un conteo fiable).
    obtenidos: archivos verificados en el almacén (incluye los que ya se tenían).
    inventario: lista observada, para la huella de cambios.
    """

    esperados: int | None
    obtenidos: int
    metadatos: dict[str, Any] = field(default_factory=dict)
    inventario: list[DocEsperado] = field(default_factory=list)
    sin_cambios: bool = False
    notas: list[str] = field(default_factory=list)


class Conector(ABC):
    nombre_conector: ClassVar[str]
    requiere_navegador: ClassVar[bool] = True

    def __init__(self, portal: Portal):
        self.portal = portal

    @abstractmethod
    async def descargar(self, ref: Referencia, sesion: "Sesion") -> Resultado:
        """Abre el expediente, levanta su inventario y descarga lo que falte."""

    async def buscar(self, criterios: dict[str, Any], sesion: "Sesion") -> list[Referencia]:
        """Descubrimiento de procedimientos nuevos (siguiente fase)."""
        raise NotImplementedError(f"El conector {self.nombre_conector} aún no implementa búsqueda.")


_REGISTRO: dict[str, type[Conector]] = {}


def registrar(cls: type[Conector]) -> type[Conector]:
    _REGISTRO[cls.nombre_conector] = cls
    return cls


def crear(portal: Portal) -> Conector:
    from . import cargar_incluidos  # noqa: F401 - asegura el registro de los conectores

    cargar_incluidos()
    try:
        return _REGISTRO[portal.conector](portal)
    except KeyError:
        from ..errores import ErrorConfiguracion

        raise ErrorConfiguracion(
            f"El portal {portal.codigo} usa el conector '{portal.conector}', que no existe. "
            f"Disponibles: {', '.join(sorted(_REGISTRO))}"
        ) from None


def disponibles() -> list[str]:
    from . import cargar_incluidos

    cargar_incluidos()
    return sorted(_REGISTRO)
