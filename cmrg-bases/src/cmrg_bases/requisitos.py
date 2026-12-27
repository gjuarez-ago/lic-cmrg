"""Requisitos para participar, sacados del texto de las bases y siempre con su cita y su página.

Son reglas de texto, no una opinión: lo que no se encuentra se dice "no encontrado", nunca
"no lo piden". La persona confirma en el documento antes de decidir.
"""
from __future__ import annotations

import hashlib
import json
import logging
import re
import unicodedata
from bisect import bisect_right
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from .config import Settings
from .db import BaseDatos, ahora
from .textos import LEGIBLES, NoLegible, Texto, leer

log = logging.getLogger("cmrg_bases.requisitos")

VERSION = 2  # subirla vuelve a revisar todos los expedientes
MAX_CITA = 420


def plano(s: str) -> str:
    """Minúsculas sin acentos, con el mismo largo que el original: las posiciones coinciden."""
    return "".join((unicodedata.normalize("NFD", c)[0].lower() or c)[0] for c in s)


# ---------------------------------------------------------------------- documento
class Documento:
    def __init__(self, id_: int, nombre: str, texto: Texto):
        self.id, self.nombre, self.texto = id_, nombre, texto
        self.inicios: list[int] = []
        partes, largo = [], 0
        for p in _sin_membretes(texto.paginas):
            self.inicios.append(largo)
            limpio = re.sub(r"\s*\n\s*", "\n", re.sub(r"[ \t\u00a0]+", " ", p)).strip() + "\n"
            partes.append(limpio)
            largo += len(limpio)
        self.original = "".join(partes)
        # Los saltos de línea del PDF parten frases: para buscar son espacios.
        self.busca = plano(self.original).replace("\n", " ")

    def cita(self, inicio: int, fin: int) -> dict:
        t = self.busca
        a = max(t.rfind(". ", max(0, inicio - 200), inicio) + 2, max(0, inicio - 200))
        if a > 0 and t[a - 1] not in " .":
            a = t.find(" ", a) + 1
        b = t.find(". ", fin)
        b = b + 1 if 0 <= b < a + MAX_CITA else min(len(t), max(fin, a + MAX_CITA))
        texto = re.sub(r"\s+", " ", self.original[a:b]).strip()
        return {"texto": texto, "documento_id": self.id, "documento": self.nombre,
                "pagina": bisect_right(self.inicios, inicio) if self.texto.con_paginas else None}


def _sin_membretes(paginas: list[str]) -> list[str]:
    """Quita encabezados y pies: líneas que se repiten en muchas páginas."""
    if len(paginas) < 4:
        return paginas
    clave = lambda l: re.sub(r"\d+", "#", re.sub(r"\s+", " ", plano(l))).strip()  # noqa: E731
    veces = Counter(k for p in paginas for k in {clave(l) for l in p.split("\n")} if k)
    minimo = max(3, len(paginas) * 0.4)
    return ["\n".join(l for l in p.split("\n") if veces[clave(l)] < minimo) for p in paginas]


# ---------------------------------------------------------------------- reglas
@dataclass
class Hallado:
    valor: str | None
    posiciones: list[tuple[int, int]]


# "3 (tres)", "tres (3)" o "3"
_N = r"(?:[a-z]+(?: [a-z]+){0,5} ?\(\s*)?(\d{1,3}(?:[.,]\d)?)\s*\)?\s*(?:\([^)]{1,40}\)\s*)?"
_MIN = r"(?:como minimo|minim[oa]|al menos|cuando menos|por lo menos)"
_MONTO = r"\$\s*(\d[\d,.'’´` ]*\d)"
_LETRA = r"([^$]{0,260}?pesos,? *(\d\d)/100)"
_PCT = r"(\d{1,3}(?:\.\d+)?)\s?%"
_NUMEROS = {"un": 1, "uno": 1, "una": 1, "dos": 2, "tres": 3, "cuatro": 4, "cinco": 5, "seis": 6, "siete": 7,
            "ocho": 8, "nueve": 9, "diez": 10}
_PLANTILLA = re.compile(r"instruccion|x{4}|_{4}|\{|señalar el|senalar el|en su caso, anotar")


