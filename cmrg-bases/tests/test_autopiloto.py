"""Autopiloto: urgencia, vencidos, sesión caducada y pasada completa sin navegador."""
from __future__ import annotations

import json
import sys
from datetime import datetime, timedelta, timezone

import pytest

from cmrg_bases import autopiloto as ap
from cmrg_bases.busqueda import Hallazgo
from cmrg_bases.conectores.base import DocEsperado, Resultado
from cmrg_bases.conectores.util import Captura
from cmrg_bases.config import cargar
from cmrg_bases.errores import ErrorEstructura, SesionCaducada
from cmrg_bases.guardia import CDMX
from cmrg_bases.motor import Motor

from .conftest import GUIONES, escribir_config, pdf_bytes

FMT = "%d/%m/%Y %H:%M"


def _h(numero, dias, portal="falso_a"):
    fecha = (datetime.now(CDMX) + timedelta(days=dias)).strftime(FMT)
    return Hallazgo(portal, numero, "COL", "Colima", titulo="Mantenimiento eléctrico", apertura=fecha,
                    crudo={ap.CAMPO_APERTURA: fecha})


async def _ok(ref, s):
    inv = [DocEsperado("G", "a.pdf")]
    s.registrar_inventario(inv)
    await s.guardar(Captura(contenido=pdf_bytes(ref.numero)), inv[0])
    return Resultado(1, s.contar_verificados(inv), {}, inv)


def _trabajo(motor, numero):
    return motor.db.cx.execute("SELECT * FROM trabajo WHERE numero = ? ORDER BY id DESC", (numero,)).fetchone()


@pytest.fixture
def con_sesion(tmp_path):
    s = cargar(escribir_config(tmp_path, {"falso_a": {"sesion_guardada": True}, "falso_b": {}}))
    ruta = s.ruta_sesion("falso_a")
    ruta.parent.mkdir(parents=True)
    ruta.write_text(json.dumps({"storage_state": {}}), encoding="utf-8")
    return s


@pytest.fixture
def busqueda(monkeypatch):
    datos = {}

    async def falsa(portal, estados, clasificador, errores=None, diagnostico=None):
        r = datos.get(portal.codigo, [])
        if isinstance(r, Exception):
            raise r
        return r

    monkeypatch.setattr(ap, "buscar", falsa)
    monkeypatch.setattr(ap, "CON_BUSQUEDA", ("falso",))
    return datos


def test_fechas_y_prioridad():
    m = datetime(2026, 12, 24, 10, 0, tzinfo=CDMX)
    assert ap.fecha_apertura("28/12/2026 11:00") == datetime(2026, 12, 28, 11, 0, tzinfo=CDMX)
    assert ap.fecha_apertura("23/12/2026 10:00 hrs") == datetime(2026, 12, 23, 10, 0, tzinfo=CDMX)  # CFE
    assert ap.fecha_apertura("24/12/2026") > m
    assert ap.fecha_apertura("") is None and ap.fecha_apertura("por definir") is None
    p = [ap.prioridad(m + timedelta(days=d), u, m) for d, u in ((1, False), (4, True), (4, False), (90, True))]
    assert p == sorted(p, reverse=True) and len(set(p)) == 4
    assert max(p) < ap.PRIORIDAD_MANUAL


def test_retira_vencidos_pero_no_lo_manual(settings):
    motor = Motor(settings)
    portal = settings.portal("falso_a")
    for h in (_h("VENCIDO", -1), _h("VIGENTE", 3), _h("MANUAL", -1), _h("CON-URL", -1)):
        ap.registrar_hallazgo(motor, portal, h)
    motor.cola.encolar("falso_a", "MANUAL", None, 100)
    motor.cola.encolar("falso_a", "CON-URL", "https://ejemplo.test/x")
    assert ap.retirar_vencidos(motor) == 1
    assert [_trabajo(motor, n)["estado"] for n in ("VENCIDO", "VIGENTE", "MANUAL", "CON-URL")] == [
        "CANCELADO", "PENDIENTE", "PENDIENTE", "PENDIENTE"]


