"""Protecciones de uso: horario, límite diario, freno por fallos o bloqueo, candado de
botones y sesión amarrada al equipo."""
from __future__ import annotations

import asyncio
import json
from datetime import datetime, timedelta, timezone

import pytest

from cmrg_bases.config import cargar
from cmrg_bases.db import BaseDatos
from cmrg_bases.errores import ErrorConfiguracion
from cmrg_bases.guardia import CDMX, Guardia, cargar_proteccion

from .conftest import escribir_config

LUNES_10 = datetime(2026, 12, 21, 10, 0, tzinfo=CDMX)   # lunes
LUNES_20 = datetime(2026, 12, 21, 20, 0, tzinfo=CDMX)
SABADO_10 = datetime(2026, 12, 26, 10, 0, tzinfo=CDMX)

PROT = {"limite_diario": 3, "frenar_tras_fallos": 2,
        "horario": {"dias": ["lun", "mar", "mie", "jue", "vie"], "desde": "08:00", "hasta": "19:00"}}


def _guardia(tmp_path, prot=PROT):
    db = BaseDatos(tmp_path / "g.db")
    return Guardia(db, {"cmx": cargar_proteccion(prot, "prueba")}), db


def _ejecucion(db, portal, resultado, inicio: datetime, codigo=None):
    t = inicio.astimezone(timezone.utc).isoformat(timespec="milliseconds")
    cur = db.cx.execute(
        """INSERT INTO trabajo(portal, numero, estado, max_intentos, programado_en, creado, actualizado)
           VALUES (?, ?, 'COMPLETO', 3, ?, ?, ?)""", (portal, f"N-{t}", t, t, t))
    db.cx.execute(
        "INSERT INTO ejecucion(trabajo_id, intento, inicio, fin, resultado, error_codigo) VALUES (?, 1, ?, ?, ?, ?)",
        (cur.lastrowid, t, t, resultado, codigo))
    db.cx.commit()


def test_horario():
    h = cargar_proteccion(PROT, "x").horario
    assert h.abierto(LUNES_10)
    assert not h.abierto(LUNES_20) and not h.abierto(SABADO_10)
    # Sábado -> lunes 08:00; lunes 20:00 -> martes 08:00.
    assert h.siguiente_apertura(SABADO_10).astimezone(CDMX) == datetime(2026, 12, 28, 8, 0, tzinfo=CDMX)
    assert h.siguiente_apertura(LUNES_20).astimezone(CDMX) == datetime(2026, 12, 22, 8, 0, tzinfo=CDMX)


def test_config_invalida():
    with pytest.raises(ErrorConfiguracion):
        cargar_proteccion({"limite_diario": 0}, "x")
    with pytest.raises(ErrorConfiguracion):
        cargar_proteccion({"horario": {"desde": "19:00", "hasta": "08:00"}}, "x")
    with pytest.raises(ErrorConfiguracion):
        cargar_proteccion({"horario": {"dias": ["lunes", "xyz"]}}, "x")


def test_limite_diario_y_horario(tmp_path):
    g, db = _guardia(tmp_path)
    assert g.motivo_espera("cmx", LUNES_10) is None
    for i in range(3):
        _ejecucion(db, "cmx", "COMPLETO", LUNES_10 - timedelta(minutes=30 - i))
    assert "límite diario" in g.motivo_espera("cmx", LUNES_10)
    assert "fuera de horario" in g.motivo_espera("cmx", SABADO_10)
    # Otro portal no se ve afectado.
    assert g.motivo_espera("otro", LUNES_10) is None


def test_freno_por_fallos_seguidos_y_liberacion(tmp_path):
    g, db = _guardia(tmp_path, {"frenar_tras_fallos": 2})
    _ejecucion(db, "cmx", "COMPLETO", LUNES_10 - timedelta(minutes=10))
    _ejecucion(db, "cmx", "REINTENTO", LUNES_10 - timedelta(minutes=5))
    g.despues_de("cmx", "REINTENTO", "TRANSITORIO", "x")
    assert g.freno_vigente("cmx") is None  # 1 fallo: aún no
    _ejecucion(db, "cmx", "FALLIDO", LUNES_10 - timedelta(minutes=1))
    g.despues_de("cmx", "FALLIDO", "ESTRUCTURA", "y")
    assert g.freno_vigente("cmx") is not None
    assert "frenado" in g.motivo_espera("cmx")
    g.liberar("cmx")
    assert g.freno_vigente("cmx") is None
    g.despues_de("cmx", "FALLIDO", "ESTRUCTURA", "y")  # los fallos previos a liberar ya no cuentan
    assert g.freno_vigente("cmx") is None


@pytest.mark.parametrize("codigo", ["BLOQUEO", "CANDADO", "SESION"])
def test_freno_inmediato(tmp_path, codigo):
    g, _ = _guardia(tmp_path, {})
    g.despues_de("cmx", "FALLIDO", codigo, "detalle")
    freno = g.freno_vigente("cmx")
    assert freno is not None and freno["motivo"].startswith(codigo)


def test_config_real_protege_compras_mx(tmp_path):
    from .conftest import RAIZ

    settings = cargar(RAIZ / "config" / "settings.yaml")
    p = settings.portales["comprasmx"].proteccion
    assert p.limite_diario and p.horario and p.frenar_tras_fallos


def test_sesion_de_otro_equipo_no_se_usa(tmp_path, monkeypatch):
    from cmrg_bases import navegador

    ruta = tmp_path / "s.json"
    ruta.write_text(json.dumps({"storage_state": {"cookies": [], "origins": []}, "equipo": "OTRA-PC"}), encoding="utf-8")
    assert navegador.leer_estado_sesion(ruta) is None
    monkeypatch.setattr(navegador.socket, "gethostname", lambda: "OTRA-PC")
    assert navegador.leer_estado_sesion(ruta) is not None


# ---------------------------------------------------------------------- candado de botones
PAGINA = """<!doctype html><html><body>
<button id="agregar">Agregar a mis procedimientos</button>
<button id="buscar"> Buscar </button>
<i id="descargar" class="pi pi-download" ptooltip="Descargar documentos"></i>
<button id="vacio"></button>
<a id="anexos" role="button">ANEXOS</a>
<span class="p-dialog-header-close" id="cerrar"></span>
<table><tr><td class="p-link2" id="numero">LO-1-2026</td></tr></table>
<button id="mixto" title="Enviar proposición">Buscar</button>
</body></html>"""


def test_candado_de_botones():
    pytest.importorskip("playwright")
    from cmrg_bases.conectores.comprasmx_licitante import clic
    from cmrg_bases.errores import ErrorCandado

    async def prueba():
        from playwright.async_api import async_playwright

        async with async_playwright() as pw:
            try:
                b = await pw.chromium.launch()
            except Exception as e:  # noqa: BLE001
                pytest.skip(f"Chromium no disponible: {e}")
            page = await b.new_page()
            await page.set_content(PAGINA)
            resultados = {}
            for id_ in ("agregar", "buscar", "descargar", "vacio", "anexos", "cerrar", "numero", "mixto"):
                try:
                    await clic(page.locator(f"#{id_}"))
                    resultados[id_] = "ok"
                except ErrorCandado:
                    resultados[id_] = "bloqueado"
            await b.close()
            return resultados

    r = asyncio.run(prueba())
    assert r == {"agregar": "bloqueado", "buscar": "ok", "descargar": "ok", "vacio": "bloqueado",
                 "anexos": "ok", "cerrar": "ok", "numero": "ok", "mixto": "bloqueado"}
