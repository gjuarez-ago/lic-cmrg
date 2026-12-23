"""Bitácora: consola legible + archivo JSON por línea (rotativo) para análisis."""
from __future__ import annotations

import json
import logging
import logging.handlers
from datetime import datetime, timezone
from pathlib import Path


class _FormatoJSON(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        datos = {
            "ts": datetime.fromtimestamp(record.created, timezone.utc).isoformat(timespec="milliseconds"),
            "nivel": record.levelname,
            "origen": record.name,
            "mensaje": record.getMessage(),
        }
        if record.exc_info:
            datos["excepcion"] = self.formatException(record.exc_info)
        return json.dumps(datos, ensure_ascii=False)


def configurar(datos: Path | None, verboso: bool = False) -> None:
    raiz = logging.getLogger("cmrg_bases")
    raiz.setLevel(logging.DEBUG)
    raiz.handlers.clear()
    consola = logging.StreamHandler()
    consola.setLevel(logging.DEBUG if verboso else logging.INFO)
    consola.setFormatter(logging.Formatter("%(asctime)s %(levelname)-7s %(message)s", "%H:%M:%S"))
    raiz.addHandler(consola)
    if datos is not None:
        carpeta = Path(datos) / "logs"
        carpeta.mkdir(parents=True, exist_ok=True)
        archivo = logging.handlers.RotatingFileHandler(
            carpeta / "cmrg_bases.jsonl", maxBytes=10 * 1024**2, backupCount=5, encoding="utf-8"
        )
        archivo.setLevel(logging.DEBUG)
        archivo.setFormatter(_FormatoJSON())
        raiz.addHandler(archivo)
