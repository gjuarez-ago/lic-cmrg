import random

from cmrg_bases.cola import Cola, backoff
from cmrg_bases.config import Reintentos
from cmrg_bases.db import BaseDatos


def nueva_cola(tmp_path, maximo=3):
    db = BaseDatos(tmp_path / "t.db")
    return db, Cola(db, Reintentos(maximo=maximo, espera_base_s=0, espera_max_s=0))


def test_encolar_es_idempotente(tmp_path):
    _, cola = nueva_cola(tmp_path)
    a, nuevo_a = cola.encolar("cfe", "X-1")
    b, nuevo_b = cola.encolar("cfe", "X-1", prioridad=5)
    assert a == b and nuevo_a and not nuevo_b
    t = cola.tomar(["cfe"])
    assert t["prioridad"] == 5 and t["intentos"] == 1


def test_tomar_respeta_portal_y_prioridad(tmp_path):
    _, cola = nueva_cola(tmp_path)
    cola.encolar("cfe", "A")
    cola.encolar("cfe", "B", prioridad=10)
    cola.encolar("comprasmx", "C", prioridad=99)
    assert cola.tomar(["cfe"])["numero"] == "B"
    assert cola.tomar(["cfe"])["numero"] == "A"
    assert cola.tomar(["cfe"]) is None
    assert cola.tomar([]) is None


def test_reintento_y_agotamiento(tmp_path):
    _, cola = nueva_cola(tmp_path, maximo=2)
    cola.encolar("cfe", "A")
    t = cola.tomar(["cfe"])
    assert cola.reintentar_o_fallar(t, "TRANSITORIO", "red") == "REINTENTO"
    t = cola.tomar(["cfe"])
    assert t["intentos"] == 2
    assert cola.reintentar_o_fallar(t, "TRANSITORIO", "red") == "FALLIDO"


def test_operador_no_consume_intento(tmp_path):
    _, cola = nueva_cola(tmp_path)
    cola.encolar("comprasmx", "A")
    t = cola.tomar(["comprasmx"])
    cola.esperar_operador(t["id"], "captcha")
    assert cola.tomar(["comprasmx"]) is None  # no se toma solo
    assert cola.reactivar(estados=["ESPERANDO_OPERADOR"]) == 1
    t2 = cola.tomar(["comprasmx"])
    assert t2["id"] == t["id"] and t2["intentos"] == 1


def test_recuperar_interrumpidos(tmp_path):
    _, cola = nueva_cola(tmp_path)
    cola.encolar("cfe", "A")
    cola.tomar(["cfe"])
    assert cola.recuperar_en_curso() == 1
    assert cola.tomar(["cfe"])["numero"] == "A"


def test_reactivar_terminado_crea_trabajo_nuevo(tmp_path):
    _, cola = nueva_cola(tmp_path)
    cola.encolar("cfe", "A")
    t = cola.tomar(["cfe"])
    cola.terminar(t["id"], "FALLIDO", error_codigo="ESTRUCTURA", error="cambió")
    assert cola.reactivar(estados=["FALLIDO"]) == 1
    nuevo = cola.tomar(["cfe"])
    assert nuevo["id"] != t["id"]
    assert cola.reactivar(estados=["FALLIDO"]) == 0  # ya hay uno activo: no duplica


def test_backoff_crece_y_tiene_tope():
    cfg = Reintentos(maximo=5, espera_base_s=10, espera_max_s=50)
    r = random.Random(1)
    valores = [backoff(i, cfg, r) for i in range(1, 6)]
    assert 5 <= valores[0] <= 10
    assert all(v <= 50 for v in valores)
