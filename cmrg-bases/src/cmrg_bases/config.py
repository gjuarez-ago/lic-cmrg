"""Carga y valida la configuración (settings.yaml, portales/*.yaml, clasificacion.yaml)."""
from __future__ import annotations

import fnmatch
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import yaml

from .guardia import cargar_proteccion
from .errores import ErrorConfiguracion

CONFIG_DEFAULT = Path(__file__).resolve().parents[2] / "config" / "settings.yaml"


CON_BUSQUEDA = ("comprasmx", "cfe")  # conectores que el autopiloto sabe buscar solo


@dataclass(frozen=True)
class Reintentos:
    maximo: int = 3
    espera_base_s: float = 60
    espera_max_s: float = 1800


@dataclass(frozen=True)
class LimitesArchivo:
    bytes_max_archivo: int = 500 * 1024**2
    zip_bytes_max_descomprimido: int = 1024**3
    zip_max_miembros: int = 2000
    zip_ratio_max: float = 200
    zip_profundidad_max: int = 2
    tipos_permitidos: frozenset[str] = frozenset(
        "pdf zip docx xlsx pptx doc xls ppt rar 7z png jpg txt csv xml dwg".split()
    )


@dataclass(frozen=True)
class Vistas:
    modo: str = "enlaces"
    plantilla: str = "{unidad}/{estado}/{especialidad}/{portal}/{numero}"
    subcarpeta: str = "tipo_documento"


@dataclass(frozen=True)
class Portal:
    codigo: str
    nombre: str
    conector: str
    habilitado: bool
    url_base: str
    hosts_permitidos: tuple[str, ...]
    navegador_visible: bool
    concurrencia: int
    pausa_s: float
    timeout_navegacion_s: float
    timeout_descarga_s: float
    espera_operador_s: float
    estado: str | None = None
    sigilo: bool = False
    pausa_max_s: float | None = None  # con valor: cada pausa se sortea entre pausa_s y pausa_max_s
    sesion_guardada: bool = False  # reutiliza la sesión iniciada a mano con `cmrg-bases iniciar-sesion`
    proteccion: Any = None  # guardia.Proteccion: límite diario, horario y freno por fallos
    extra: dict[str, Any] = field(default_factory=dict)

    def url_permitida(self, url: str) -> bool:
        """Solo hosts declarados (admite comodín *.dominio) y HTTPS, salvo que el portal
        declare permitir_http: true (algunos sitios estatales no tienen HTTPS)."""
        try:
            p = urlparse(url)
        except ValueError:
            return False
        host = (p.hostname or "").lower()
        esquemas = ("https", "http") if self.extra.get("permitir_http") else ("https",)
        if p.scheme not in esquemas or not host:
            return False
        return any(fnmatch.fnmatch(host, patron.lower()) for patron in self.hosts_permitidos)


@dataclass(frozen=True)
class Settings:
    base: Path
    datos: Path
    concurrencia_global: int
    reintentos: Reintentos
    archivos: LimitesArchivo
    vistas: Vistas
    portales: dict[str, Portal]
    clasificacion: dict[str, Any]

    @property
    def db_path(self) -> Path:
        return self.datos / "cmrg_bases.db"

    def ruta_sesion(self, codigo_portal: str) -> Path:
        """Sesión guardada del portal (cookies/tokens, nunca contraseñas). Fuera de OneDrive."""
        return self.datos / "sesiones" / f"{codigo_portal}.json"

    def portal(self, codigo: str) -> Portal:
        try:
            return self.portales[codigo]
        except KeyError:
            raise ErrorConfiguracion(
                f"Portal desconocido: {codigo!r}. Disponibles: {', '.join(sorted(self.portales))}"
            ) from None


def _leer_yaml(path: Path) -> dict[str, Any]:
    try:
        with path.open(encoding="utf-8") as f:
            data = yaml.safe_load(f) or {}
    except FileNotFoundError:
        raise ErrorConfiguracion(f"No existe el archivo de configuración: {path}") from None
    except yaml.YAMLError as e:
        raise ErrorConfiguracion(f"YAML inválido en {path}: {e}") from None
    if not isinstance(data, dict):
        raise ErrorConfiguracion(f"{path} debe contener un mapa YAML.")
    return data


def _positivo(valor: Any, nombre: str, origen: Path) -> float:
    try:
        v = float(valor)
    except (TypeError, ValueError):
        raise ErrorConfiguracion(f"{origen}: {nombre} debe ser numérico.") from None
    if v <= 0:
        raise ErrorConfiguracion(f"{origen}: {nombre} debe ser mayor que cero.")
    return v


_CAMPOS_PORTAL = {
    "codigo", "nombre", "conector", "habilitado", "url_base", "hosts_permitidos", "navegador",
    "concurrencia", "pausa_s", "pausa_max_s", "timeout_navegacion_s", "timeout_descarga_s", "espera_operador_s",
    "estado", "sigilo", "sesion_guardada", "proteccion",
}


def _booleano(v: Any, nombre: str, origen: Path) -> bool:
    if isinstance(v, bool):
        return v
    raise ErrorConfiguracion(f"{origen}: {nombre} debe ser true o false.")


