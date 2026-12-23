import yaml

from cmrg_bases.clasificacion import Clasificador, normalizar
from cmrg_bases.conectores.util import limpiar_grupo, mapear_pares, nombre_desde_cabecera

from .conftest import RAIZ

CFG = yaml.safe_load((RAIZ / "config" / "clasificacion.yaml").read_text(encoding="utf-8"))
# Las pruebas de reglas no dependen de qué unidades estén activas hoy en producción.
for _regla in CFG["unidades"].values():
    _regla["activa"] = True
C = Clasificador(CFG)


def clasificar(**kw):
    base = dict(titulo=None, dependencia=None, estado_portal=None, municipio=None, estado_defecto=None, manual={})
    base.update(kw)
    return C.clasificar(**base)


def test_normalizar():
    assert normalizar("  Eléctrica   MÉRIDA ") == "electrica merida"


def test_estado_y_unidad():
    c = clasificar(titulo="Herramienta eléctrica para mantenimiento", estado_portal="Colima")
    assert (c.estado, c.unidad) == ("COL", "MANZANILLO")
    assert clasificar(estado_portal="Mérida, Yucatán").unidad == "SURESTE"
    assert clasificar(estado_portal="Nuevo León").unidad == "FUERA_DE_COBERTURA"
    assert clasificar().unidad == "SIN_ESTADO"


def test_jalisco_requiere_municipio_autorizado():
    assert clasificar(estado_portal="Jalisco", municipio="Zapopan").unidad == "REVISAR_COBERTURA"


def test_baja_california_sur_no_se_confunde():
    assert C.detectar_estado("Gobierno de Baja California Sur") == "BCS"


def test_precedencia_manual():
    c = clasificar(estado_portal="Colima", manual={"estado": "CAM", "especialidad": "limpieza"})
    assert (c.estado, c.unidad, c.especialidad) == ("CAM", "SURESTE", "LIMPIEZA")
    assert c.origen["estado"] == "manual"


def test_especialidad_por_inicio_de_palabra():
    assert C.especialidad_de("Servicio de maniobras portuarias")[0] == "SIN_ESPECIALIDAD"  # 'obra' no
    esp, conteo = C.especialidad_de("Rehabilitación y construcción de obra")
    assert esp == "OBRA_CIVIL" and conteo["OBRA_CIVIL"] == 3


def test_tipo_documento():
    assert C.tipo_documento("ADENDUM AL PLIEGO DE REQUISITOS.pdf") == "ADENDA"
    assert C.tipo_documento("10. Anexo Tecnico.pdf") == "ANEXO_TECNICO"
    assert C.tipo_documento("PDFActa_339808.pdf") == "ACTA"
    assert C.tipo_documento("RESPUESTAS.pdf") == "ACLARACIONES"
    assert C.tipo_documento("01. Convocatoria CSAAA-0037-2026.pdf") == "CONVOCATORIA"
    assert C.tipo_documento("foto.jpg") == "OTRO"


def test_nombre_desde_cabecera():
    assert nombre_desde_cabecera("attachment; filename*=UTF-8''Convocatoria%20%C3%B3.pdf") == "Convocatoria ó.pdf"
    assert nombre_desde_cabecera('attachment; filename="bases.zip"') == "bases.zip"
    assert nombre_desde_cabecera(None) is None


def test_mapear_pares():
    m = mapear_pares({"Entidad Federativa:": "Colima", "Dependencia o Entidad": "IMSS",
                      "Descripción del procedimiento": "Limpieza", "Otro": "x", "Estado": "Vigente"})
    assert m == {"estado": "Colima", "dependencia": "IMSS", "titulo": "Limpieza"}


def test_limpiar_grupo():
    assert limpiar_grupo("Anexos de la Publicación [Tiempo del Centro: UTC -6 (UTC -5 en verano)]") == "Anexos de la Publicación"
    assert limpiar_grupo("  ") == "Documentos"


def test_unidad_inactiva_no_cubre():
    import copy

    cfg = copy.deepcopy(CFG)
    cfg["unidades"]["SURESTE"]["activa"] = False
    c = Clasificador(cfg)
    base = dict(titulo=None, dependencia=None, municipio=None, estado_defecto=None, manual={})
    assert c.clasificar(estado_portal="Campeche", **base).unidad == "FUERA_DE_COBERTURA"
    assert c.clasificar(estado_portal="Colima", **base).unidad == "MANZANILLO"
    assert c.unidades_activas() == ["MANZANILLO"]
    # Una persona puede asignar la unidad a mano aunque esté fuera de cobertura.
    assert c.clasificar(estado_portal="Campeche", **{**base, "manual": {"unidad": "SURESTE"}}).unidad == "SURESTE"


def test_configuracion_real_tiene_ambas_unidades_activas():
    cfg = yaml.safe_load((RAIZ / "config" / "clasificacion.yaml").read_text(encoding="utf-8"))
    assert Clasificador(cfg).unidades_activas() == ["MANZANILLO", "SURESTE"]


def test_mapear_pares_licitante_obra():
    m = mapear_pares({"Fecha y hora de publicación": "14/12/2026 12:39",
                      "Ubicación del sitio o sitios de los trabajos": "CALKINI, CALKINI"})
    assert m == {"fecha_publicacion": "14/12/2026 12:39", "municipio": "CALKINI, CALKINI"}


def test_dependencia_no_toma_el_correo():
    m = mapear_pares({"Correo electrónico unidad compradora": "costos@inifeec.gob.mx",
                      "Dependencia o Entidad": "063009 - INSTITUTO DE INFRAESTRUCTURA",
                      "Unidad compradora": "904032998 - DIRECCIÓN GENERAL"})
    assert m["dependencia"] == "063009 - INSTITUTO DE INFRAESTRUCTURA"
