"""Fechas límite, como las escribe cada portal."""
from __future__ import annotations

import json
from datetime import datetime

from .guardia import CDMX

CAMPO_APERTURA = "Fecha de presentación y apertura de proposiciones"


def fecha_apertura(texto: str | None) -> datetime | None:
    texto = (texto or "").strip().removesuffix("hrs").strip()  # CFE escribe "23/12/2026 10:00 hrs"
    for formato in ("%d/%m/%Y %H:%M", "%d/%m/%Y"):
        try:
            d = datetime.strptime(texto, formato)
        except ValueError:
            continue
        if formato == "%d/%m/%Y":
            d = d.replace(hour=23, minute=59)  # sin hora: vale todo el día
        return d.replace(tzinfo=CDMX)
    return None


def limite_de(op) -> datetime | None:
    """Fecha límite de un expediente: la capturada a mano, la del portal o la de la búsqueda."""
    busqueda = json.loads(op["metadatos"] or "{}").get("busqueda") or {}
    return (fecha_apertura(json.loads(op["manual"] or "{}").get("fecha_limite")) or fecha_apertura(op["fecha_limite"])
            or fecha_apertura(busqueda.get(CAMPO_APERTURA)))
