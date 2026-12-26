"""Cifrado de la sesión guardada con DPAPI de Windows: solo la abre el mismo usuario de Windows en
esta PC. No hay llave que guardar ni que se pueda subir al repositorio por error."""
from __future__ import annotations

import ctypes
import sys

SIN_VENTANAS = 0x1  # CRYPTPROTECT_UI_FORBIDDEN


class _Bloque(ctypes.Structure):
    _fields_ = [("n", ctypes.c_uint32), ("p", ctypes.POINTER(ctypes.c_char))]


def disponible() -> bool:
    return sys.platform == "win32"


def _llamar(nombre: str, datos: bytes) -> bytes:
    crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32")
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    f = getattr(crypt32, nombre)
    f.argtypes = [ctypes.POINTER(_Bloque), ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
                  ctypes.c_uint32, ctypes.POINTER(_Bloque)]
    f.restype = ctypes.c_int
    memoria = ctypes.create_string_buffer(datos, len(datos))
    entrada = _Bloque(len(datos), ctypes.cast(memoria, ctypes.POINTER(ctypes.c_char)))
    salida = _Bloque()
    if not f(ctypes.byref(entrada), None, None, None, None, SIN_VENTANAS, ctypes.byref(salida)):
        raise OSError(ctypes.get_last_error(), f"{nombre} falló")
    try:
        return ctypes.string_at(salida.p, salida.n)
    finally:
        kernel32.LocalFree(ctypes.cast(salida.p, ctypes.c_void_p))


def cifrar(datos: bytes) -> bytes:
    return _llamar("CryptProtectData", datos)


def descifrar(datos: bytes) -> bytes:
    return _llamar("CryptUnprotectData", datos)