_UNIDADES = {p: i for i, p in enumerate(
    "cero uno dos tres cuatro cinco seis siete ocho nueve diez once doce trece catorce quince dieciseis diecisiete "
    "dieciocho diecinueve veinte veintiuno veintidos veintitres veinticuatro veinticinco veintiseis veintisiete "
    "veintiocho veintinueve".split())} | {"un": 1, "veintiun": 21}
_DECENAS = {p: 10 * i for i, p in enumerate(
    "treinta cuarenta cincuenta sesenta setenta ochenta noventa".split(), 3)}
_CENTENAS = {p: 100 * i for i, p in enumerate(
    "cien doscientos trescientos cuatrocientos quinientos seiscientos setecientos ochocientos novecientos".split(), 1)
    } | {"ciento": 100}


def en_letra(s: str) -> int | None:
    """"un millon catorce mil treinta y seis" -> 1014036. None si no es un número bien formado."""
    total = grupo = 0
    tope, escala = 1000, 10**9  # lo siguiente que se admite dentro del grupo y entre grupos
    palabras = [p for p in re.findall(r"[a-z]{2,}", s) if p != "de"]  # "y" y letras sueltas del OCR, fuera
    if not palabras:
        return None
    for p in palabras:
        if p in ("mil", "millon", "millones"):
            valor = 1000 if p == "mil" else 10**6
            if valor >= escala or (not grupo and p != "mil"):
                return None
            total, grupo, tope, escala = total + (grupo or 1) * valor, 0, 1000, valor
            continue
        valor, minimo, nuevo = (_CENTENAS[p], 1000, 100) if p in _CENTENAS else \
            (_DECENAS[p], 100, 10) if p in _DECENAS else (_UNIDADES.get(p, -1), 10, 1)
        if valor < 0 or tope < minimo or (10 <= valor < 100 and tope < 100):
            return None
        grupo, tope = grupo + valor, nuevo
    return total + grupo


def _monto(t: str, a: int, ocr: bool) -> str | None:
    """Cantidad escrita a partir de `a`. En lo escaneado manda la letra ("un millón…"): los dígitos se leen mal."""
    m = re.match(r"[^$(]{0,80}[$(]" + _LETRA, t[a:a + 400])
    letra = en_letra(re.sub(r"\bpesos.*", "", re.sub(r"^.*?\((?=[^()]*[a-z]{3})", "", m[1]))) if m else None
    if letra and letra >= 1000 and ocr:
        return f"${letra:,}.{m[2]}"
    c = re.match(r"[^$]{0,80}" + _MONTO, t[a:a + 200])
    d = re.sub(r"[’'´` ]", ",", c[1]) if c else ""
    c = re.fullmatch(r"(\d{1,3}(?:,+\d{3})+)(?:[.,](\d{2}))?", d.rstrip(",."))
    if ocr or not c:
        return f"${letra:,}.{m[2]}" if letra and letra >= 1000 else None
    valor = int(c[1].replace(",", ""))
    return f"${valor:,}.{c[2] or '00'}" if valor >= 1000 else None


def _tiempo(n: str, unidad: str) -> str:
    n = f"{float(n.replace(',', '.')):g}"
    unidad = {"ano": "año", "anos": "año", "mes": "mes", "meses": "mes"}[unidad]
    return f"{n} {unidad}" if n == "1" else f"{n} {'meses' if unidad == 'mes' else 'años'}"


def _oracion(t: str, a: int, b: int) -> str:
    i = t.rfind(". ", max(0, a - 300), a)
    j = t.find(". ", b, b + 400)
    return t[i + 2 if i >= 0 else max(0, a - 300):j if j >= 0 else b + 400]


_PERSONAL = re.compile(r"superintendente|supervisor|residente|personal|tecnicos?\b|responsable|trabajador")