def test_fallido_no_se_reencola_el_mismo_dia(settings):
    motor = Motor(settings)
    portal = settings.portal("falso_a")
    assert ap.encolar_hallazgos(motor, portal, [_h("N", 5)]) == 1
    motor.cola.terminar(_trabajo(motor, "N")["id"], "FALLIDO")
    assert ap.encolar_hallazgos(motor, portal, [_h("N", 5)]) == 0
    manana = datetime.now(timezone.utc) + timedelta(days=1)
    assert ap.encolar_hallazgos(motor, portal, [_h("N", 5)], manana) == 1


def test_pasada_completa_por_urgencia(settings, busqueda):
    orden = []

    async def guion(ref, s):
        orden.append(ref.numero)
        return await _ok(ref, s)

    GUIONES.update({"LEJOS": guion, "PRONTO": guion})
    busqueda["falso_a"] = [_h("LEJOS", 20), _h("PRONTO", 2)]
    busqueda["falso_b"] = ErrorEstructura("cambió el portal")  # no detiene a falso_a
    inf = ap.ejecutar(settings, notificar=False)
    assert orden == ["PRONTO", "LEJOS"]
    assert inf.descargados == 2 and inf.nuevos == 2
    assert len(inf.errores) == 1 and "cambió el portal" in inf.errores[0]
    assert (settings.datos / "indice_expedientes.xlsx").exists()
    assert "descargados: 2" in (settings.datos / "autopiloto_ultimo.txt").read_text(encoding="utf-8")
    # Segunda pasada: lo completo no se vuelve a pedir.
    assert ap.ejecutar(settings, notificar=False).nuevos == 0 and len(orden) == 2


@pytest.mark.skipif(sys.platform != "win32", reason="solo Windows")
def test_pc_despierta_solo_durante_la_pasada(settings, busqueda, monkeypatch):
    despierta = ap.ES_CONTINUOUS | ap.ES_SYSTEM_REQUIRED | ap.ES_DISPLAY_REQUIRED
    vistos = []

    async def espia(motor, inf, hasta):
        # Windows devuelve el estado anterior: así se comprueba el real, no una simulación.
        vistos.append(ap._estado_energia(despierta))
        raise RuntimeError("falla a media pasada")

    monkeypatch.setattr(ap, "_pasada", espia)
    assert ap.ejecutar(settings, notificar=False).errores
    assert vistos == [despierta]
    assert ap._estado_energia(ap.ES_CONTINUOUS) == ap.ES_CONTINUOUS  # se liberó aun con el fallo


def _expediente(archivos):
    async def guion(ref, s):
        inv = [DocEsperado("G", n) for n in archivos]
        if s.sin_cambios(s.huella(inv, len(inv))):
            return Resultado(len(inv), len(inv), {}, inv, sin_cambios=True)
        s.registrar_inventario(inv)
        for d in inv:
            if not s.ya_verificado(d):
                await s.guardar(Captura(contenido=pdf_bytes(d.nombre)), d)
        return Resultado(len(inv), s.contar_verificados(inv), {}, inv)
    return guion


def _envejecer(settings, horas=48):
    t = (datetime.now(timezone.utc) - timedelta(hours=horas)).isoformat(timespec="milliseconds")
    db = Motor(settings).db
    db.cx.execute("UPDATE oportunidad SET ultima_revision = ?, cambio_detectado = NULL", (t,))
    db.cx.execute("UPDATE trabajo SET creado = ?", (t,))


