"""Taxonomía de errores. El motor decide qué hacer según la clase, no según el texto."""


class ErrorBases(Exception):
    """Base de los errores del sistema."""

    codigo = "ERROR"


class ErrorConfiguracion(ErrorBases):
    codigo = "CONFIGURACION"


class ErrorTransitorio(ErrorBases):
    """Red, tiempo de espera, portal lento. Se reintenta con backoff."""

    codigo = "TRANSITORIO"


class ErrorEstructura(ErrorBases):
    """La página no tiene la forma esperada (el portal cambió). No se reintenta:
    requiere revisar el conector."""

    codigo = "ESTRUCTURA"


class ErrorBloqueo(ErrorBases):
    """El portal negó el acceso (403, desafío, sesión). No se reintenta ni se evade."""

    codigo = "BLOQUEO"


class ErrorCandado(ErrorBloqueo):
    """El conector intentó presionar un control que podría actuar a nombre de la empresa
    (Agregar, Participar, Enviar...). Se detiene y se frena el portal."""

    codigo = "CANDADO"


class NoEncontrado(ErrorBases):
    """El procedimiento no aparece en el portal."""

    codigo = "NO_ENCONTRADO"


class OperadorRequerido(ErrorBases):
    """Hace falta una persona (CAPTCHA no resuelto a tiempo, descarga manual)."""

    codigo = "OPERADOR"


class SesionCaducada(OperadorRequerido):
    """La sesión guardada ya no sirve: hay que volver a iniciar sesión. Frena el portal
    hasta que la persona entre de nuevo (iniciar-sesion lo libera)."""

    codigo = "SESION"


class ArchivoRechazado(ErrorBases):
    """El archivo descargado no pasó la validación."""

    codigo = "ARCHIVO_RECHAZADO"
