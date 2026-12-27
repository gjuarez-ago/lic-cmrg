"""Búsquedas guardadas: qué licitaciones le interesan a CMRG y cuáles puede cumplir.

Cada criterio da PASA, FALLA o DUDA. Lo que las bases no dejan claro es DUDA, nunca PASA: la lectura
de requisitos es automática. Se revisan solo las vigentes que ya encontró el autopiloto.
"""
from __future__ import annotations

import json
import re
import sqlite3
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from .clasificacion import Clasificador, _coincide, estados_cobertura, normalizar
from .config import CON_BUSQUEDA, Settings
from .db import BaseDatos, ahora
from .errores import ErrorConfiguracion
from .fechas import aviso_hora, limite_de
from .guardia import CDMX

PASA, DUDA, FALLA = "PASA", "DUDA", "FALLA"
CUMPLE, POR_CONFIRMAR, NO_CUMPLE = "CUMPLE", "POR_CONFIRMAR", "NO_CUMPLE"

LISTAS = ("palabras", "excluir", "estados", "portales", "especialidades")
NUMEROS = ("dias_minimos", "capital_maximo", "experiencia_maxima_anios", "contratos_maximos", "precio_minimo", "precio_maximo")
SI_NO = ("sin_repse", "con_anticipo")


@dataclass
class Resultado:
    op: dict
    limite: datetime | None
    veredicto: str
    reglas: list[tuple[str, str, str]] = field(default_factory=list)  # (criterio, resultado, motivo)

    @property
    def dudas(self) -> list[str]:
        return [f"{c}: {m}" for c, r, m in self.reglas if r == DUDA]

    @property
    def fallas(self) -> list[str]:
        return [f"{c}: {m}" for c, r, m in self.reglas if r == FALLA]


# ---------------------------------------------------------------------- criterios
def validar(settings: Settings, criterios: dict[str, Any]) -> dict[str, Any]:
    """Deja solo criterios con valor y rechaza lo que no se entiende, en vez de ignorarlo."""
    clas, limpio = Clasificador(settings.clasificacion), {}
    for k, v in criterios.items():
        if k not in (*LISTAS, *NUMEROS, *SI_NO):
            raise ErrorConfiguracion(f"No existe el criterio {k!r}.")
        if v is None or v == [] or v is False:
            continue
        if k in LISTAS:
            if not isinstance(v, list) or not all(isinstance(x, str) and normalizar(x) for x in v):
                raise ErrorConfiguracion(f"{k}: debe ser una lista de textos.")
            v = list(dict.fromkeys(x.strip() for x in v))
        elif k in NUMEROS and (isinstance(v, bool) or not isinstance(v, (int, float)) or not 0 <= v < 1e15):
            raise ErrorConfiguracion(f"{k}: debe ser un número, cero o más.")
        elif k in SI_NO and v is not True:
            raise ErrorConfiguracion(f"{k}: debe ser sí o no.")
        limpio[k] = v
    if "estados" in limpio:
        claves = [(x, clas.estado_de(x)) for x in limpio["estados"]]
        if malos := [x for x, c in claves if not c]:
            raise ErrorConfiguracion(f"Estado no reconocido: {', '.join(malos)}.")
        limpio["estados"] = list(dict.fromkeys(c for _, c in claves))
    if "portales" in limpio:
        limpio["portales"] = [settings.portal(x.lower()).codigo for x in limpio["portales"]]
    if "especialidades" in limpio:
        limpio["especialidades"] = [normalizar(x).upper().replace(" ", "_") for x in limpio["especialidades"]]
        if malos := [x for x in limpio["especialidades"] if x not in clas.especialidades]:
            raise ErrorConfiguracion(f"Especialidad no reconocida: {', '.join(malos)}. Hay: {', '.join(clas.especialidades)}.")
    if not limpio:
        raise ErrorConfiguracion("Falta al menos un criterio.")
    return limpio


def avisos(settings: Settings, criterios: dict[str, Any]) -> list[str]:
    """Lo que la búsqueda pide pero el autopiloto no trae."""
    cubiertos = estados_cobertura(Clasificador(settings.clasificacion))
    salida = []
    if fuera := [e for e in criterios.get("estados", []) if e not in cubiertos]:
        salida.append(f"El autopiloto no busca en {', '.join(fuera)}; hoy cubre {', '.join(cubiertos)}.")
    if fuera := [p for p in criterios.get("portales", []) if settings.portal(p).conector not in CON_BUSQUEDA]:
        salida.append(f"El autopiloto no busca solo en {', '.join(fuera)}.")
    return salida


