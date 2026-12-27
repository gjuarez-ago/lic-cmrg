"""Requisitos: lo que se lee de las bases, con frases reales de CFE e IMSS."""
from __future__ import annotations

import io
import json
import zipfile

import pytest

from cmrg_bases import requisitos as r
from cmrg_bases import textos
from cmrg_bases.db import BaseDatos

CFE = """Pliego de requisitos. Criterio de evaluación: Evaluación por Precio.
La visita al sitio: los Interesados podrán asistir a la visita al sitio de los trabajos. Sesión de aclaraciones.
El plazo de ejecución de los trabajos será de 90 (Noventa) días naturales, teniendo como fecha de inicio.
Se requiere una experiencia mínima de tres (3) años, ejecutando trabajos similares a los del
objeto. Se considerarán como
mínimo 3 (Tres) contratos dentro del período de 10 años.
Un (01) Superintendente deberá tener experiencia de cuando menos 02 años en trabajos similares.
i) Acreditar el capital contable mínimo requerido para este concurso, el cual es $1,014,036.75 (Un millón
catorce mil treinta y seis pesos 75/100 M.N.) o su equivalente en Dólares.
Para el cumplimiento del Contrato se constituirá fianza por el 10% (Diez por ciento) del importe total.
La Comisión otorgará un anticipo por el 30% (treinta por ciento) del monto total del Contrato.
El Precio Máximo de Contratación es de $3,380,122.50 (Tres millones trescientos ochenta mil ciento veintidós
pesos 50/100 M.N.). Presentación de ofertas y fallo. Las ofertas se declararán no solventes. Concursante.
"""


def _doc(texto, ocr=False):
    return r.Documento(7, "Pliego.pdf", textos.Texto(texto if isinstance(texto, list) else [texto], ocr=ocr))


def _valores(texto, ocr=False):
    return {i["clave"]: i["valor"] for i in r.extraer([_doc(texto, ocr)])}


def test_pliego_de_cfe():
    v = _valores(CFE)
    assert v == {"limite": None, "capital": "$1,014,036.75", "experiencia": "3 años", "contratos": "3 contratos", "personal": "2 años",
                 "repse": None, "permisos": None, "garantia": "10% del contrato", "anticipo": "30%",
                 "precio_maximo": "$3,380,122.50", "plazo": "90 días naturales", "visita": "Opcional",
                 "evaluacion": "Por precio"}


@pytest.mark.parametrize("texto, valor", [
    ("un millon catorce mil treinta y seis", 1014036), ("catorce millones cuarenta y un mil ochenta y siete", 14041087),
    ("mil quinientos", 1500), ("seiscientos doce mil cuatrocientos veintinueve", 612429), ("un millon ciento", 1000100),
    ("setecientos setenta y un cuatrocientos quince", None), ("treinta veinte", None), ("millon", None),
    ("un millon ciento i un mil quinientos cuarenta y ocho", 1101548), ("dos mil tres mil", None), ("el cual es", None), ("", None)])
def test_en_letra(texto, valor):
    assert r.en_letra(texto) == valor


@pytest.mark.parametrize("texto, valor", [
    # Casos reales del OCR: la cifra viene mal y la letra bien.
    ("El Precio Máximo de Contratación es: $14,041,087.6 (catorce millones cuarenta y uno mil ochenta y siete pesos "
     "60/100 M.N.)", "$14,041,087.60"),
    ("El Precio Máximo de Contratación es de $ 3'671/82766 (Tres millones seiscientos setenta y un mil ochocientos "
     "veintisiete pesos 66/100 M.N.)", "$3,671,827.66"),
    ("El Precio Máximo de Contratación es de (dos millones ciento diez mil cincuenta y tres pesos 93/100 M.N.)",
     "$2,110,053.93"),
    # Sin letra que lo confirme no se afirma nada.
    ("El Precio Máximo de Contratación es de $140,410,876 más IVA", None)])
def test_monto_escaneado_se_comprueba_con_la_letra(texto, valor):
    item = next(i for i in r.extraer([_doc(texto, ocr=True)]) if i["clave"] == "precio_maximo")
    assert item["valor"] == valor and item["encontrado"] and item["citas"]