def test_adenda_en_expediente_completo(settings, busqueda):
    archivos = ["conv.pdf"]
    GUIONES["N"] = _expediente(archivos)
    busqueda["falso_a"] = [_h("N", 10)]
    inf = ap.ejecutar(settings, notificar=False)
    assert inf.descargados == 1 and not inf.cambios
    assert ap.ejecutar(settings, notificar=False).revisiones == 0  # recién revisado
    _envejecer(settings)
    inf = ap.ejecutar(settings, notificar=False)  # toca revisar, sin novedades
    assert (inf.revisiones, inf.resultados, inf.cambios) == (1, {"SIN_CAMBIOS": 1}, [])
    _envejecer(settings)
    archivos.append("adenda.pdf")
    inf = ap.ejecutar(settings, notificar=False)
    assert inf.revisiones == 1 and len(inf.cambios) == 1 and "N" in inf.cambios[0]
    op = Motor(settings).db.buscar_oportunidad("falso_a", "N")
    assert (op["estado_expediente"], op["docs_obtenidos"]) == ("COMPLETO", 2)


def test_cambio_de_fecha_se_revisa_ya_y_se_avisa(settings, busqueda):
    GUIONES["N"] = _expediente(["conv.pdf"])
    busqueda["falso_a"] = [_h("N", 5)]
    ap.ejecutar(settings, notificar=False)
    busqueda["falso_a"] = [_h("N", 9)]
    inf = ap.ejecutar(settings, notificar=False)
    assert inf.revisiones == 1 and "apertura pasó de" in inf.cambios[0]


def test_revisiones_no_se_comen_el_limite(tmp_path, busqueda):
    s = cargar(escribir_config(tmp_path, {"falso_a": {"proteccion": {"limite_diario": 6}}}))
    hs = [_h(f"N{i}", 10) for i in range(5)]
    GUIONES.update({h.numero: _expediente(["a.pdf"]) for h in hs})
    busqueda["falso_a"] = hs
    assert ap.ejecutar(s, notificar=False).descargados == 5
    _envejecer(s)
    motor, portal = Motor(s), s.portal("falso_a")
    assert ap.encolar_revisiones(motor, portal, hs)[0] == 2
    assert ap.encolar_revisiones(motor, portal, hs)[0] == 0


def test_pasada_cortada_y_tiempo_maximo(settings, busqueda, monkeypatch):
    GUIONES["N"] = _ok
    busqueda["falso_a"] = [_h("N", 3)]
    marca = settings.datos / "autopiloto_en_curso.txt"
    marca.parent.mkdir(parents=True, exist_ok=True)
    marca.write_text("24/12/2026 09:00", encoding="utf-8")
    monkeypatch.setattr(ap, "DURACION_MAX", timedelta(0))
    inf = ap.ejecutar(settings, notificar=False)
    assert inf.descargados == 0 and not marca.exists()
    assert any("24/12/2026 09:00" in n for n in inf.notas) and any("tiempo máximo" in n for n in inf.notas)
    monkeypatch.undo()
    monkeypatch.setattr(ap, "CON_BUSQUEDA", ())
    assert ap.ejecutar(settings, notificar=False).descargados == 1


def test_sin_sesion_se_omite_y_avisa(tmp_path, busqueda, monkeypatch):
    s = cargar(escribir_config(tmp_path, {"falso_a": {"sesion_guardada": True}, "falso_b": {}}))
    avisos = []
    monkeypatch.setattr(ap, "avisar", lambda t, x: avisos.append((t, x)))
    GUIONES["B"] = _ok
    busqueda.update(falso_a=[_h("A", 2)], falso_b=[_h("B", 2, "falso_b")])
    inf = ap.ejecutar(s)
    assert inf.descargados == 1 and len(inf.atencion) == 1
    assert _trabajo(Motor(s), "A")["estado"] == "PENDIENTE"
    assert len(avisos) == 1 and "atención" in avisos[0][0]