def _pesos(valor: str | None) -> float | None:
    m = re.fullmatch(r"\$([\d,]+(?:\.\d+)?)", valor or "")
    return float(m[1].replace(",", "")) if m else None


def _anios(valor: str | None) -> float | None:
    m = re.fullmatch(r"([\d.]+) (año|mes)\w*", valor or "")
    return (float(m[1]) / (1 if m[2] == "año" else 12)) if m else None


def _entero(valor: str | None) -> float | None:
    m = re.match(r"(\d+) contrato", valor or "")
    return float(m[1]) if m else None


def evaluar(op: dict, requisitos: dict | None, c: dict[str, Any], momento: datetime) -> Resultado:
    reglas: list[tuple[str, str, str]] = []
    limite = limite_de(op)
    texto = normalizar(op["titulo"])

    def regla(nombre: str, resultado: str, motivo: str) -> None:
        reglas.append((nombre, resultado, motivo))

    if c.get("palabras"):
        halladas = [p for p in c["palabras"] if _coincide(texto, p)]
        regla("Palabras", PASA if halladas else FALLA if texto else DUDA,
              ", ".join(halladas) or ("el título no las menciona" if texto else "sin título"))
    if malas := [p for p in c.get("excluir", []) if _coincide(texto, p)]:
        regla("Excluir", FALLA, f"el título dice {', '.join(malas)}")
    for criterio, campo, nombre in (("estados", "estado", "Estado"), ("portales", "portal", "Portal"),
                                    ("especialidades", "especialidad", "Especialidad")):
        if criterio in c:
            valor = op[campo] if op[campo] != "SIN_ESPECIALIDAD" else None
            regla(nombre, DUDA if not valor else PASA if valor in c[criterio] else FALLA, valor or "no detectado")
    if "dias_minimos" in c:
        if limite is None:
            regla("Plazo", DUDA, "sin fecha límite")
        else:
            dias = (limite.astimezone(CDMX).date() - momento.astimezone(CDMX).date()).days
            regla("Plazo", PASA if dias >= c["dias_minimos"] else FALLA, f"quedan {dias} días")

    items = {i["clave"]: i for i in (requisitos or {}).get("items", [])}
    leidas = bool((requisitos or {}).get("hay_bases"))
    falta = "no se encontró en las bases" if leidas else "faltan leer las bases"

    def numero(nombre: str, clave: str, leer, minimo: float | None, maximo: float | None) -> None:
        valor = (items.get(clave) or {}).get("valor")
        n = leer(valor)
        if n is None:
            regla(nombre, DUDA, valor or falta)
        else:
            regla(nombre, PASA if (minimo is None or n >= minimo) and (maximo is None or n <= maximo) else FALLA, f"piden {valor}"
                  if clave != "precio_maximo" else valor)

    if "capital_maximo" in c:
        numero("Capital", "capital", _pesos, None, c["capital_maximo"])
    if "experiencia_maxima_anios" in c:
        numero("Experiencia", "experiencia", _anios, None, c["experiencia_maxima_anios"])
    if "contratos_maximos" in c:
        numero("Contratos", "contratos", _entero, None, c["contratos_maximos"])
    if "precio_minimo" in c or "precio_maximo" in c:
        numero("Precio máximo", "precio_maximo", _pesos, c.get("precio_minimo"), c.get("precio_maximo"))
    if c.get("sin_repse"):
        i = items.get("repse") or {}
        if i.get("valor") == "Lo piden":
            regla("REPSE", FALLA, "lo piden")
        elif i.get("valor") == "No aplica":
            regla("REPSE", PASA, "no aplica")
        else:
            regla("REPSE", DUDA, (i.get("valor") or "se menciona sin quedar claro") if i.get("encontrado") else falta)
    if c.get("con_anticipo"):
        valor = (items.get("anticipo") or {}).get("valor")
        regla("Anticipo", DUDA if not valor else FALLA if valor == "No dan" else PASA, valor or falta)

    resultados = {r for _, r, _ in reglas}
    return Resultado(op, limite, NO_CUMPLE if FALLA in resultados else POR_CONFIRMAR if DUDA in resultados else CUMPLE, reglas)


