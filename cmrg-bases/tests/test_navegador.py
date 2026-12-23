"""Pruebas con Chromium real contra un servidor HTTP local (sin tocar portales oficiales)."""
from __future__ import annotations

import asyncio
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from cmrg_bases.config import cargar
from cmrg_bases.conectores.util import capturar_archivo
from cmrg_bases.errores import ErrorTransitorio

from .conftest import escribir_config, pdf_bytes, zip_bytes

pytestmark = pytest.mark.navegador

INDICE = """<!doctype html><html><body>
<h1>Licitación LPE-COL-001-2026 Servicio de limpieza</h1>
<table><tr><th>Entidad Federativa</th><td>Colima</td></tr>
<tr><th>Dependencia</th><td>Secretaría de Prueba</td></tr></table>
<h3>Documentos de la convocatoria</h3>
<ul>
  <li><a href="/files/convocatoria.pdf">Convocatoria.pdf</a></li>
  <li><a href="/api/DescargarArchivo?id=7">Anexo técnico</a></li>
  <li><a href="/files/anexos.zip">Anexos</a></li>
</ul>
<h3>Junta de aclaraciones</h3>
<ul>
  <li><a href="/files/falta.pdf">Acta de junta.pdf</a></li>
  <li><a href="https://otro.test/externo.pdf">Externo.pdf</a></li>
  <li><a href="/otra-pagina.html">Otra página</a></li>
</ul>
</body></html>"""

HUELLA = """<!doctype html><html><body><script>
document.title = JSON.stringify({webdriver: navigator.webdriver, ua: navigator.userAgent,
  idiomas: navigator.languages});
</script></body></html>"""

DETALLE_CMX = """<!doctype html><html><body>
<div class="grid"><div class="col"><label class="font-bold">Dependencia o Entidad:</label><br>
<span>050GYR - INSTITUTO MEXICANO DEL SEGURO SOCIAL</span></div>
<div class="col"><label class="font-bold">Nombre del procedimiento de contratación:</label><br>
<span>ADQUISICIONES DE REFACCIONES</span></div>
<div class="col"><label class="font-bold">Entidad Federativa donde se llevará a cabo la contratación:</label><br>
<span>CAMPECHE</span></div>
<div class="col"><label class="font-bold">Fecha y hora de publicación:</label><br>
<label>08/12/2026 08:26</label></div>
<div class="col"><label class="font-bold">Campo vacío:</label><br></div>
<div class="col"><label class="font-bold">Fecha y hora de presentación y apertura de proposiciones:</label><br>
<label>23/12/2026 10:00</label></div></div>
</body></html>"""

LOGIN = """<!doctype html><html><body><script>
document.cookie = "token=abc123; path=/";
localStorage.setItem("perfil", "cmrg");
sessionStorage.setItem("jwt", "xyz789");
document.title = "ok";
</script></body></html>"""

LEER_SESION = """<!doctype html><html><body><script>
document.title = JSON.stringify({cookie: document.cookie, perfil: localStorage.getItem("perfil"),
  jwt: sessionStorage.getItem("jwt")});
</script></body></html>"""

CAPTURA = """<!doctype html><html><body>
<a id="adjunto" href="/files/adjunto.pdf">adjunto</a>
<a id="emergente" href="#" onclick="window.open('/inline/b.pdf'); return false;">ventana</a>
<a id="nada" href="#" onclick="return false;">nada</a>
</body></html>"""