def _cargar_portal(path: Path) -> Portal:
    d = _leer_yaml(path)
    for req in ("codigo", "conector", "url_base", "hosts_permitidos"):
        if not d.get(req):
            raise ErrorConfiguracion(f"{path}: falta '{req}'.")
    navegador = str(d.get("navegador", "oculto")).lower()
    if navegador not in ("visible", "oculto"):
        raise ErrorConfiguracion(f"{path}: navegador debe ser 'visible' u 'oculto'.")
    portal = Portal(
        codigo=str(d["codigo"]).lower(),
        nombre=str(d.get("nombre", d["codigo"])),
        conector=str(d["conector"]).lower(),
        habilitado=bool(d.get("habilitado", True)),
        url_base=str(d["url_base"]),
        hosts_permitidos=tuple(str(h) for h in d["hosts_permitidos"]),
        navegador_visible=navegador == "visible",
        concurrencia=int(_positivo(d.get("concurrencia", 1), "concurrencia", path)),
        pausa_s=float(d.get("pausa_s", 2)),
        timeout_navegacion_s=_positivo(d.get("timeout_navegacion_s", 45), "timeout_navegacion_s", path),
        timeout_descarga_s=_positivo(d.get("timeout_descarga_s", 120), "timeout_descarga_s", path),
        espera_operador_s=_positivo(d.get("espera_operador_s", 180), "espera_operador_s", path),
        estado=(str(d["estado"]).upper() if d.get("estado") else None),
        sigilo=_booleano(d.get("sigilo", False), "sigilo", path),
        sesion_guardada=_booleano(d.get("sesion_guardada", False), "sesion_guardada", path),
        proteccion=cargar_proteccion(d.get("proteccion"), path),
        pausa_max_s=(float(d["pausa_max_s"]) if d.get("pausa_max_s") is not None else None),
        extra={k: v for k, v in d.items() if k not in _CAMPOS_PORTAL},
    )
    if portal.pausa_s < 0:
        raise ErrorConfiguracion(f"{path}: pausa_s no puede ser negativa.")
    if portal.pausa_max_s is not None and portal.pausa_max_s < portal.pausa_s:
        raise ErrorConfiguracion(f"{path}: pausa_max_s no puede ser menor que pausa_s.")
    if not portal.url_permitida(portal.url_base):
        raise ErrorConfiguracion(f"{path}: url_base debe ser HTTPS y estar en hosts_permitidos.")
    return portal


def cargar(path: Path | str | None = None) -> Settings:
    path = Path(path or os.environ.get("CMRG_BASES_CONFIG") or CONFIG_DEFAULT).resolve()
    d = _leer_yaml(path)
    base = path.parent

    def ruta(valor: str) -> Path:
        p = Path(os.path.expandvars(os.path.expanduser(valor)))
        return p if p.is_absolute() else (base / p).resolve()

    datos = ruta(os.environ.get("CMRG_BASES_DATOS") or d.get("datos", "datos"))
    r = d.get("reintentos", {}) or {}
    a = d.get("archivos", {}) or {}
    v = d.get("vistas", {}) or {}

    vistas = Vistas(
        modo=str(v.get("modo", "enlaces")),
        plantilla=str(v.get("plantilla", Vistas.plantilla)),
        subcarpeta=str(v.get("subcarpeta", "tipo_documento")),
    )
    if vistas.modo not in ("enlaces", "copias", "ninguna"):
        raise ErrorConfiguracion("vistas.modo debe ser enlaces, copias o ninguna.")
    if vistas.subcarpeta not in ("tipo_documento", "grupo", "ninguna"):
        raise ErrorConfiguracion("vistas.subcarpeta debe ser tipo_documento, grupo o ninguna.")

    portales: dict[str, Portal] = {}
    pdir = ruta(d.get("portales_dir", "portales"))
    for f in sorted(pdir.glob("*.yaml")):
        p = _cargar_portal(f)
        if p.codigo in portales:
            raise ErrorConfiguracion(f"Código de portal repetido: {p.codigo} ({f})")
        portales[p.codigo] = p

    clasificacion = _leer_yaml(ruta(d.get("clasificacion", "clasificacion.yaml")))

    return Settings(
        base=base,
        datos=datos,
        concurrencia_global=int(_positivo(d.get("concurrencia_global", 4), "concurrencia_global", path)),
        reintentos=Reintentos(
            maximo=int(_positivo(r.get("maximo", 3), "reintentos.maximo", path)),
            espera_base_s=_positivo(r.get("espera_base_s", 60), "reintentos.espera_base_s", path),
            espera_max_s=_positivo(r.get("espera_max_s", 1800), "reintentos.espera_max_s", path),
        ),
        archivos=LimitesArchivo(
            bytes_max_archivo=int(a.get("bytes_max_archivo", LimitesArchivo.bytes_max_archivo)),
            zip_bytes_max_descomprimido=int(
                a.get("zip_bytes_max_descomprimido", LimitesArchivo.zip_bytes_max_descomprimido)
            ),
            zip_max_miembros=int(a.get("zip_max_miembros", LimitesArchivo.zip_max_miembros)),
            zip_ratio_max=float(a.get("zip_ratio_max", LimitesArchivo.zip_ratio_max)),
            zip_profundidad_max=int(a.get("zip_profundidad_max", LimitesArchivo.zip_profundidad_max)),
            tipos_permitidos=frozenset(
                str(t).lower() for t in a.get("tipos_permitidos", LimitesArchivo.tipos_permitidos)
            ),
        ),
        vistas=vistas,
        portales=portales,
        clasificacion=clasificacion,
    )