def buscar(settings: Settings, db: BaseDatos, criterios: dict[str, Any], momento: datetime | None = None) -> list[Resultado]:
    """Todas las vigentes evaluadas: primero las que cumplen, luego menos dudas y cierre más próximo."""
    momento = momento or datetime.now(timezone.utc)
    descartadas, salida = _descartadas(settings), []
    leidos = {f["oportunidad_id"]: f["datos"] for f in db.cx.execute("SELECT oportunidad_id, datos FROM requisitos")}
    for op in map(dict, db.oportunidades()):
        if (op["portal"], op["numero"]) in descartadas:
            continue
        r = evaluar(op, json.loads(leidos[op["id"]]) if op["id"] in leidos else None, criterios, momento)
        if r.limite and r.limite <= momento:
            continue
        crudo = json.loads(op["metadatos"] or "{}").get("busqueda") or {}
        if normalizar(crudo.get("Tipo de publicación")).startswith("invitacion"):
            r.reglas.append(("Participación", FALLA, "solo por invitación"))
            r.veredicto = NO_CUMPLE
        salida.append(r)
    orden = {CUMPLE: 0, POR_CONFIRMAR: 1, NO_CUMPLE: 2}
    return sorted(salida, key=lambda r: (orden[r.veredicto], len(r.dudas), r.limite is None, r.limite or momento, r.op["numero"]))


def _descartadas(settings: Settings) -> set[tuple[str, str]]:
    """Las que una persona ya cerró en el visor."""
    ruta = settings.datos / "visor_decisiones.db"
    if not ruta.exists():
        return set()
    cx = sqlite3.connect(f"{ruta.as_uri()}?mode=ro", uri=True, timeout=30)
    try:
        return {(p, n) for p, n in cx.execute(
            "SELECT portal, numero FROM decision WHERE estado IN ('NO_PARTICIPAMOS', 'PRESENTADA', 'GANADA', 'PERDIDA')")}
    finally:
        cx.close()


# ---------------------------------------------------------------------- búsquedas guardadas
def guardadas(db: BaseDatos, solo_activas: bool = False) -> list[dict]:
    return [{**dict(f), "criterios": json.loads(f["criterios"]), "activa": bool(f["activa"])} for f in db.cx.execute(
        f"SELECT * FROM busqueda {'WHERE activa = 1' if solo_activas else ''} ORDER BY nombre")]


def obtener(db: BaseDatos, nombre: str) -> dict:
    for b in guardadas(db):
        if normalizar(b["nombre"]) == normalizar(nombre):
            return b
    raise ErrorConfiguracion(f"No hay una búsqueda llamada {nombre!r}.")


def guardar(settings: Settings, db: BaseDatos, nombre: str, criterios: dict[str, Any], activa: bool = True) -> dict:
    """Crea la búsqueda o reemplaza los criterios de la que ya tiene ese nombre."""
    nombre = re.sub(r"\s+", " ", nombre).strip()
    if not 1 <= len(nombre) <= 80:
        raise ErrorConfiguracion("El nombre debe tener entre 1 y 80 letras.")
    texto = json.dumps(validar(settings, criterios), ensure_ascii=False)
    with db.transaccion():
        previa = next((b for b in guardadas(db) if normalizar(b["nombre"]) == normalizar(nombre)), None)
        if previa:
            db.cx.execute("UPDATE busqueda SET criterios = ?, activa = ?, actualizado = ? WHERE id = ?",
                          (texto, int(activa), ahora(), previa["id"]))
            if json.dumps(previa["criterios"], ensure_ascii=False) != texto:
                db.cx.execute("DELETE FROM busqueda_hallazgo WHERE busqueda_id = ?", (previa["id"],))
        else:
            db.cx.execute("INSERT INTO busqueda(nombre, criterios, activa, creado, actualizado) VALUES (?, ?, ?, ?, ?)",
                          (nombre, texto, int(activa), ahora(), ahora()))
    return obtener(db, nombre)


def borrar(db: BaseDatos, nombre: str) -> None:
    b = obtener(db, nombre)
    with db.transaccion():
        db.cx.execute("DELETE FROM busqueda_hallazgo WHERE busqueda_id = ?", (b["id"],))
        db.cx.execute("DELETE FROM busqueda WHERE id = ?", (b["id"],))


def renombrar(db: BaseDatos, nombre: str, nuevo: str) -> None:
    b = obtener(db, nombre)
    if any(x["id"] != b["id"] and normalizar(x["nombre"]) == normalizar(nuevo) for x in guardadas(db)):
        raise ErrorConfiguracion(f"Ya hay una búsqueda llamada {nuevo!r}.")
    db.cx.execute("UPDATE busqueda SET nombre = ? WHERE id = ?", (nuevo, b["id"]))


def resumida(r: Resultado) -> dict[str, Any]:
    d = {"id": r.op["id"], "numero": r.op["numero"], "titulo": r.op["titulo"], "portal": r.op["portal"],
         "estado": r.op["estado"], "dependencia": r.op["dependencia"],
         "cierra": f"{r.limite:%Y-%m-%d %H:%M}" if r.limite else None, "veredicto": r.veredicto}
    if aviso := aviso_hora(r.op):
        d["aviso_hora"] = aviso
    if r.dudas:
        d["por_confirmar"] = r.dudas
    if r.fallas:
        d["no_cumple"] = r.fallas
    return d