def experiencia(t: str) -> Hallado | None:
    for patron in (rf"experiencia minima(?: solicitada| requerida)?(?: es| sera)?(?: de)? {_N}(anos?|mes(?:es)?)",
                   rf"experiencia[^.;]{{0,80}}?{_MIN}(?: de)? {_N}(anos?|mes(?:es)?)",
                   rf"{_MIN}(?: de)? {_N}(anos?|mes(?:es)?) de experiencia"):
        for m in re.finditer(patron, t):
            if not _PERSONAL.search(t[max(0, m.start() - 160):m.end()]):
                return Hallado(_tiempo(m[1], m[2]), [m.span()])
    return None


def personal(t: str) -> Hallado | None:
    m = re.search(rf"(?:superintendente|supervisor|residente|personal)[^;]{{0,350}}?experiencia(?: \w+){{0,3}} "
                  rf"{_MIN}(?: de)? {_N}(anos?|mes(?:es)?)", t)
    return Hallado(_tiempo(m[1], m[2]), [m.span()]) if m else None


def contratos(t: str) -> Hallado | None:
    for m in re.finditer(rf"{_MIN}(?: de)? (\w{{1,6}})\s*(?:\(\s*\w+\s*\)\s*)?contratos?\b", t):
        n = int(m[1]) if m[1].isdigit() else _NUMEROS.get(m[1])
        if n and n <= 50:
            return Hallado(f"{n} contrato{'s' if n > 1 else ''}", [m.span()])
    return None


def capital(t: str, ocr: bool = False) -> Hallado | None:
    m = re.search(r"capital contable minimo[^$(]{0,350}[$(]", t) or re.search(r"capital contable[^$]{0,350}\$", t)
    if m:
        valor = _monto(t, m.end() - 1, ocr)
        # Un monto por partida: decir solo el primero engañaría.
        if valor and re.search(r"partida[^$]{0,250}" + _MONTO, t[m.end() + 20:m.end() + 900]):
            valor = f"Según la partida (la primera: {valor})"
        return Hallado(valor, [m.span()])
    for m in re.finditer(r"ingresos[^.]{0,160}?" + _PCT, t):
        if "oferta" in t[m.start():m.end() + 160] and float(m[1]) <= 100:
            return Hallado(f"Ingresos de {float(m[1]):g}% de la oferta", [m.span()])
    m = re.search(r"capital contable", t)
    return Hallado(None, [m.span()]) if m else None


def precio_maximo(t: str, ocr: bool = False) -> Hallado | None:
    m = re.search(r"precio maximo de (?:contratacion|referencia)(?: \(pmc\))?[^$.(]{0,250}[$(](?! ?no aplica| ?pmc)", t)
    if m:
        return Hallado(_monto(t, m.end() - 1, ocr), [m.span()])
    # Contratos abiertos: tabla con mínimo y máximo, cuyo orden no se puede saber desde el texto.
    m = re.search(r"presupuesto maximo[^.]{0,80}\$", t)
    return Hallado(None, [m.span()]) if m else None


def anticipo(t: str) -> Hallado | None:
    for m in re.finditer(
            r"no se (?:otorgaran?|preve|dara|contempla|considera)[^.]{0,50}anticipos?|no (?:se )?otorgara[^.]{0,20}anticipo|"
            r"anticipos?:? ?[\[(]? ?no aplica|"
            r"(?:otorgar\w*|entregar\w*|dara|habra)[^.%]{0,60}\banticipo\b[^.%]{0,60}?" + _PCT, t):
        if _PLANTILLA.search(t[max(0, m.start() - 200):m.end() + 40]):
            continue
        if m[1] is None:
            return Hallado("No dan", [m.span()])
        if 0 < float(m[1]) <= 60:
            return Hallado(f"{float(m[1]):g}%", [m.span()])
    return None


def plazo(t: str) -> Hallado | None:
    m = re.search(rf"plazo (?:maximo )?de ejecucion[^.]{{0,100}}?(?:sera|es)(?: de)? {_N}dias( naturales| habiles)?", t)
    if m:
        return Hallado(f"{m[1]} días{(m[2] or '').replace('habiles', 'hábiles')}", [m.span()])
    for m in re.finditer(r"(?:plazo de ejecucion|vigencia del (?:contrato|servicio)|periodo de contratacion)"
                         r"[^.]{0,60}?(?:sera|es|a partir)[^.]{0,120}20\d\d", t):
        if not _PLANTILLA.search(_oracion(t, *m.span())):
            return Hallado(None, [m.span()])
    return None


