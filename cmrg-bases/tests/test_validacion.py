import io
import os
import zipfile
from pathlib import Path

import pytest

from cmrg_bases.config import LimitesArchivo
from cmrg_bases.errores import ArchivoRechazado, ErrorTransitorio
from cmrg_bases.validacion import extraer_zip, nombre_seguro, validar_archivo

from .conftest import RAIZ, docx_bytes, pdf_bytes, zip_bytes

LIM = LimitesArchivo()


def escribir(tmp_path: Path, nombre: str, datos: bytes) -> Path:
    p = tmp_path / nombre
    p.write_bytes(datos)
    return p


def test_pdf_valido(tmp_path):
    info = validar_archivo(escribir(tmp_path, "a.pdf", pdf_bytes()), LIM, "a.pdf")
    assert info.tipo == "pdf" and info.bytes > 0 and len(info.sha256) == 64


def test_pdf_truncado_es_transitorio(tmp_path):
    with pytest.raises(ErrorTransitorio):
        validar_archivo(escribir(tmp_path, "a.pdf", b"%PDF-1.4\nsin fin"), LIM, "a.pdf")


def test_html_en_lugar_de_archivo(tmp_path):
    with pytest.raises(ArchivoRechazado, match="HTML"):
        validar_archivo(escribir(tmp_path, "a.pdf", b"<!DOCTYPE html><html>Sesion expirada</html>"), LIM, "a.pdf")


def test_archivo_vacio_es_transitorio(tmp_path):
    with pytest.raises(ErrorTransitorio):
        validar_archivo(escribir(tmp_path, "a.pdf", b""), LIM, "a.pdf")


def test_tipo_por_contenido_no_por_extension(tmp_path):
    info = validar_archivo(escribir(tmp_path, "anexo.pdf", docx_bytes()), LIM, "anexo.pdf")
    assert info.tipo == "docx"
    assert "extension_publicada_pdf_contenido_docx" in info.advertencias


def test_zip_con_ruta_insegura(tmp_path):
    datos = zip_bytes({"../../fuera.pdf": pdf_bytes()})
    with pytest.raises(ArchivoRechazado, match="insegura"):
        validar_archivo(escribir(tmp_path, "x.zip", datos), LIM, "x.zip")


def test_zip_bomb(tmp_path):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("ceros.txt", b"\0" * (20 * 1024 * 1024))
    with pytest.raises(ArchivoRechazado, match="zip bomb"):
        validar_archivo(escribir(tmp_path, "x.zip", buf.getvalue()), LIM, "x.zip")


def test_tipo_no_permitido(tmp_path):
    lim = LimitesArchivo(tipos_permitidos=frozenset({"pdf"}))
    with pytest.raises(ArchivoRechazado, match="no permitido"):
        validar_archivo(escribir(tmp_path, "a.png", b"\x89PNG\r\n\x1a\n" + b"0" * 20), lim, "a.png")


def test_extraer_zip_anidado(tmp_path):
    interno = zip_bytes({"c.pdf": pdf_bytes("c")})
    externo = zip_bytes({"a.pdf": pdf_bytes("a"), "carpeta/b.docx": docx_bytes(), "interno.zip": interno,
                         "malo.pdf": b"%PDF-1.4 truncado"})
    ruta = escribir(tmp_path, "e.zip", externo)
    contador = iter(range(1000))
    miembros = extraer_zip(ruta, LIM, lambda: tmp_path / f"t{next(contador)}.part")
    por_ruta = {m.ruta: m for m in miembros}
    assert por_ruta["a.pdf"].info.tipo == "pdf"
    assert por_ruta["carpeta/b.docx"].info.tipo == "docx"
    assert por_ruta["interno.zip/c.pdf"].padre_ruta == "interno.zip"
    assert por_ruta["malo.pdf"].error and por_ruta["malo.pdf"].temporal is None


def test_nombres_cp850_se_decodifican(tmp_path):
    # zipfile solo escribe UTF-8 para no ASCII: se arma el ZIP con un nombre ASCII del
    # mismo largo y se sustituyen los bytes por los de CP850, como lo hace Windows.
    datos = zip_bytes({"licitaciXn.pdf": pdf_bytes()}).replace(b"licitaciXn.pdf", "licitación.pdf".encode("cp850"))
    miembros = extraer_zip(escribir(tmp_path, "x.zip", datos), LIM, lambda: tmp_path / "t.part")
    assert miembros[0].ruta == "licitación.pdf"


def test_nombre_seguro_windows():
    assert nombre_seguro('a<b>:c"d|e?.pdf') == "a_b__c_d_e_.pdf"
    assert nombre_seguro("CON") == "_CON"
    assert nombre_seguro("   ") == "SIN_DATO"
    largo = nombre_seguro("x" * 300 + ".pdf", 50)
    assert len(largo) == 50 and largo.endswith(".pdf")


# ZIP real de la prueba de concepto (no va en el repositorio). Por defecto, junto a cmrg-bases;
# se puede indicar otra ruta con CMRG_POC_EVIDENCIA.
EVIDENCIA = Path(os.environ.get("CMRG_POC_EVIDENCIA")
                 or RAIZ.parent / "CMRG_POC_ComprasMX_CFE_Playwright" / "evidencia" / "expediente_IMSS_Campeche.zip")


@pytest.mark.skipif(not EVIDENCIA.exists(), reason="Evidencia de la POC no disponible")
def test_evidencia_real_compras_mx(tmp_path):
    info = validar_archivo(EVIDENCIA, LIM, EVIDENCIA.name)
    assert info.tipo == "zip" and len(info.miembros) == 7
    contador = iter(range(1000))
    miembros = extraer_zip(EVIDENCIA, LIM, lambda: tmp_path / f"t{next(contador)}.part")
    assert len(miembros) == 7 and all(m.info for m in miembros)


def test_plano_dwg_se_reconoce(tmp_path):
    from cmrg_bases.validacion import detectar_tipo

    plano = tmp_path / "plano.dwg"
    plano.write_bytes(b"AC1032" + b"\x00" * 200)
    assert detectar_tipo(plano, "plano.dwg")[0] == "dwg"
    falso = tmp_path / "falso.dwg"
    falso.write_bytes(b"\x00\x01\x02" * 50)
    assert detectar_tipo(falso, "falso.dwg")[0] == "desconocido"


def test_zip_sin_comprimir_que_empieza_con_pdf(tmp_path):
    """Compras MX y CFE entregan ZIP sin comprimir: "%PDF-" aparece en los primeros bytes."""
    ruta = tmp_path / "anexo.zip"
    with zipfile.ZipFile(ruta, "w", zipfile.ZIP_STORED) as zf:
        zf.writestr("1 Anexo.pdf", pdf_bytes("uno"))
        zf.writestr("2 Anexo.pdf", pdf_bytes("dos"))
    assert b"%PDF-" in ruta.read_bytes()[:1024]
    info = validar_archivo(ruta, LIM, "anexo.zip")
    assert info.tipo == "zip" and len(info.miembros) == 2


def test_pdf_con_basura_antes_de_la_firma(tmp_path):
    assert validar_archivo(escribir(tmp_path, "a.pdf", b"\r\n  " + pdf_bytes()), LIM, "a.pdf").tipo == "pdf"
