"""Pruebas de extremo a extremo del motor con un conector falso (sin navegador)."""
import asyncio
import json
from pathlib import Path

from cmrg_bases.cola import Cola
from cmrg_bases.conectores.base import DocEsperado, Resultado
from cmrg_bases.conectores.util import Captura
from cmrg_bases.db import BaseDatos
from cmrg_bases.errores import ErrorEstructura, ErrorTransitorio, OperadorRequerido
from cmrg_bases.motor import Motor
from cmrg_bases.organizar import construir_vistas, generar_indice

from .conftest import GUIONES, docx_bytes, pdf_bytes, zip_bytes


def correr(settings, **kw):
    motor = Motor(settings)
    resumen = asyncio.run(motor.correr(**kw))
    return motor, resumen


def encolar(settings, portal, numero, **kw):
    db = BaseDatos(settings.db_path)
    Cola(db, settings.reintentos).encolar(portal, numero, **kw)
    db.cerrar()


def guion_expediente(contenidos: dict[str, bytes], fecha="2026-12-15"):
    """Conector típico: lista documentos, salta los ya verificados y baja el resto."""
    llamadas = {"descargas": 0}

    async def guion(ref, s):
        inventario = [DocEsperado("Publicación", n, fecha=fecha) for n in contenidos]
        if s.sin_cambios(s.huella(inventario, len(inventario))):
            return Resultado(len(inventario), len(inventario), {}, inventario, sin_cambios=True)
        s.registrar_inventario(inventario)
        for d in inventario:
            if s.ya_verificado(d):
                continue
            llamadas["descargas"] += 1
            await s.guardar(Captura(contenido=contenidos[d.nombre]), d)
        return Resultado(len(inventario), s.contar_verificados(inventario),
                         {"titulo": "Servicio de mantenimiento eléctrico", "dependencia": "CFE"}, inventario)

    return guion, llamadas


def test_expediente_completo_zip_vistas_e_indice(settings):
    guion, llamadas = guion_expediente({
        "01 Convocatoria.pdf": pdf_bytes("conv"),
        "Anexos.zip": zip_bytes({"10 Anexo Tecnico.pdf": pdf_bytes("at"), "formatos/Formato A.docx": docx_bytes()}),
    })
    GUIONES["N-1"] = guion
    encolar(settings, "falso_a", "N-1")
    motor, resumen = correr(settings)
    assert resumen == {"COMPLETO": 1}

    op = motor.db.buscar_oportunidad("falso_a", "N-1")
    assert (op["estado_expediente"], op["docs_esperados"], op["docs_obtenidos"]) == ("COMPLETO", 2, 2)
    assert (op["estado"], op["unidad"], op["especialidad"]) == ("COL", "MANZANILLO", "ELECTRICO")
    docs = {d["nombre"]: d for d in motor.db.documentos(op["id"])}
    assert docs["Formato A.docx"]["ruta_en_zip"] == "formatos/Formato A.docx"
    assert docs["10 Anexo Tecnico.pdf"]["tipo_documento"] == "ANEXO_TECNICO"
    assert all(d["estado"] == "VERIFICADO" for d in docs.values())

    r = construir_vistas(settings, motor.db)
    carpeta = settings.datos / "vistas" / "MANZANILLO" / "COL" / "ELECTRICO" / "falso_a" / "N-1"
    assert (carpeta / "CONVOCATORIA" / "01 Convocatoria.pdf").exists()
    assert (carpeta / "ANEXO_TECNICO" / "10 Anexo Tecnico.pdf").exists()
    assert (carpeta / "ANEXO" / "formatos" / "Formato A.docx").exists()
    assert not list(carpeta.rglob("Anexos.zip"))  # el ZIP no se duplica si se extrajo
    assert r.archivos == 3
    assert generar_indice(settings, motor.db).exists()

    manifiestos = list((settings.datos / "manifiestos").rglob("*.json"))
    assert manifiestos and json.loads(manifiestos[0].read_text(encoding="utf-8"))["trabajo"]["resultado"] == "COMPLETO"

    # Segunda corrida: mismo inventario -> no se descarga nada.
    encolar(settings, "falso_a", "N-1")
    _, resumen = correr(settings)
    assert resumen == {"SIN_CAMBIOS": 1} and llamadas["descargas"] == 2


def test_documento_modificado_crea_version(settings):
    contenidos = {"Convocatoria.pdf": pdf_bytes("v1")}
    GUIONES["N-2"], _ = guion_expediente(contenidos, fecha="2026-12-15")
    encolar(settings, "falso_a", "N-2")
    correr(settings)
    # El portal publica una nueva versión con otra fecha.
    GUIONES["N-2"], _ = guion_expediente({"Convocatoria.pdf": pdf_bytes("v2")}, fecha="2026-12-20")
    encolar(settings, "falso_a", "N-2")
    motor, resumen = correr(settings)
    assert resumen == {"COMPLETO": 1}
    op = motor.db.buscar_oportunidad("falso_a", "N-2")
    doc = motor.db.documentos(op["id"])[0]
    assert doc["version"] == 2
    tipos = [e["tipo"] for e in motor.db.eventos(op["id"])]
    assert "DOCUMENTO_MODIFICADO" in tipos and "CAMBIO_INVENTARIO" in tipos
    assert op["cambio_detectado"]