def garantia(t: str) -> Hallado | None:
    for m in re.finditer(r"(?:garantia (?:\w+ )?(?:de|del|para el) (?:\w+ )?cumplimiento|cumplimiento del contrato)"
                         r"[^%]{0,600}?" + _PCT, t):
        if 0 < float(m[1]) <= 30 and not re.search(r"\bpenas?\b|penaliza|deducci|exceder|anticipo", m[0]) \
                and not _PLANTILLA.search(t[m.start():m.end() + 30]):
            return Hallado(f"{float(m[1]):g}% del contrato", [m.span()])
    return None


def repse(t: str) -> Hallado | None:
    dudoso = None
    for m in re.finditer(r"\brepse\b|servicios especializados u obras especializadas|"
                         r"servicios especializados y obras especializadas", t):
        # "En caso de resultar ganador" no es una condición: a quien gana se lo exigen.
        o = re.sub(r"(?:en caso )?de resultar (?:\w+ )?(?:ganador|adjudicad)\w*", "", _oracion(t, *m.span()))
        if re.search(r"no aplica", t[m.start():m.end() + 60]):
            return Hallado("No aplica", [m.span()])
        if re.search(r"se entendera por|: registro de prestador", o) or _PLANTILLA.search(o):
            continue
        if re.search(r"en caso de|cuando aplique|en su caso|si aplica|de ser aplicable|de resultar", o):
            dudoso = dudoso or Hallado("Solo en ciertos casos", [m.span()])
        elif re.search(r"debera|presentar|contar con|acredit|entregar|exhibir|vigente|registro", o):
            return Hallado("Lo piden", [m.span()])
        else:
            dudoso = dudoso or Hallado(None, [m.span()])
    return dudoso


def visita(t: str) -> Hallado | None:
    for m in re.finditer(r"visitas? (?:guiada )?(?:al sitio|a(?:l)? (?:las |los )?(?:instalaci\w+|lugar|sitios?|unidad\w*))", t):
        cola, o = t[m.start():m.end() + 160], _oracion(t, *m.span())
        if re.search(r"instalaciones de los? (?:licitante|concursante|proveedor)", t[m.start():m.end() + 60]):
            continue
        if re.search(r"excepcion de la $", t[max(0, m.start() - 16):m.start()]):
            continue
        if re.match(r"[^.]{0,45}?(?:no aplica|n/a)", cola):
            return Hallado("No hay", [m.span()])
        if re.search(r"no (?:se )?(?:habra|realizara\w*|llevara\w*|requiere|es necesari\w|considera)", o):
            return Hallado("No hay", [m.span()])
        if re.search(r"podran asistir|optativ|opcional|no (?:es|sera) (?:obligatori|requisito)", o):
            return Hallado("Opcional", [m.span()])
        if re.search(r"obligatori", o):
            return Hallado("Obligatoria", [m.span()])
    return None


_PERMISOS = (
    ("DC-3", r"\bdc ?-? ?3\b|constancias? de (?:competencias|habilidades) laborales"),
    ("Licencia sanitaria", r"licencia sanitaria"),
    ("Aviso de funcionamiento", r"aviso de funcionamiento"),
    ("ISO", r"\biso ?-?(?:9001|14001|45001|17025)"),
    ("NOM de la STPS", r"nom ?-? ?\d{3} ?-? ?stps"),
    ("Póliza de responsabilidad civil", r"(?:poliza|seguro) de responsabilidad civil"),
    ("Opinión del SAT, IMSS e INFONAVIT", r"opinion(?:es)? (?:positivas? )?(?:de|del) (?:el )?cumplimiento"),
)


def permisos(t: str) -> Hallado | None:
    nombres, posiciones = [], []
    for nombre, patron in _PERMISOS:
        for m in re.finditer(patron, t):
            o = _oracion(t, *m.span())
            if re.search(r"deber|present|contar|acredit|entreg|adjunt|copia|vigente", o) and not re.search(r"no aplica|no es suficiente", o):
                nombres.append(nombre)
                posiciones.append(m.span())
                break
    return Hallado(", ".join(nombres), posiciones) if nombres else None


