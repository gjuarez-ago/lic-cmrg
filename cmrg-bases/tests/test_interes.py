"""Búsquedas guardadas y servidor MCP."""
from __future__ import annotations

import asyncio
import json
import sqlite3
import subprocess
import sys
from datetime import datetime, timedelta, timezone

import pytest

from cmrg_bases import autopiloto as ap
from cmrg_bases import interes as it
from cmrg_bases.db import BaseDatos, ahora
from cmrg_bases.errores import ErrorConfiguracion


@pytest.fixture
def db(settings):
    base = BaseDatos(settings.db_path)
    yield base
    base.cerrar()


def alta(db, numero, titulo, dias=10, estado="COL", hay_bases=True, **req):
    op = db.asegurar_oportunidad("falso_a", numero, None)
    db.actualizar_oportunidad(op, titulo=titulo, estado=estado, especialidad="MANTENIMIENTO",
                              fecha_limite=f"{datetime.now(ap.CDMX) + timedelta(days=dias):%d/%m/%Y %H:%M} hrs")
    leer(db, op, hay_bases, **req)
    return op


def leer(db, op, hay_bases=True, **req):
    items = [{"clave": k, "nombre": k, "encontrado": True, "valor": v, "citas": []} for k, v in req.items()]
    db.cx.execute("INSERT OR REPLACE INTO requisitos VALUES (?, 'h', ?, ?)",
                  (op, json.dumps({"items": items, "hay_bases": hay_bases}), ahora()))


def ver(settings, db, **c):
    return {r.op["numero"]: r for r in it.buscar(settings, db, it.validar(settings, c))}


def test_criterios_de_texto_estado_y_plazo(settings, db):
    alta(db, "P-1", "Servicio de PINTURA en oficinas")
    alta(db, "P-2", "Pintura de tanques", estado="YUC")
    alta(db, "P-3", "Repintura menor", dias=2)
    alta(db, "P-4", "Pintura vencida", dias=-1)
    r = ver(settings, db, palabras=["pintur"], estados=["Colima"], excluir=["tanque"], dias_minimos=5)
    assert {n: x.veredicto for n, x in r.items()} == {"P-1": it.CUMPLE, "P-2": it.NO_CUMPLE, "P-3": it.NO_CUMPLE}
    assert len(r["P-2"].fallas) == 2 and any("quedan 2 días" in f for f in r["P-3"].fallas)


def test_lo_desconocido_es_duda_y_nunca_cumple(settings, db):
    alta(db, "A", "x", capital="$1,000,000.00", experiencia="18 meses", contratos="3 contratos", repse="No aplica", anticipo="30%")
    alta(db, "B", "x", capital="$1,000,000.01", repse="Lo piden", anticipo="No dan")
    alta(db, "C", "x", capital="Según la partida (la primera: $5,000.00)", repse="Solo en ciertos casos")
    alta(db, "D", "x", hay_bases=False)
    r = ver(settings, db, capital_maximo=1_000_000, experiencia_maxima_anios=1.5, contratos_maximos=3,
            sin_repse=True, con_anticipo=True)
    assert r["A"].veredicto == it.CUMPLE
    assert r["B"].veredicto == it.NO_CUMPLE and len(r["B"].fallas) == 3
    assert r["C"].veredicto == it.POR_CONFIRMAR and any("Según la partida" in d for d in r["C"].dudas)
    assert len(r["D"].dudas) == 5 and all("faltan leer" in d for d in r["D"].dudas)
    assert list(r) == ["A", "C", "D", "B"]


def test_descartadas_en_el_visor_e_invitaciones(settings, db):
    alta(db, "A", "pintura")
    op = alta(db, "B", "pintura")
    db.actualizar_oportunidad(op, metadatos={"busqueda": {"Tipo de publicación": "INVITACIÓN A CUANDO MENOS TRES PERSONAS"}})
    cx = sqlite3.connect(settings.datos / "visor_decisiones.db")
    cx.execute("CREATE TABLE decision(portal, numero, estado)")
    cx.execute("INSERT INTO decision VALUES ('falso_a', 'A', 'NO_PARTICIPAMOS')")
    cx.commit()
    cx.close()
    r = ver(settings, db, palabras=["pintura"])
    assert list(r) == ["B"] and r["B"].veredicto == it.NO_CUMPLE


@pytest.mark.parametrize("malo", [{}, {"estados": ["Narnia"]}, {"especialidades": ["x"]}, {"palabras": [" "]},
                                  {"capital_maximo": -1}, {"capital_maximo": True}, {"nuevo": 1}, {"portales": ["x"]}])
def test_criterios_que_no_se_entienden_se_rechazan(settings, malo):
    with pytest.raises(ErrorConfiguracion):
        it.validar(settings, malo)


def test_guardar_revisar_una_vez_y_cambiar(settings, db):
    op = alta(db, "A", "Pintura", capital=None)
    alta(db, "Z", "Otra cosa")
    it.guardar(settings, db, "Pintura Colima", {"palabras": ["pintura"], "capital_maximo": 5000})
    assert ["por confirmar" in x for x in it.revisar(settings, db)] == [True]
    assert it.revisar(settings, db) == []
    leer(db, op, capital="$1,000.00")                      # se aclaró: vuelve a avisar
    assert [x.endswith("- cumple") for x in it.revisar(settings, db)] == [True]
    assert it.revisar(settings, db) == []
    it.guardar(settings, db, "pintura colima", {"palabras": ["otra"]})
    assert len(it.guardadas(db)) == 1 and "Z" in it.revisar(settings, db)[0]
    it.guardar(settings, db, "Pintura Colima", {"palabras": ["pintura"]}, activa=False)
    assert it.revisar(settings, db) == []
    it.borrar(db, "PINTURA COLIMA")
    assert it.guardadas(db) == []