def test_sesion_caducada_no_insiste_y_se_reanuda_al_entrar(con_sesion, busqueda):
    llamadas = []

    async def caducada(ref, s):
        llamadas.append(ref.numero)
        raise SesionCaducada("caducó")

    GUIONES["A"] = caducada
    busqueda["falso_a"] = [_h("A", 5)]
    inf = ap.ejecutar(con_sesion, notificar=False)
    assert llamadas == ["A"] and len(inf.atencion) == 1
    # Aunque el freno venza, no se insiste con la misma sesión.
    motor = Motor(con_sesion)
    motor.guardia.liberar("falso_a")
    inf = ap.ejecutar(con_sesion, notificar=False)
    assert llamadas == ["A"] and len(inf.atencion) == 1
    # La persona vuelve a entrar: el pendiente se reanuda solo.
    ap.registrar_inicio_sesion(con_sesion, "falso_a")
    GUIONES["A"] = _ok
    inf = ap.ejecutar(con_sesion, notificar=False)
    assert inf.descargados == 1 and not inf.atencion


def test_invitaciones_no_se_encolan(tmp_path, busqueda, monkeypatch):
    s = cargar(escribir_config(tmp_path, {"cmx": {"conector": "comprasmx"}}))
    monkeypatch.setattr(ap, "CON_BUSQUEDA", ("comprasmx",))
    monkeypatch.setattr(ap, "DURACION_MAX", timedelta(0))  # solo buscar y encolar
    lic, inv = _h("LIC", 5, "cmx"), _h("INV", 5, "cmx")
    lic.crudo["Tipo de publicación"] = "LICITACIÓN PÚBLICA"
    inv.crudo["Tipo de publicación"] = "INVITACIÓN A CUANDO MENOS TRES PERSONAS"
    busqueda["cmx"] = [inv, lic]
    inf = ap.ejecutar(s, notificar=False)
    assert inf.nuevos == 1 and _trabajo(Motor(s), "INV") is None
    assert any("INV" in n and "invitación" in n for n in inf.notas)


@pytest.mark.parametrize("fallas, llega", [(1, True), (2, False)])
def test_busqueda_se_repite_una_sola_vez(settings, monkeypatch, fallas, llega):
    import asyncio
    from contextlib import asynccontextmanager
    from dataclasses import replace
    from unittest.mock import MagicMock

    from cmrg_bases import busqueda as b

    intentos = []

    async def funcion(page, portal, estado, clasificador, limitador):
        intentos.append(estado)
        if len(intentos) <= fallas:
            raise ErrorEstructura("filtro vacío")
        return [_h("N", 3)]

    class Pool:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *_):
            pass

        @asynccontextmanager
        async def contexto(self, **_):
            class Ctx:
                async def new_page(self):
                    return MagicMock()
            yield Ctx()

    monkeypatch.setattr(b, "PoolNavegador", Pool)
    monkeypatch.setattr(b, "_buscar_cfe", funcion)
    portal = replace(settings.portal("falso_a"), conector="cfe")
    if llega:
        assert len(asyncio.run(b.buscar(portal, ["COL"], None))) == 1
    else:
        with pytest.raises(ErrorEstructura):
            asyncio.run(b.buscar(portal, ["COL"], None))
    assert len(intentos) == 2
    # Con lista de errores, la entidad que falla no detiene a las demás.
    intentos.clear()
    errores = []
    r = asyncio.run(b.buscar(portal, ["COL", "JAL"], None, errores))
    assert (len(r), len(errores)) == ((2, 0) if llega else (1, 1))


def test_requisitos_se_leen_en_la_pasada_y_un_fallo_no_la_tira(settings, busqueda, monkeypatch):
    busqueda["falso_a"] = [_h("R-1", 5)]
    GUIONES["R-1"] = _ok
    inf = ap.ejecutar(settings, notificar=False)  # proceso real aparte
    assert any(n.startswith("Requisitos: 1 expediente(s) leídos") for n in inf.notas), (inf.notas, inf.errores)

    class Caido:
        returncode, stdout, stderr = 3221225477, "", "se cerró de golpe"

    monkeypatch.setattr(ap.subprocess, "run", lambda *a, **k: Caido())
    inf = ap.ejecutar(settings, notificar=False)
    assert any("Lectura de requisitos incompleta" in e for e in inf.errores)
    assert any("Copia en R2" in n for n in inf.notas)  # lo que sigue sí se hizo