def evaluacion(t: str) -> Hallado | None:
    m = re.search(r"(?:evaluaci\w+|criterio)[^.]{0,120}?(binari[oa]|puntos (?:y|o|u) porcentajes?|por puntos|por precio)\b", t)
    if not m:
        return None
    if m[1].startswith("binari"):
        return Hallado("Cumple o no cumple", [m.span()])
    if m[1] == "por precio":
        return Hallado("Por precio", [m.span()])
    posiciones = [m.span()]
    if n := re.search(r"(?:minim[oa]|al menos|cuando menos)[^.]{0,120}?\d+(?:\.\d+)? (?:\([^)]*\) )?puntos?", t):
        posiciones.append(n.span())
    return Hallado("Por puntos", posiciones)


_MESES = {m: i for i, m in enumerate("enero febrero marzo abril mayo junio julio agosto septiembre octubre noviembre "
                                     "diciembre".split(), 1)}


def limite(t: str) -> Hallado | None:
    """Hasta cuándo se reciben ofertas, como "dd/mm/aaaa hh:mm".

    En algunas tablas el PDF da primero todos los títulos y luego todas las fechas: ahí no se adivina.
    """
    for m in re.finditer(r"limite (?:para|de) (?:la )?(?:presentacion|recepcion|entrega) de (?:las )?"
                         r"(?:ofertas?|proposicion(?:es)?)([^\d]{0,110}?)(\d{1,2})(?:[ -]+(?:de )?([a-z]+)[ -]+(?:del? )?|"
                         r"/(\d{1,2})/)(20\d\d)[^\d]{0,20}(\d{1,2}):(\d\d)", t):
        mes = _MESES.get(m[3]) if m[3] else int(m[4])
        if not mes or re.search(r"apertura|fallo|firma|aclaraci", m[1]):
            continue
        try:
            f = datetime(int(m[5]), mes, int(m[2]), int(m[6]), int(m[7]))
        except ValueError:
            continue
        return Hallado(f"{f:%d/%m/%Y %H:%M}", [m.span()])
    return None


# (clave, nombre, regla, también se busca en anexos técnicos y términos y condiciones)
REGLAS = (
    ("limite", "Límite para subir la oferta", limite, False),
    ("capital", "Capital contable o ingresos", capital, False),
    ("experiencia", "Experiencia de la empresa", experiencia, True),
    ("contratos", "Contratos terminados", contratos, True),
    ("personal", "Experiencia del personal", personal, True),
    ("repse", "REPSE", repse, True),
    ("permisos", "Permisos y constancias", permisos, True),
    ("garantia", "Garantía de cumplimiento", garantia, False),
    ("anticipo", "Anticipo", anticipo, False),
    ("precio_maximo", "Precio máximo", precio_maximo, False),
    ("plazo", "Plazo de ejecución", plazo, True),
    ("visita", "Visita al sitio", visita, True),
    ("evaluacion", "Forma de evaluar", evaluacion, False),
)


def extraer(bases: list[Documento], apoyo: list[Documento] = ()) -> list[dict]:
    """Por cada requisito, el primer documento que lo diga con un valor claro; si ninguno, la mención."""
    items = []
    for clave, nombre, regla, en_apoyo in REGLAS:
        elegido = None
        for doc in [*bases, *(apoyo if en_apoyo else ())]:
            h = regla(doc.busca, doc.texto.ocr) if regla in (capital, precio_maximo) else regla(doc.busca)
            if h and (elegido is None or (elegido[1].valor is None and h.valor)):
                elegido = (doc, h)
            if elegido and elegido[1].valor:
                break
        doc, h = elegido or (None, None)
        items.append({"clave": clave, "nombre": nombre, "encontrado": h is not None, "valor": h.valor if h else None,
                      "citas": [doc.cita(*p) for p in h.posiciones[:4]] if h else []})
    return items