@pytest.mark.parametrize("clave, texto, valor", [
    ("capital", "Acreditar el capital contable mínimo requerido: Partida 01.- Maleza, $ 1’012,706.19 pesos", "$1,012,706.19"),
    ("plazo", "El plazo de ejecución de los trabajos será de doscientos noventa y tres (293) días naturales", "293 días naturales"),
    ("precio_maximo", "identificar el Precio Máximo de Contratación (PMC) al que se adjudica, el cual será por la "
                      "cantidad de $ 660,081.45 (seiscientos sesenta mil ochenta y un pesos 45/100 m.n.)", "$660,081.45"),
    ("precio_maximo", "IV.8 Precio Máximo de Contratación (NO APLICA) IV.9 Bono", None),
    ("garantia", "La pena no podrá exceder la garantía de cumplimiento del contrato, y no deberá exceder del 20% del "
                 "monto", None),
    ("anticipo", "2.17 Anticipos. Para el presente procedimiento no se otorgarán anticipos.", "No dan"),
    ("anticipo", "INSTRUCCIÓN: se otorgará a EL PROVEEDOR un anticipo del 30% sobre el monto", None),
    ("anticipo", "La fianza garantiza el 100% del anticipo otorgado.", None),
    ("repse", "Deberá presentar constancia de registro vigente REPSE.", "Lo piden"),
    ("repse", "Registro (REPSE) vigente. (No Aplica)", "No aplica"),
    ("repse", "En caso de resultar ganador mantendrá vigente su registro (REPSE).", "Lo piden"),
    ("visita", "3.2 Visita a las instalaciones Institucionales No aplica.", "No hay"),
    ("experiencia", "El Superintendente deberá tener experiencia de cuando menos 2 años.", None),
    ("evaluacion", "Se evaluará mediante el criterio de evaluación BINARIO.", "Cumple o no cumple"),
    ("precio_maximo", "Presupuesto Mínimo Presupuesto Máximo Subtotal $306,896.55 $767,241.38", None)])
def test_frases(clave, texto, valor):
    assert _valores(texto)[clave] == valor


def test_cita_lleva_a_su_pagina_y_sin_membretes():
    paginas = [f"GERENCIA REGIONAL\nHoja {i} de 5\nTexto de relleno {'abc'[i % 3] * 9}." for i in range(1, 6)]
    paginas[2] = "GERENCIA REGIONAL\nHoja 3 de 5\nSe requiere una experiencia mínima"
    paginas[3] = "GERENCIA REGIONAL\nHoja 4 de 5\nde 2 (dos) años en obras. Otra cosa."
    item = next(i for i in r.extraer([_doc(paginas)]) if i["clave"] == "experiencia")
    assert item["valor"] == "2 años"
    assert item["citas"][0]["pagina"] == 3
    assert item["citas"][0]["texto"].endswith("Se requiere una experiencia mínima de 2 (dos) años en obras.")


def test_no_encontrado_no_es_un_no():
    assert all(not i["encontrado"] and i["valor"] is None and not i["citas"] for i in r.extraer([_doc("Nada útil.")]))


def _docx(texto):
    b = io.BytesIO()
    cuerpo = "".join(f"<w:p><w:r><w:t>{p}</w:t></w:r></w:p>" for p in texto.split("\n"))
    with zipfile.ZipFile(b, "w") as z:
        z.writestr("word/document.xml", '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/'
                                        f'2006/main"><w:body>{cuerpo}</w:body></w:document>')
    return b.getvalue()


