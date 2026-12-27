"""Clasificación por reglas configurables (clasificacion.yaml). Sin IA: determinista y
reproducible. Lo que no se puede deducir queda como SIN_* para revisión, no se inventa.

Precedencia para cada campo: capturado por una persona > dato del portal > valor por
defecto del portal > detección en texto libre.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Any


def normalizar(texto: str | None) -> str:
    if not texto:
        return ""
    sin_acentos = "".join(
        c for c in unicodedata.normalize("NFKD", str(texto)) if not unicodedata.combining(c)
    )
    return re.sub(r"\s+", " ", sin_acentos.lower()).strip()


@lru_cache(maxsize=4096)
def _patron(palabra: str) -> re.Pattern:
    # Coincidencia al inicio de palabra: "electric" encuentra "eléctrica", "obra" no
    # encuentra "maniobra".
    return re.compile(r"(?<![a-z0-9])" + re.escape(normalizar(palabra)))


def _coincide(texto_norm: str, palabra: str) -> bool:
    return bool(_patron(palabra).search(texto_norm))


@dataclass
class Clasificacion:
    estado: str | None
    unidad: str
    especialidad: str
    especialidades_detectadas: dict[str, int] = field(default_factory=dict)
    origen: dict[str, str] = field(default_factory=dict)


class Clasificador:
    def __init__(self, cfg: dict[str, Any]):
        self.cfg = cfg or {}
        self.estados: dict[str, list[str]] = {
            str(k).upper(): [normalizar(x) for x in (v or [])] for k, v in (self.cfg.get("estados") or {}).items()
        }
        # Nombres más largos primero: "baja california sur" antes que "baja california".
        self._nombres_estado = sorted(
            ((nombre, clave) for clave, nombres in self.estados.items() for nombre in nombres),
            key=lambda x: -len(x[0]),
        )
        self.unidades: dict[str, dict] = self.cfg.get("unidades") or {}
        self.especialidades: dict[str, list[str]] = self.cfg.get("especialidades") or {}
        self.tipos_documento: dict[str, list[str]] = self.cfg.get("tipos_documento") or {}

    # ------------------------------------------------------------------ estados
    def estado_de(self, valor: str | None) -> str | None:
        """Interpreta un valor que debería ser un estado (clave o nombre)."""
        if not valor:
            return None
        v = normalizar(valor)
        if v.upper() in self.estados:
            return v.upper()
        return self.detectar_estado(v)

    def detectar_estado(self, texto: str | None) -> str | None:
        t = normalizar(texto)
        if not t:
            return None
        for nombre, clave in self._nombres_estado:
            if re.search(r"(?<![a-z])" + re.escape(nombre) + r"(?![a-z])", t):
                return clave
        return None

    # ------------------------------------------------------------------ unidad
    def unidades_activas(self) -> list[str]:
        return [u for u, r in self.unidades.items() if (r or {}).get("activa", True)]

    def unidad_de(self, estado: str | None, municipio: str | None) -> str:
        """Unidad que cubre el estado/municipio. Una unidad con activa: false no cubre nada:
        sus estados quedan FUERA_DE_COBERTURA hasta reactivarla (y correr reclasificar)."""
        if not estado:
            return "SIN_ESTADO"
        for unidad, regla in self.unidades.items():
            if not (regla or {}).get("activa", True):
                continue
            estados = [str(e).upper() for e in (regla or {}).get("estados", [])]
            if estado not in estados:
                continue
            municipios = ((regla or {}).get("municipios") or {})
            if estado in municipios:
                permitidos = [normalizar(m) for m in (municipios[estado] or [])]
                if not permitidos:
                    return "REVISAR_COBERTURA"
                if not municipio:
                    return "REVISAR_COBERTURA"
                return unidad if normalizar(municipio) in permitidos else "FUERA_DE_COBERTURA"
            return unidad
        return "FUERA_DE_COBERTURA"

    # ------------------------------------------------------------------ especialidad
    def especialidad_de(self, texto: str) -> tuple[str, dict[str, int]]:
        t = normalizar(texto)
        conteo: dict[str, int] = {}
        for esp, palabras in self.especialidades.items():
            n = sum(1 for p in (palabras or []) if _coincide(t, p))
            if n:
                conteo[esp] = n
        if not conteo:
            return "SIN_ESPECIALIDAD", {}
        mejor = max(conteo.values())
        # Empate: gana la primera en el orden del archivo de configuración.
        ganadora = next(e for e in self.especialidades if conteo.get(e) == mejor)
        return ganadora, conteo

    # ------------------------------------------------------------------ documento
    def tipo_documento(self, nombre: str | None, descripcion: str | None = None) -> str:
        # Separa palabras pegadas: "PDFActa_339808" -> "PDF Acta_339808".
        crudo = re.sub(r"(?<=[a-z])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])", " ", f"{nombre or ''} {descripcion or ''}")
        t = normalizar(crudo)
        for tipo, palabras in self.tipos_documento.items():
            for p in palabras or []:
                p_norm = normalizar(p)
                if p_norm.startswith("."):
                    if normalizar(nombre).endswith(p_norm):
                        return tipo
                elif _coincide(t, p_norm):
                    return tipo
        return "OTRO"

    # ------------------------------------------------------------------ oportunidad
    def clasificar(self, *, titulo: str | None, dependencia: str | None, estado_portal: str | None,
                   municipio: str | None, estado_defecto: str | None, manual: dict[str, Any],
                   texto_extra: str = "") -> Clasificacion:
        origen: dict[str, str] = {}

        estado = None
        if manual.get("estado"):
            estado, origen["estado"] = self.estado_de(manual["estado"]), "manual"
        if not estado and estado_portal:
            estado, origen["estado"] = self.estado_de(estado_portal), "portal"
        if not estado and estado_defecto:
            estado, origen["estado"] = estado_defecto.upper(), "config_portal"
        if not estado:
            estado = self.detectar_estado(" ".join(x for x in (titulo, dependencia, texto_extra) if x))
            if estado:
                origen["estado"] = "texto"

        municipio = manual.get("municipio") or municipio
        if manual.get("unidad"):
            unidad, origen["unidad"] = str(manual["unidad"]).upper(), "manual"
        else:
            unidad, origen["unidad"] = self.unidad_de(estado, municipio), "reglas"

        detectadas: dict[str, int] = {}
        if manual.get("especialidad"):
            especialidad, origen["especialidad"] = str(manual["especialidad"]).upper(), "manual"
        else:
            especialidad, detectadas = self.especialidad_de(" ".join(x for x in (titulo, texto_extra) if x))
            origen["especialidad"] = "palabras_clave"

        return Clasificacion(estado, unidad, especialidad, detectadas, origen)


def estados_cobertura(clasificador) -> list[str]:
    return [str(e).upper() for u in clasificador.unidades_activas()
            for e in (clasificador.unidades[u] or {}).get("estados", [])]
