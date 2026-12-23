"""Conectores por portal. Para agregar uno: crear un módulo con una subclase de Conector
decorada con @registrar y añadirlo a la lista de abajo."""
from .base import Conector, DocEsperado, Referencia, Resultado, crear, disponibles, registrar

_INCLUIDOS = ("comprasmx", "cfe", "generico")
_cargados = False


def cargar_incluidos() -> None:
    global _cargados
    if _cargados:
        return
    import importlib

    for nombre in _INCLUIDOS:
        importlib.import_module(f"{__name__}.{nombre}")
    _cargados = True


__all__ = ["Conector", "DocEsperado", "Referencia", "Resultado", "crear", "disponibles", "registrar",
           "cargar_incluidos"]