# ---------------------------------------------------------------------- qué documentos leer
_SENALES = [re.compile(p) for p in (
    r"presentacion (?:y apertura )?de (?:las )?(?:proposicion|oferta)", r"evaluacion (?:de|por)|criterio de evaluacion",
    r"desech|descalific|no solvente", r"junta de aclaraciones|sesion de aclaracion", r"garantia de cumplimiento",
    r"\bfallo\b", r"licitante|concursante")]
_NOMBRE_BASES = re.compile(r"pliego|bases|convo|\bconv\b|\bla-\d")
_NOMBRE_APOYO = re.compile(r"tecnic|tecnid|\btec\b|termin|\bter y con|t y cond|\btyc\b|term y|especificac|\bat\b|anexo c\d")
_NOMBRE_NO = re.compile(r"modelo|contrato|fianza|formato|garantia|encuesta|plano|catalogo|reglamento|laassp|"
                        r"^servicios\.|^bienes\.|mod_|announcement|dof resumen|suspen|penas|criterios det")
_NOMBRE_JUNTA = re.compile(r"_jac?_|aclar|junta|sustituy|modificaci")
# Especificaciones generales de CFE: cientos de hojas escaneadas que no dicen quién puede participar.
_NOMBRE_NORMA = re.compile(r"especificacion(?:es)? (?:\d|general|obra|redes|de construccion)|^\d[\d. -]*especif")
MAX_APOYO = 12


def _nombre(d) -> str:
    return re.sub(r"[_\s]+", " ", plano(d["nombre"]))


def _fecha(s: str | None) -> str:
    m = re.match(r"(\d\d)/(\d\d)/(\d{4})(.*)", s or "")
    return f"{m[3]}-{m[2]}-{m[1]}{m[4]}" if m else (s or "")


def _reciente(d) -> tuple:
    grupo = plano(f"{d['grupo']} {d['ruta_en_zip']}")
    return ("aclaracion" in grupo or "sustituye" in grupo, _fecha(d["fecha_publicacion"]),
            bool(re.search(r"\brv ?\d|\brev", _nombre(d))), d["tipo"] == "pdf", d["id"])


def _es_junta(d) -> bool:
    return d["tipo_documento"] in ("ACLARACIONES", "ADENDA") or bool(
        d["tipo_documento"] == "ACTA" and _NOMBRE_JUNTA.search(plano(d["nombre"])))


@dataclass
class Resumen:
    revisados: int = 0
    sin_cambios: int = 0
    sin_bases: list[str] = field(default_factory=list)
    errores: list[str] = field(default_factory=list)

    def texto(self) -> str:
        s = f"Requisitos: {self.revisados} expediente(s) leídos, {self.sin_cambios} sin cambios"
        return s + (f", {len(self.sin_bases)} sin bases legibles" if self.sin_bases else "")


