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
    """Fecha límite de un expediente: la capturada a mano, la de las bases, la del portal o la de la búsqueda."""
    return _limite(op)[0]


def aviso_hora(op) -> str | None:
    """Por qué la hora de `limite_de` puede no ser el límite real. None si no hay duda."""
    return _limite(op)[1]


def _limite(op) -> tuple[datetime | None, str | None]:
    """CFE publica la hora de apertura; las ofertas suelen cerrar antes, a la hora que dicen las bases.

    La de las bases solo se usa si es del mismo día y no es posterior: si CFE movió la fecha, manda el portal.
    El visor aplica la misma regla (ExpedienteService.java).
    """
    if manual := fecha_apertura(json.loads(op["manual"] or "{}").get("fecha_limite")):
        return manual, None
    busqueda = json.loads(op["metadatos"] or "{}").get("busqueda") or {}
    portal = fecha_apertura(op["fecha_limite"]) or fecha_apertura(busqueda.get(CAMPO_APERTURA))
    if op["portal"] != "cfe" or portal is None:
        return portal, None
    bases = fecha_apertura(op["limite_bases"])
    if bases is None:
        return portal, "Es la hora de apertura: las ofertas pueden cerrar antes. Busca la hora límite en las bases."
    if bases.date() != portal.date() or bases > portal:
        return portal, f"El portal y las bases no coinciden (las bases dicen {bases:%d/%m/%Y %H:%M}). Confirma la fecha en el portal."
    return bases, None