class _Manejador(BaseHTTPRequestHandler):
    def log_message(self, *a):  # silencio
        pass

    def _enviar(self, codigo, cuerpo: bytes, tipo="text/html; charset=utf-8", extra=None):
        self.send_response(codigo)
        self.send_header("Content-Type", tipo)
        self.send_header("Content-Length", str(len(cuerpo)))
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(cuerpo)

    def do_GET(self):
        rutas = {
            "/index.html": (200, INDICE.encode(), "text/html; charset=utf-8", None),
            "/captura.html": (200, CAPTURA.encode(), "text/html; charset=utf-8", None),
            "/huella.html": (200, HUELLA.encode(), "text/html; charset=utf-8", None),
            "/login.html": (200, LOGIN.encode(), "text/html; charset=utf-8", None),
            "/leer_sesion.html": (200, LEER_SESION.encode(), "text/html; charset=utf-8", None),
            "/detalle_cmx.html": (200, DETALLE_CMX.encode(), "text/html; charset=utf-8", None),
            "/files/convocatoria.pdf": (200, pdf_bytes("conv"), "application/pdf", None),
            "/api/DescargarArchivo?id=7": (200, pdf_bytes("anexo"), "application/octet-stream",
                                          {"Content-Disposition": "attachment; filename*=UTF-8''Anexo%20t%C3%A9cnico.pdf"}),
            "/files/anexos.zip": (200, zip_bytes({"Formato 1.pdf": pdf_bytes("f1")}), "application/zip", None),
            "/files/adjunto.pdf": (200, pdf_bytes("adj"), "application/pdf",
                                   {"Content-Disposition": 'attachment; filename="adjunto.pdf"'}),
            "/inline/b.pdf": (200, pdf_bytes("inline"), "application/pdf", None),
        }
        if self.path == "/eco-cabeceras":
            import json
            eco = {"ua": self.headers.get("User-Agent", ""),
                   "accept_language": self.headers.get("Accept-Language", "")}
            self._enviar(200, json.dumps(eco).encode(), "application/json")
        elif self.path in rutas:
            self._enviar(*rutas[self.path])
        else:
            self._enviar(404, b"<html>no existe</html>")


@pytest.fixture(scope="module")
def servidor():
    srv = ThreadingHTTPServer(("127.0.0.1", 0), _Manejador)
    hilo = threading.Thread(target=srv.serve_forever, daemon=True)
    hilo.start()
    yield f"http://127.0.0.1:{srv.server_address[1]}"
    srv.shutdown()


@pytest.fixture(scope="module")
def chromium_disponible():
    async def probar():
        from playwright.async_api import async_playwright

        async with async_playwright() as pw:
            b = await pw.chromium.launch()
            await b.close()

    try:
        asyncio.run(probar())
    except Exception as e:  # noqa: BLE001
        pytest.skip(f"Chromium no disponible: {e}")


def test_capturar_archivo_por_las_tres_vias(servidor, chromium_disponible):
    async def prueba():
        from playwright.async_api import async_playwright

        async with async_playwright() as pw:
            b = await pw.chromium.launch()
            ctx = await b.new_context(accept_downloads=True)
            page = await ctx.new_page()
            await page.goto(f"{servidor}/captura.html")

            c1 = await capturar_archivo(page, page.locator("#adjunto").click, 10)
            assert c1.via == "descarga" and c1.nombre_sugerido == "adjunto.pdf"

            c2 = await capturar_archivo(page, page.locator("#emergente").click, 10)
            if c2.via == "respuesta":
                assert c2.contenido.startswith(b"%PDF")
            else:  # Chromium sin visor de PDF lo convierte en descarga
                assert c2.via == "descarga"
            assert len(ctx.pages) == 1  # la ventana emergente se cerró

            with pytest.raises(ErrorTransitorio):
                await capturar_archivo(page, page.locator("#nada").click, 1.5)
            await b.close()

    asyncio.run(prueba())


