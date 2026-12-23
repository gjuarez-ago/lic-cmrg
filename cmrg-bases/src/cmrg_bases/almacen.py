"""Almacén de archivos direccionado por contenido (SHA-256).

datos/
  blobs/ab/abcdef….pdf   cada contenido una sola vez, sin importar cuántos expedientes lo usen
  cuarentena/            descargas en curso; nada aquí se considera válido
  manifiestos/           un JSON por ejecución, para auditoría
  vistas/                carpetas organizadas (generadas, se pueden borrar y regenerar)
"""
from __future__ import annotations

import os
import shutil
import uuid
from pathlib import Path

from .validacion import InfoArchivo


class Almacen:
    def __init__(self, datos: Path):
        self.datos = Path(datos)
        self.blobs = self.datos / "blobs"
        self.cuarentena = self.datos / "cuarentena"
        self.manifiestos = self.datos / "manifiestos"
        self.vistas = self.datos / "vistas"
        for d in (self.blobs, self.cuarentena, self.manifiestos):
            d.mkdir(parents=True, exist_ok=True)

    def nuevo_temporal(self, sufijo: str = ".part") -> Path:
        return self.cuarentena / f"{uuid.uuid4().hex}{sufijo}"

    def ruta_blob(self, sha256: str, tipo: str) -> Path:
        return self.blobs / sha256[:2] / f"{sha256}.{tipo}"

    def guardar_blob(self, temporal: Path, info: InfoArchivo) -> tuple[Path, bool]:
        """Mueve el temporal al almacén. Si el contenido ya existía, descarta el temporal.
        Devuelve (ruta, es_nuevo)."""
        destino = self.ruta_blob(info.sha256, info.tipo)
        if destino.exists() and destino.stat().st_size == info.bytes:
            temporal.unlink(missing_ok=True)
            return destino, False
        destino.parent.mkdir(parents=True, exist_ok=True)
        try:
            os.replace(temporal, destino)
        except OSError:
            # Distinto volumen: copiar y luego borrar.
            shutil.copy2(temporal, destino)
            temporal.unlink(missing_ok=True)
        # No se marca como solo lectura: las vistas usan hardlinks y en Windows el
        # atributo se comparte, lo que impediría regenerarlas. La integridad se
        # comprueba con el SHA-256 (comando verificar).
        return destino, True

    def limpiar_cuarentena(self) -> int:
        """Borra temporales huérfanos (de ejecuciones interrumpidas)."""
        n = 0
        for f in self.cuarentena.glob("*"):
            if f.is_file():
                try:
                    f.unlink()
                    n += 1
                except OSError:
                    pass
        return n

    def espacio_libre(self) -> int:
        return shutil.disk_usage(self.datos).free