def _analizar(settings: Settings, docs: list) -> dict:
    cache = settings.datos / "textos"
    sin_leer: list[dict] = []

    def abrir(d, con_ocr: bool) -> Documento | None:
        try:
            return Documento(d["id"], d["nombre"], leer(Path(d["ruta"]), d["tipo"], d["sha256"], cache, con_ocr))
        except NoLegible as e:
            sin_leer.append({"documento_id": d["id"], "documento": d["nombre"], "motivo": str(e)})
        except Exception as e:  # noqa: BLE001 - un archivo raro no deja sin requisitos al expediente
            log.exception("No se pudo leer %s", d["ruta"])
            sin_leer.append({"documento_id": d["id"], "documento": d["nombre"], "motivo": type(e).__name__})
        return None

    unicos = {}
    for d in sorted(docs, key=_reciente, reverse=True):
        if d["tipo"] in LEGIBLES and not d["nombre"].startswith("~$"):
            unicos.setdefault(d["sha256"], d)
    legibles = [d for d in unicos.values() if not _NOMBRE_NO.search(_nombre(d)) and not _es_junta(d)
                and d["tipo_documento"] != "ACTA"]
    candidatos = [d for d in legibles if d["tipo_documento"] == "CONVOCATORIA" or _NOMBRE_BASES.search(_nombre(d))]
    bases = []
    for d in candidatos:
        doc = abrir(d, con_ocr=True)
        if doc and sum(bool(s.search(doc.busca)) for s in _SENALES) >= 3:
            bases.append(doc)
    if not any(len(b.busca) > 15000 for b in bases):
        # El nombre no lo dice ("TYC (7).pdf"): se busca por contenido.
        for d in [d for d in legibles if d not in candidatos][:40]:
            doc = abrir(d, con_ocr=False)
            if doc and len(doc.busca) > 15000 and sum(bool(s.search(doc.busca)) for s in _SENALES) >= 5:
                bases.append(doc)
    usados = {b.id for b in bases}
    apoyo = []
    for d in legibles:
        if d["id"] not in usados and len(apoyo) < MAX_APOYO and (
                d["tipo_documento"] == "ANEXO_TECNICO" or _NOMBRE_APOYO.search(_nombre(d))):
            if doc := abrir(d, con_ocr=not _NOMBRE_NORMA.search(_nombre(d))):
                apoyo.append(doc)
    for doc in [*bases, *apoyo]:
        if doc.texto.sin_leer and not _NOMBRE_NORMA.search(_nombre({"nombre": doc.nombre})):
            sin_leer.append({"documento_id": doc.id, "documento": doc.nombre,
                             "motivo": f"{doc.texto.sin_leer} página(s) escaneadas sin leer"})
    juntas = [d for d in unicos.values() if _es_junta(d)]
    items = extraer(bases, apoyo) if bases or apoyo else []
    return {
        "items": items,
        "limite": next((i["valor"] for i in items if i["clave"] == "limite"), None),
        "fuentes": [{"documento_id": x.id, "documento": x.nombre, "ocr": x.texto.ocr} for x in [*bases, *apoyo]],
        "hay_bases": bool(bases),
        "sin_leer": sin_leer,
        "aclaraciones": [{"documento_id": d["id"], "documento": d["nombre"]} for d in juntas],
    }


def actualizar(settings: Settings, db: BaseDatos, numero: str | None = None, forzar: bool = False,
               avance=None) -> Resumen:
    """Lee los expedientes descargados que cambiaron. Los vencidos se omiten, salvo que se pidan por número."""
    from .fechas import limite_de

    res = Resumen()
    momento = datetime.now(timezone.utc)
    for op in db.oportunidades():
        if numero and op["numero"] != numero:
            continue
        limite = limite_de(op)
        if not numero and limite and limite < momento:
            continue
        docs = [dict(f) for f in db.cx.execute(
            """SELECT d.id, d.grupo, d.nombre, d.ruta_en_zip, d.fecha_publicacion, d.tipo_documento,
                      b.sha256, b.tipo, b.ruta
               FROM documento d JOIN blob b ON b.sha256 = d.sha256
               WHERE d.oportunidad_id = ? AND d.estado = 'VERIFICADO' ORDER BY d.id""", (op["id"],))]
        if not docs:
            continue
        huella = hashlib.sha256(json.dumps(
            [VERSION, [[d[k] for k in ("id", "nombre", "tipo_documento", "sha256")] for d in docs]]).encode()).hexdigest()
        previa = db.cx.execute("SELECT huella FROM requisitos WHERE oportunidad_id = ?", (op["id"],)).fetchone()
        if previa and previa["huella"] == huella and not forzar:
            res.sin_cambios += 1
            continue
        try:
            datos = _analizar(settings, docs)
        except Exception as e:  # noqa: BLE001 - un expediente raro no detiene a los demás
            log.exception("Fallaron los requisitos de %s", op["numero"])
            res.errores.append(f"{op['numero']}: {type(e).__name__}")
            continue
        db.cx.execute(
            """INSERT INTO requisitos(oportunidad_id, huella, datos, creado) VALUES (?, ?, ?, ?)
               ON CONFLICT(oportunidad_id) DO UPDATE SET huella = excluded.huella, datos = excluded.datos,
                 creado = excluded.creado""",
            (op["id"], huella, json.dumps(datos, ensure_ascii=False), ahora()))
        res.revisados += 1
        if not datos["hay_bases"]:
            res.sin_bases.append(op["numero"])
        if avance:
            avance(op["numero"], datos)
    return res