def test_conector_generico_de_extremo_a_extremo(tmp_path, servidor, chromium_disponible):
    from cmrg_bases.cola import Cola
    from cmrg_bases.motor import Motor

    cfg = escribir_config(tmp_path, {"estatal": {
        "conector": "generico", "url_base": "http://127.0.0.1/", "hosts_permitidos": ["127.0.0.1"],
        "permitir_http": True, "estado": "COL", "timeout_descarga_s": 10, "timeout_navegacion_s": 15,
        "enlaces": {"extensiones": ["pdf", "zip"], "patrones_href": [r"DescargarArchivo\?id=\d+"],
                    "agrupar_por_encabezado": True},
    }})
    settings = cargar(cfg)
    motor = Motor(settings)
    Cola(motor.db, settings.reintentos).encolar("estatal", "LPE-COL-001-2026", f"{servidor}/index.html")
    resumen = asyncio.run(motor.correr())
    assert resumen == {"REINTENTO": 1}  # falta.pdf da 404: parcial, se reintentará

    op = motor.db.buscar_oportunidad("estatal", "LPE-COL-001-2026")
    assert op["estado_expediente"] == "PARCIAL"
    assert (op["docs_esperados"], op["docs_obtenidos"]) == (4, 3)
    assert op["dependencia"] == "Secretaría de Prueba"
    assert (op["estado"], op["unidad"], op["especialidad"]) == ("COL", "MANZANILLO", "LIMPIEZA")

    docs = {d["nombre"]: d for d in motor.db.documentos(op["id"])}
    # El enlace sin extensión conserva su texto; el tipo real se decide por contenido.
    assert set(docs) == {"Convocatoria.pdf", "Anexo técnico", "Anexos.zip", "Formato 1.pdf", "Acta de junta.pdf"}
    assert docs["Convocatoria.pdf"]["grupo"] == "Documentos de la convocatoria"
    assert docs["Acta de junta.pdf"]["grupo"] == "Junta de aclaraciones"
    assert docs["Acta de junta.pdf"]["estado"] == "ERROR"
    assert docs["Formato 1.pdf"]["estado"] == "VERIFICADO"
    assert "Externo.pdf" not in docs  # otro dominio: ignorado


def test_sigilo_oculta_senales_de_automatizacion(servidor, chromium_disponible):
    import json

    from cmrg_bases.navegador import PoolNavegador

    async def huella(pool, sigilo):
        async with pool.contexto(visible=False, sigilo=sigilo) as ctx:
            page = await ctx.new_page()
            await page.goto(f"{servidor}/huella.html")
            datos = json.loads(await page.title())
            datos["http"] = await page.evaluate("async () => (await fetch('/eco-cabeceras')).json()")
            return datos

    async def prueba():
        async with PoolNavegador() as pool:
            normal = await huella(pool, sigilo=False)
            oculto = await huella(pool, sigilo=True)
            normal_otra_vez = await huella(pool, sigilo=False)
        return normal, oculto, normal_otra_vez

    normal, oculto, normal_otra_vez = asyncio.run(prueba())
    # Sin sigilo, Chromium oculto se delata.
    assert normal["webdriver"] is True and "HeadlessChrome" in normal["ua"]
    # Con sigilo, no.
    assert not oculto["webdriver"]
    assert "HeadlessChrome" not in oculto["ua"] and "Chrome/" in oculto["ua"]
    assert oculto["idiomas"][0] == "es-MX"
    # Las cabeceras HTTP cuentan lo mismo que JavaScript.
    assert "HeadlessChrome" not in oculto["http"]["ua"]
    assert oculto["http"]["accept_language"].startswith("es-MX")
    # Los navegadores con y sin sigilo no se mezclan dentro del mismo pool.
    assert normal_otra_vez["webdriver"] is True


def test_sigilo_en_config(tmp_path):
    from cmrg_bases.errores import ErrorConfiguracion

    base = {"conector": "generico", "url_base": "https://x.test/", "hosts_permitidos": ["x.test"]}
    assert cargar(escribir_config(tmp_path / "a", {"p": base})).portales["p"].sigilo is False
    assert cargar(escribir_config(tmp_path / "b", {"p": {**base, "sigilo": True}})).portales["p"].sigilo is True
    with pytest.raises(ErrorConfiguracion):
        cargar(escribir_config(tmp_path / "c", {"p": {**base, "sigilo": "si"}}))