def test_transitorio_se_reintenta_y_luego_completa(settings):
    intentos = {"n": 0}
    guion_ok, _ = guion_expediente({"a.pdf": pdf_bytes()})

    async def guion(ref, s):
        intentos["n"] += 1
        if intentos["n"] == 1:
            raise ErrorTransitorio("portal lento")
        return await guion_ok(ref, s)

    GUIONES["N-3"] = guion
    encolar(settings, "falso_a", "N-3")
    motor, resumen = correr(settings)
    assert resumen == {"REINTENTO": 1}
    _, resumen = correr(settings, continuo=True, espera_max_s=0.5)
    assert resumen == {"COMPLETO": 1} and intentos["n"] == 2


def test_parcial_baja_solo_lo_que_falta(settings):
    estado = {"falla": True}
    llamadas = []

    async def guion(ref, s):
        inv = [DocEsperado("G", "a.pdf"), DocEsperado("G", "b.pdf")]
        s.registrar_inventario(inv)
        for d in inv:
            if s.ya_verificado(d):
                continue
            llamadas.append(d.nombre)
            if d.nombre == "b.pdf" and estado["falla"]:
                s.error_documento(d, ErrorTransitorio("sin evento de descarga"))
                continue
            await s.guardar(Captura(contenido=pdf_bytes(d.nombre)), d)
        return Resultado(2, s.contar_verificados(inv), {}, inv)

    GUIONES["N-4"] = guion
    encolar(settings, "falso_a", "N-4")
    motor, resumen = correr(settings)
    assert resumen == {"REINTENTO": 1}
    assert motor.db.buscar_oportunidad("falso_a", "N-4")["estado_expediente"] == "PARCIAL"
    estado["falla"] = False
    _, resumen = correr(settings, continuo=True, espera_max_s=0.5)
    assert resumen == {"COMPLETO": 1}
    assert llamadas == ["a.pdf", "b.pdf", "b.pdf"]  # a.pdf no se volvió a bajar


def test_operador_y_estructura(settings):
    async def captcha(ref, s):
        raise OperadorRequerido("captcha sin resolver")

    async def cambio(ref, s):
        raise ErrorEstructura("la tabla cambió")

    GUIONES["N-5"], GUIONES["N-6"] = captcha, cambio
    encolar(settings, "falso_a", "N-5")
    encolar(settings, "falso_b", "N-6")
    motor, resumen = correr(settings)
    assert resumen == {"ESPERANDO_OPERADOR": 1, "FALLIDO": 1}
    t = {r["numero"]: r for r in motor.cola.listar()}
    assert t["N-5"]["estado"] == "ESPERANDO_OPERADOR" and t["N-5"]["intentos"] == 0
    assert t["N-6"]["error_codigo"] == "ESTRUCTURA"


def test_concurrencia_por_portal_y_entre_portales(settings):
    activos = {"falso_a": 0, "falso_b": 0, "total": 0}
    maximos = {"falso_a": 0, "falso_b": 0, "total": 0}

    def guion_lento(portal):
        async def guion(ref, s):
            activos[portal] += 1
            activos["total"] += 1
            for k in (portal, "total"):
                maximos[k] = max(maximos[k], activos[k])
            await asyncio.sleep(0.2)
            activos[portal] -= 1
            activos["total"] -= 1
            await s.guardar(Captura(contenido=pdf_bytes(ref.numero)), DocEsperado("G", f"{ref.numero}.pdf"))
            return Resultado(None, 1, {}, [])
        return guion

    for portal in ("falso_a", "falso_b"):
        for i in range(3):
            numero = f"{portal}-{i}"
            GUIONES[numero] = guion_lento(portal)
            encolar(settings, portal, numero)
    _, resumen = correr(settings)
    assert resumen == {"VERIFICADO_SIN_CONTEO": 6}
    assert maximos["falso_a"] == 1 and maximos["falso_b"] == 1  # cupo por portal
    assert maximos["total"] == 2                               # ambos portales en paralelo


def test_candado_impide_dos_motores(settings):
    import pytest

    from cmrg_bases.errores import ErrorConfiguracion
    from cmrg_bases.motor import CandadoProceso

    with CandadoProceso(Path(settings.datos) / ".motor.lock"):
        with pytest.raises(ErrorConfiguracion):
            with CandadoProceso(Path(settings.datos) / ".motor.lock"):
                pass