def test_actualizar_guarda_y_no_repite(settings):
    db = BaseDatos(settings.db_path)

    def alta(numero, nombre, contenido, tipo="docx", limite=None, grupo=""):
        sha = (nombre + numero).encode().hex().ljust(64, "0")[:64]
        ruta = settings.datos / f"{sha}.{tipo}"
        ruta.write_bytes(contenido)
        op = db.asegurar_oportunidad("falso_a", numero)
        db.actualizar_oportunidad(op, fecha_limite=limite)
        db.registrar_blob(sha, len(contenido), tipo, "x", str(ruta))
        doc = db.asegurar_documento(op, grupo, nombre, tipo_documento="ACLARACIONES" if grupo else "CONVOCATORIA")
        db.registrar_version(doc, sha)
        return op

    op = alta("A-1", "Pliego.docx", _docx(CFE))
    alta("VIEJA", "Pliego.docx", _docx(CFE), limite="01/01/2020 10:00")
    rota = alta("ROTA", "Pliego.docx", b"no es un zip")

    res = r.actualizar(settings, db)
    assert (res.revisados, res.sin_bases, res.errores) == (2, ["ROTA"], [])
    leer = lambda i: json.loads(db.cx.execute(  # noqa: E731
        "SELECT datos FROM requisitos WHERE oportunidad_id = ?", (i,)).fetchone()["datos"])
    datos = leer(op)
    assert datos["hay_bases"] and {i["clave"]: i["valor"] for i in datos["items"]}["capital"] == "$1,014,036.75"
    assert next(i for i in datos["items"] if i["clave"] == "capital")["citas"][0]["pagina"] is None  # Word no tiene páginas fijas
    assert "dañado" in leer(rota)["sin_leer"][0]["motivo"]
    assert r.actualizar(settings, db).sin_cambios == 2

    alta("A-1", "Acta junta.docx", _docx("Junta"), grupo="Aclaraciones")  # llegó una aclaración: se vuelve a leer
    assert r.actualizar(settings, db).revisados == 1
    assert [a["documento"] for a in leer(op)["aclaraciones"]] == ["Acta junta.docx"]
    assert r.actualizar(settings, db, "VIEJA").revisados == 1  # vencida: solo si se pide
    db.cerrar()


@pytest.mark.parametrize("texto, valor", [
    ("Fecha Límite para Presentación de Ofertas Técnicas: 29-diciembre-2026 12:30 hrs. Apertura: 13:00", "29/12/2026 12:30"),
    ("Límite para la Presentación de Ofertas 07 de enero del 2027 Hasta las 09:30", "07/01/2027 09:30"),
    ("Límite para la presentación de ofertas de los concursantes e información requerida 8 de enero de 2027 a las 10:15 horas", "08/01/2027 10:15"),
    ("límite para la presentación de ofertas técnicas. 07/01/2027 a las 9:45", "07/01/2027 09:45"),
    # La tabla sale con los títulos juntos y las fechas después: no se sabe cuál es cuál.
    ("Límite para la presentación de ofertas de las personas Apertura de ofertas técnicas: Acto de fallo: 18 de diciembre de 2026 a las 14:00", None),
    ("Límite para la presentación de ofertas 17 de diciembre de a las 07:00", None),
    ("Límite para la presentación de solicitudes de aclaración 21 de diciembre de 2026 a las 13:00", None),
    ("Límite para la presentación de ofertas 31 de febrero de 2027 a las 09:00", None)])
def test_limite_para_ofertar(texto, valor):
    assert _valores(texto)["limite"] == valor


@pytest.mark.parametrize("portal, manual, bases, hora, avisa", [
    ("cfe", None, "07/01/2090 09:30", "07/01/2090 09:30", None),
    ("cfe", None, None, "07/01/2090 10:00", "hora de apertura"),
    ("cfe", None, "04/01/2090 09:30", "07/01/2090 10:00", "no coinciden"),  # CFE movió la fecha
    ("cfe", None, "07/01/2090 11:00", "07/01/2090 10:00", "no coinciden"),
    ("cfe", "07/01/2090 08:00", "07/01/2090 09:30", "07/01/2090 08:00", None),
    ("comprasmx", None, None, "07/01/2090 10:00", None)])
def test_la_hora_de_las_bases_manda_sobre_la_de_apertura(tmp_path, portal, manual, bases, hora, avisa):
    from cmrg_bases.fechas import aviso_hora, limite_de

    db = BaseDatos(tmp_path / "x.db")
    op = db.asegurar_oportunidad(portal, "N-1")
    db.actualizar_oportunidad(op, fecha_limite="07/01/2090 10:00 hrs", manual={"fecha_limite": manual})
    if bases:
        db.cx.execute("INSERT INTO requisitos(oportunidad_id, huella, datos, creado) VALUES (?, 'h', ?, 'x')",
                      (op, json.dumps({"limite": bases})))
    fila = db.oportunidades()[0]
    assert f"{limite_de(fila):%d/%m/%Y %H:%M}" == hora
    assert avisa in aviso_hora(fila) if avisa else aviso_hora(fila) is None
    db.cerrar()