def test_metadatos_con_etiqueta_salto_y_valor(servidor, chromium_disponible):
    """Estructura de Compras MX: <label>Etiqueta:</label><br><span>Valor</span>."""
    from cmrg_bases.conectores.util import extraer_metadatos

    async def prueba():
        from playwright.async_api import async_playwright

        async with async_playwright() as pw:
            b = await pw.chromium.launch()
            page = await (await b.new_context()).new_page()
            await page.goto(f"{servidor}/detalle_cmx.html")
            meta = await extraer_metadatos(page)
            await b.close()
            return meta

    meta = asyncio.run(prueba())
    assert meta["dependencia"] == "050GYR - INSTITUTO MEXICANO DEL SEGURO SOCIAL"
    assert meta["titulo"] == "ADQUISICIONES DE REFACCIONES"
    assert meta["estado"] == "CAMPECHE"
    assert meta["fecha_publicacion"] == "08/12/2026 08:26"
    assert meta["fecha_limite"] == "23/12/2026 10:00"
    assert "Campo vacío" not in meta["crudo"]  # sin valor no se inventa nada


def test_limitador_sortea_la_pausa_dentro_del_rango():
    import random

    from cmrg_bases.navegador import Limitador

    lim = Limitador(6, 10, azar=random.Random(7))
    valores = [lim.siguiente_intervalo() for _ in range(200)]
    assert all(6 <= v <= 10 for v in valores)
    assert len({round(v, 3) for v in valores}) > 150  # no es un ritmo fijo
    assert Limitador(2).siguiente_intervalo() == 2  # sin máximo: igual que antes


def test_pausa_max_en_config(tmp_path):
    from cmrg_bases.errores import ErrorConfiguracion

    base = {"conector": "generico", "url_base": "https://x.test/", "hosts_permitidos": ["x.test"], "pausa_s": 6}
    assert cargar(escribir_config(tmp_path / "a", {"p": base})).portales["p"].pausa_max_s is None
    assert cargar(escribir_config(tmp_path / "b", {"p": {**base, "pausa_max_s": 10}})).portales["p"].pausa_max_s == 10
    with pytest.raises(ErrorConfiguracion):
        cargar(escribir_config(tmp_path / "c", {"p": {**base, "pausa_max_s": 3}}))


def test_sesion_guardada_se_restaura(tmp_path, servidor, chromium_disponible):
    import json

    from cmrg_bases.navegador import (PoolNavegador, capturar_estado_sesion, escribir_estado_sesion,
                                      leer_estado_sesion)

    ruta = tmp_path / "sesiones" / "portal.json"

    async def prueba():
        async with PoolNavegador() as pool:
            async with pool.contexto(visible=False) as ctx:  # "inicio de sesión"
                page = await ctx.new_page()
                await page.goto(f"{servidor}/login.html")
                await page.wait_for_function("document.title === 'ok'")
                escribir_estado_sesion(ruta, await capturar_estado_sesion(ctx))
            async with pool.contexto(visible=False, estado_sesion=ruta) as ctx:  # trabajo posterior
                page = await ctx.new_page()
                await page.goto(f"{servidor}/leer_sesion.html")
                con = json.loads(await page.title())
            async with pool.contexto(visible=False) as ctx:  # otro portal, sin sesión
                page = await ctx.new_page()
                await page.goto(f"{servidor}/leer_sesion.html")
                sin = json.loads(await page.title())
        return con, sin

    con, sin = asyncio.run(prueba())
    assert con == {"cookie": "token=abc123", "perfil": "cmrg", "jwt": "xyz789"}
    assert sin == {"cookie": "", "perfil": None, "jwt": None}
    guardado = leer_estado_sesion(ruta)
    assert "guardado" in guardado and "password" not in json.dumps(guardado).lower()


def test_sesion_ilegible_no_rompe(tmp_path):
    from cmrg_bases.navegador import leer_estado_sesion

    roto = tmp_path / "roto.json"
    roto.write_text("{no es json", encoding="utf-8")
    assert leer_estado_sesion(roto) is None
    assert leer_estado_sesion(tmp_path / "no_existe.json") is None
