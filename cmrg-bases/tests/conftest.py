from __future__ import annotations

import io
import shutil
import zipfile
from pathlib import Path
from typing import Awaitable, Callable

import pytest
import yaml

from cmrg_bases.config import cargar
from cmrg_bases.conectores.base import Conector, Referencia, Resultado, registrar

RAIZ = Path(__file__).resolve().parents[1]


def pdf_bytes(texto: str = "hola") -> bytes:
    return b"%PDF-1.4\n1 0 obj<<>>endobj\n" + texto.encode() + b"\ntrailer<<>>\n%%EOF\n"


def zip_bytes(miembros: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for nombre, datos in miembros.items():
            zf.writestr(nombre, datos)
    return buf.getvalue()


def docx_bytes() -> bytes:
    return zip_bytes({"[Content_Types].xml": b"<Types/>", "word/document.xml": b"<w:document/>"})


# --------------------------------------------------------------------- conector falso
GUIONES: dict[str, Callable[[Referencia, object], Awaitable[Resultado]]] = {}


@registrar
class ConectorFalso(Conector):
    """Conector de pruebas: ejecuta el guion registrado para el número del expediente."""

    nombre_conector = "falso"
    requiere_navegador = False

    async def descargar(self, ref, sesion):
        return await GUIONES[ref.numero](ref, sesion)


@pytest.fixture(autouse=True)
def _limpiar_guiones():
    GUIONES.clear()
    yield
    GUIONES.clear()


def escribir_config(tmp_path: Path, portales: dict[str, dict], **extra) -> Path:
    cfg = tmp_path / "config"
    (cfg / "portales").mkdir(parents=True, exist_ok=True)
    shutil.copy(RAIZ / "config" / "clasificacion.yaml", cfg)
    ajustes = {
        "datos": str(tmp_path / "datos"),
        "concurrencia_global": 3,
        "reintentos": {"maximo": 2, "espera_base_s": 1.5, "espera_max_s": 2},
        "vistas": {"modo": "enlaces", "plantilla": "{unidad}/{estado}/{especialidad}/{portal}/{numero}"},
    }
    ajustes.update(extra)
    (cfg / "settings.yaml").write_text(yaml.safe_dump(ajustes), encoding="utf-8")
    for codigo, datos in portales.items():
        base = {"codigo": codigo, "conector": "falso", "url_base": "https://ejemplo.test/",
                "hosts_permitidos": ["ejemplo.test"], "concurrencia": 1, "pausa_s": 0}
        base.update(datos)
        (cfg / "portales" / f"{codigo}.yaml").write_text(yaml.safe_dump(base), encoding="utf-8")
    return cfg / "settings.yaml"


@pytest.fixture
def settings(tmp_path):
    return cargar(escribir_config(tmp_path, {"falso_a": {"estado": "COL"}, "falso_b": {"estado": "YUC"}}))