def test_avisa_si_pide_un_estado_sin_cobertura(settings):
    assert "SON" in it.avisos(settings, it.validar(settings, {"estados": ["Sonora", "Colima"]}))[0]


def test_informe_del_autopiloto():
    inf = ap.Informe(interesantes=["[Pintura] A"])
    assert "LICITACIONES QUE TE INTERESAN:\n  - [Pintura] A" in inf.texto()


def test_servidor_mcp_de_verdad(settings, db):
    """Proceso aparte y cliente oficial: así se nota si algo ensucia la salida estándar."""
    from mcp import Client, StdioServerParameters
    from mcp.client.stdio import stdio_client

    alta(db, "A-1", "Pintura de oficinas", capital="$1,000.00")

    async def charla():
        p = StdioServerParameters(command=sys.executable, args=["-m", "cmrg_bases", "--config",
                                                                str(settings.base / "settings.yaml"), "mcp"])
        async with Client(stdio_client(p)) as c:
            nombres = {t.name for t in (await c.list_tools()).tools}
            r = await c.call_tool("guardar_busqueda", {"nombre": "Pintura", "palabras": ["pintura"], "capital_maximo": 5000})
            assert not r.is_error, r
            b = await c.call_tool("buscar_licitaciones", {"busqueda": "pintura"})
            v = await c.call_tool("ver_licitacion", {"numero": "a-1"})
            mal = await c.call_tool("buscar_licitaciones", {"estados": ["Narnia"]})
            return nombres, b, v, mal

    nombres, b, v, mal = asyncio.run(asyncio.wait_for(charla(), 60))
    assert nombres == {"buscar_licitaciones", "guardar_busqueda", "listar_busquedas", "borrar_busqueda", "ver_licitacion",
                       "leer_documento"}
    d = json.loads(b.content[0].text)
    assert d["total"]["CUMPLE"] == 1 and d["licitaciones"][0]["numero"] == "A-1"
    assert json.loads(v.content[0].text)["requisitos"][0]["valor"] == "$1,000.00"
    assert mal.is_error and "Narnia" in mal.content[0].text
    assert it.obtener(db, "Pintura")["criterios"] == {"palabras": ["pintura"], "capital_maximo": 5000}


def pedir(settings, pedido) -> dict:
    """Como lo hace el visor: otro proceso, JSON en UTF-8 por la entrada y la salida."""
    p = subprocess.run([sys.executable, "-m", "cmrg_bases", "--config", str(settings.base / "settings.yaml"), "busquedas-json"],
                       input=pedido if isinstance(pedido, bytes) else json.dumps(pedido, ensure_ascii=False).encode(),
                       capture_output=True, timeout=60)
    assert p.returncode == 0, p.stderr
    return json.loads(p.stdout.decode("utf-8"))


def test_puente_del_visor(settings, db):
    alta(db, "A", "Señalización y pintura")
    c = {"palabras": ["señal"]}
    assert pedir(settings, {"accion": "probar", "criterios": c})["total"]["CUMPLE"] == 1
    assert it.guardadas(db) == []
    assert pedir(settings, {"accion": "guardar", "nombre": "Señales", "criterios": c}) == {}
    v = pedir(settings, {"accion": "ver"})
    assert v["busquedas"][0]["nombre"] == "Señales" and v["busquedas"][0]["licitaciones"][0]["numero"] == "A"
    assert v["opciones"]["estados"] == ["COL", "JAL", "YUC", "CAM"]
    assert "No se entendió" in pedir(settings, b"{")["error"]


def test_atender_nombres_y_errores(settings, db):
    def g(nombre, original=None, activa=True, **c):
        return it.atender(settings, db, {"accion": "guardar", "nombre": nombre, "original": original, "activa": activa,
                                         "criterios": c or {"palabras": ["x"]}})
    g("Uno")
    g("Dos")
    for mal in (lambda: g("uno"), lambda: g("DOS", original="Uno"), lambda: g("Tres", original="Nada"), lambda: g(" "),
                lambda: g("Tres", estados=["Narnia"]), lambda: it.atender(settings, db, {"accion": "x", "nombre": "a"}),
                lambda: it.atender(settings, db, {"accion": "probar"}), lambda: g("Uno 2", original="Uno", capital_maximo=-1)):
        with pytest.raises(ErrorConfiguracion):
            mal()
    g("Uno bis", original="Uno", activa=False)
    assert [(b["nombre"], b["activa"]) for b in it.guardadas(db)] == [("Dos", True), ("Uno bis", False)]
    it.atender(settings, db, {"accion": "borrar", "nombre": "Dos"})
    assert len(it.guardadas(db)) == 1


def test_el_puente_no_carga_el_navegador():
    r = subprocess.run([sys.executable, "-c", "import sys, cmrg_bases.cli, cmrg_bases.interes; print('playwright' in sys.modules)"],
                       capture_output=True, text=True)
    assert r.stdout.strip() == "False", r.stderr