def cuenta(resultados: list[Resultado]) -> dict[str, int]:
    return {v: sum(r.veredicto == v for r in resultados) for v in (CUMPLE, POR_CONFIRMAR, NO_CUMPLE)}


# ---------------------------------------------------------------------- visor
def atender(settings: Settings, db: BaseDatos, pedido: dict[str, Any]) -> dict[str, Any]:
    """Lo que pide la página Búsquedas del visor (cli.py, `busquedas-json`)."""
    accion = pedido.get("accion")
    if accion == "ver":
        clas = Clasificador(settings.clasificacion)
        return {"busquedas": [{"nombre": b["nombre"], "activa": b["activa"], **_probar(settings, db, b["criterios"])}
                              for b in guardadas(db)],
                "opciones": {"estados": estados_cobertura(clas), "especialidades": list(clas.especialidades),
                             "portales": [p.codigo for p in settings.portales.values() if p.conector in CON_BUSQUEDA]}}
    if accion == "probar":
        return _probar(settings, db, validar(settings, _criterios(pedido)))
    nombre, original = pedido.get("nombre"), pedido.get("original")
    if not isinstance(nombre, str) or not nombre.strip() or not isinstance(original, str | None):
        raise ErrorConfiguracion("Falta el nombre de la búsqueda.")
    nombre = re.sub(r"\s+", " ", nombre).strip()
    if accion == "borrar":
        borrar(db, nombre)
        return {}
    if accion != "guardar":
        raise ErrorConfiguracion("Acción desconocida.")
    criterios = validar(settings, _criterios(pedido))
    if len(nombre) > 80:
        raise ErrorConfiguracion("El nombre debe tener entre 1 y 80 letras.")
    if original is not None:
        renombrar(db, original, nombre)
    elif any(normalizar(b["nombre"]) == normalizar(nombre) for b in guardadas(db)):
        raise ErrorConfiguracion(f"Ya hay una búsqueda llamada {nombre!r}.")
    guardar(settings, db, nombre, criterios, pedido.get("activa") is not False)
    return {}


def _criterios(pedido: dict[str, Any]) -> dict[str, Any]:
    c = pedido.get("criterios")
    if not isinstance(c, dict):
        raise ErrorConfiguracion("Faltan los criterios.")
    return c


def _probar(settings: Settings, db: BaseDatos, criterios: dict[str, Any]) -> dict[str, Any]:
    todas = buscar(settings, db, criterios)
    return {"criterios": criterios, "avisos": avisos(settings, criterios), "total": cuenta(todas),
            "licitaciones": [resumida(r) for r in todas if r.veredicto != NO_CUMPLE]}


def linea(r: Resultado) -> str:
    cierre = f"cierra {r.limite:%d/%m/%Y %H:%M}" if r.limite else "sin fecha límite"
    if aviso_hora(r.op):
        cierre += ", hora por confirmar"
    return f"{r.op['numero']} ({cierre}): {(r.op['titulo'] or 'sin título')[:110]}"


def revisar(settings: Settings, db: BaseDatos) -> list[str]:
    """Pasada diaria: avisa una vez de cada licitación nueva, y otra si pasó de tener dudas a cumplir."""
    salida = []
    for b in guardadas(db, solo_activas=True):
        antes = {f["oportunidad_id"]: f["veredicto"] for f in db.cx.execute(
            "SELECT oportunidad_id, veredicto FROM busqueda_hallazgo WHERE busqueda_id = ?", (b["id"],))}
        for r in buscar(settings, db, b["criterios"]):
            previo = antes.get(r.op["id"])
            if r.veredicto != previo and (r.veredicto == CUMPLE or (r.veredicto == POR_CONFIRMAR and previo is None)):
                estado = "cumple" if r.veredicto == CUMPLE else f"por confirmar {len(r.dudas)} dato(s)"
                salida.append(f"[{b['nombre']}] {linea(r)} - {estado}")
            if r.veredicto != previo and (previo is not None or r.veredicto != NO_CUMPLE):
                db.cx.execute(
                    """INSERT INTO busqueda_hallazgo(busqueda_id, oportunidad_id, veredicto, visto) VALUES (?, ?, ?, ?)
                       ON CONFLICT(busqueda_id, oportunidad_id) DO UPDATE SET veredicto = excluded.veredicto""",
                    (b["id"], r.op["id"], r.veredicto, ahora()))
    return salida
