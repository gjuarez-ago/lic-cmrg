"""Línea de comandos: cmrg-bases <comando> [opciones]. Ver `cmrg-bases -h`."""
from __future__ import annotations

import argparse
import asyncio
import csv
import json
import os
import re
import sys
from pathlib import Path

from . import __version__, registro
from .almacen import Almacen
from .cola import Cola
from .config import Settings, cargar
from .db import BaseDatos
from .errores import ErrorBases
from .validacion import sha256_archivo, validar_archivo

NUMERO_VALIDO = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_./ -]{0,119}$")
ESPACIO_MINIMO = 1024**3  # 1 GiB


def _abrir(settings: Settings) -> tuple[BaseDatos, Cola]:
    db = BaseDatos(settings.db_path)
    return db, Cola(db, settings.reintentos)


def _validar_alta(settings: Settings, portal: str, numero: str, url: str | None) -> str:
    p = settings.portal(portal.lower())
    numero = numero.strip()
    if not NUMERO_VALIDO.match(numero):
        raise ErrorBases(f"Número de procedimiento inválido: {numero!r}")
    if url and not p.url_permitida(url):
        raise ErrorBases(f"La URL no pertenece a {p.nombre} ({', '.join(p.hosts_permitidos)}): {url}")
    if p.conector == "generico" and not url:
        raise ErrorBases(f"{p.nombre} necesita --url con la página de la licitación.")
    return numero


def _manual(args) -> dict:
    return {k: getattr(args, k, None) for k in ("unidad", "estado", "municipio", "especialidad", "titulo")
            if getattr(args, k, None)}


# ---------------------------------------------------------------------- comandos
def cmd_portales(settings: Settings, args) -> int:
    for p in settings.portales.values():
        marca = "activo " if p.habilitado else "apagado"
        print(f"{p.codigo:<11} {marca} conector={p.conector:<10} cupo={p.concurrencia} "
              f"navegador={'visible' if p.navegador_visible else 'oculto'}"
              f"{' +sigilo' if p.sigilo else ''}  {p.nombre}")
    return 0


def cmd_encolar(settings: Settings, args) -> int:
    db, cola = _abrir(settings)
    numero = _validar_alta(settings, args.portal, args.numero, args.url)
    db.asegurar_oportunidad(args.portal.lower(), numero, args.url, _manual(args))
    tid, nuevo = cola.encolar(args.portal.lower(), numero, args.url, args.prioridad, args.forzar)
    print(f"{'Encolado' if nuevo else 'Ya estaba en cola'}: trabajo {tid} {args.portal} {numero}")
    return 0


def _leer_tabla(ruta: Path) -> list[dict]:
    if ruta.suffix.lower() in (".xlsx", ".xlsm"):
        from openpyxl import load_workbook

        wb = load_workbook(ruta, read_only=True, data_only=True)
        filas = list(wb.active.iter_rows(values_only=True))
        if not filas:
            return []
        cab = [str(c or "").strip().lower() for c in filas[0]]
        return [{cab[i]: (str(v).strip() if v is not None else "") for i, v in enumerate(f) if i < len(cab)}
                for f in filas[1:] if any(f)]
    with ruta.open(encoding="utf-8-sig", newline="") as f:
        muestra = f.read(4096)
        f.seek(0)
        try:
            dialecto = csv.Sniffer().sniff(muestra, delimiters=",;\t")
        except csv.Error:
            dialecto = csv.excel
        return [{(k or "").strip().lower(): (v or "").strip() for k, v in fila.items()}
                for fila in csv.DictReader(f, dialect=dialecto)]


def cmd_importar(settings: Settings, args) -> int:
    db, cola = _abrir(settings)
    filas = _leer_tabla(Path(args.archivo))
    nuevos = repetidos = errores = 0
    for n, fila in enumerate(filas, start=2):
        try:
            portal = (fila.get("portal") or "").lower()
            numero = _validar_alta(settings, portal, fila.get("numero") or "", fila.get("url") or None)
            manual = {k: fila.get(k) for k in ("unidad", "estado", "municipio", "especialidad", "titulo") if fila.get(k)}
            db.asegurar_oportunidad(portal, numero, fila.get("url") or None, manual)
            prioridad = int(fila.get("prioridad") or 0)
            _, nuevo = cola.encolar(portal, numero, fila.get("url") or None, prioridad, args.forzar)
            nuevos += nuevo
            repetidos += not nuevo
        except (ErrorBases, ValueError) as e:
            errores += 1
            print(f"  fila {n}: {e}", file=sys.stderr)
    print(f"Importación: {nuevos} encolados, {repetidos} ya estaban, {errores} con error.")
    return 1 if errores else 0


def _verificar_espacio(settings: Settings) -> None:
    libre = Almacen(settings.datos).espacio_libre()
    if libre < ESPACIO_MINIMO:
        raise ErrorBases(
            f"Quedan {libre / 1024**3:.1f} GiB libres en {settings.datos}; se requiere al menos 1 GiB. "
            "Libera espacio o cambia 'datos' en config/settings.yaml."
        )


def cmd_correr(settings: Settings, args) -> int:
    from .motor import Motor

    _verificar_espacio(settings)
    motor = Motor(settings)
    resumen = asyncio.run(motor.correr(args.portal or None, continuo=args.continuo))
    if not resumen:
        print("No hay trabajos listos.")
    else:
        print("Resumen: " + ", ".join(f"{k}={v}" for k, v in sorted(resumen.items())))
    pend = motor.cola.listar(["REINTENTO"])
    if pend and not args.continuo:
        print(f"{len(pend)} trabajo(s) programados para reintento; vuelve a correr más tarde o usa --continuo.")
    esperando = motor.cola.listar(["ESPERANDO_OPERADOR"])
    if esperando:
        print(f"{len(esperando)} trabajo(s) esperan a una persona (CAPTCHA). Reactívalos con: cmrg-bases reintentar --espera")
    if args.organizar:
        return cmd_organizar(settings, args)
    return 0


def cmd_descargar(settings: Settings, args) -> int:
    args.prioridad = 100
    cmd_encolar(settings, args)
    args.portal = [args.portal.lower()]
    return cmd_correr(settings, args)


def cmd_estado(settings: Settings, args) -> int:
    db, cola = _abrir(settings)
    print("Cola de trabajos:")
    resumen = cola.resumen()
    if not resumen:
        print("  (vacía)")
    for f in resumen:
        print(f"  {f['portal']:<11} {f['estado']:<20} {f['n']}")
    print("\nExpedientes:")
    ops = db.oportunidades(args.portal)
    if not ops:
        print("  (ninguno)")
    for op in ops:
        esp = "?" if op["docs_esperados"] is None else op["docs_esperados"]
        print(f"  {op['portal']:<10} {op['numero']:<34} {op['estado_expediente']:<22} "
              f"{op['docs_obtenidos'] or 0}/{esp:<4} {op['unidad'] or '':<18} {op['especialidad'] or ''}")
    if args.detalle:
        print("\nÚltimos trabajos con error:")
        for t in cola.listar(["FALLIDO", "PARCIAL", "REINTENTO", "ESPERANDO_OPERADOR"], args.portal, 20):
            print(f"  #{t['id']} {t['portal']} {t['numero']} {t['estado']} [{t['error_codigo']}] {t['error']}")
    return 0


def cmd_reintentar(settings: Settings, args) -> int:
    _, cola = _abrir(settings)
    estados = []
    if args.espera:
        estados.append("ESPERANDO_OPERADOR")
    if args.fallidos:
        estados += ["FALLIDO", "PARCIAL"]
    if args.programados:
        estados.append("REINTENTO")
    if not (estados or args.id):
        print("Indica --id, --espera, --fallidos o --programados.", file=sys.stderr)
        return 2
    n = cola.reactivar(ids=args.id, estados=estados or None, portal=args.portal)
    print(f"{n} trabajo(s) reactivados.")
    return 0


def cmd_cancelar(settings: Settings, args) -> int:
    _, cola = _abrir(settings)
    print(f"{cola.cancelar(args.id)} trabajo(s) cancelados.")
    return 0


def cmd_iniciar_sesion(settings: Settings, args) -> int:
    """Abre el portal; la persona inicia sesión a mano y cierra la ventana. Se guarda la
    sesión del navegador (no la contraseña) para que las descargas la reutilicen."""
    from .navegador import PoolNavegador, capturar_estado_sesion, escribir_estado_sesion

    portal = settings.portal(args.portal.lower())
    if not portal.sesion_guardada:
        raise ErrorBases(f"{portal.codigo}: agrega 'sesion_guardada: true' a su YAML para usar esta sesión.")
    ruta = settings.ruta_sesion(portal.codigo)

    async def flujo() -> dict | None:
        ultimo = None
        async with PoolNavegador() as pool:
            async with pool.contexto(visible=True, sigilo=portal.sigilo, estado_sesion=ruta) as ctx:
                page = await ctx.new_page()
                await page.goto(args.url or portal.extra.get("url_licitante") or portal.url_base, wait_until="domcontentloaded")
                print(f"\n{'=' * 70}\n  Inicia sesión en {portal.nombre} en la ventana que se abrió.\n"
                      f"  Cuando termines, CIERRA la ventana. Tienes {args.minutos} min.\n{'=' * 70}\n",
                      flush=True)
                limite = asyncio.get_running_loop().time() + args.minutos * 60
                while ctx.pages and asyncio.get_running_loop().time() < limite:
                    try:
                        ultimo = await capturar_estado_sesion(ctx)
                    except Exception:  # noqa: BLE001 - la ventana se está cerrando
                        pass
                    await asyncio.sleep(2)
        return ultimo

    estado = asyncio.run(flujo())
    if not estado or not (estado["storage_state"].get("cookies") or estado["storage_state"].get("origins")
                          or estado["session_storage"]):
        print("No se capturó ninguna sesión. Vuelve a intentarlo.")
        return 1
    escribir_estado_sesion(ruta, estado)
    from .autopiloto import registrar_inicio_sesion

    registrar_inicio_sesion(settings, portal.codigo)
    from .guardia import Guardia

    db, _ = _abrir(settings)
    guardia = Guardia(db, {})
    freno = guardia.freno_vigente(portal.codigo)
    if freno and str(freno["motivo"] or "").startswith("SESION"):
        guardia.liberar(portal.codigo)
        print(f"Se liberó el freno de {portal.codigo} por sesión caducada.")
    st = estado["storage_state"]
    print(f"Sesión guardada en {ruta} ({len(st.get('cookies', []))} cookies, "
          f"{len(st.get('origins', []))} origen(es) con localStorage, "
          f"{len(estado['session_storage'])} con sessionStorage). Solo tu usuario de Windows puede leerla.")
    return 0


def cmd_buscar(settings: Settings, args) -> int:
    """Lista los procedimientos vigentes de las entidades de cobertura (sin usar la cuenta)
    y, con --encolar, los pone en cola. Por defecto: estados de las unidades activas."""
    from .autopiloto import es_invitacion, estados_cobertura, registrar_hallazgo
    from .busqueda import buscar
    from .motor import Motor

    portal = settings.portal(args.portal.lower())
    motor = Motor(settings)
    clasificador = motor.clasificador
    if args.entidad:
        estados = []
        for e in args.entidad:
            clave = clasificador.estado_de(e)
            if not clave:
                raise ErrorBases(f"Entidad no reconocida: {e!r}")
            estados.append(clave)
    else:
        estados = estados_cobertura(clasificador)
    print(f"Buscando en {portal.nombre}, sin cuenta: {', '.join(estados)}")
    hallazgos = asyncio.run(buscar(portal, estados, clasificador))

    nuevos = ya = completos = 0
    for h in hallazgos:
        op = motor.db.buscar_oportunidad(portal.codigo, h.numero)
        estado_exp = op["estado_expediente"] if op else None
        marca = "nuevo"
        if estado_exp in ("COMPLETO", "VERIFICADO_SIN_CONTEO"):
            marca, completos = "ya completo", completos + 1
        elif op:
            marca = "ya registrado"
        if marca != "ya completo" and es_invitacion(portal, h):
            marca = "invitación"
        print(f"  {h.estado:<4} {h.numero:<34} {h.apertura:<17} {marca:<13} {h.dependencia[:18]:<18} {h.titulo[:60]}")
        if not args.encolar or marca in ("ya completo", "invitación"):
            continue
        if registrar_hallazgo(motor, portal, h, args.prioridad):
            nuevos += 1
        else:
            ya += 1
    print(f"{len(hallazgos)} vigentes; {completos} ya completos.")
    if args.encolar:
        print(f"Encolados: {nuevos} nuevos, {ya} ya estaban en cola. Se descargan con: cmrg-bases correr --portal {portal.codigo}")
    else:
        print("Para ponerlos en cola: agrega --encolar")
    return 0


def cmd_autopiloto(settings: Settings, args) -> int:
    """Pasada completa sin supervisión: buscar, encolar por urgencia, descargar, organizar y avisar."""
    from .autopiloto import ejecutar

    _verificar_espacio(settings)
    inf = ejecutar(settings, notificar=not args.sin_aviso)
    print(inf.texto())
    return 1 if inf.errores else 0


def cmd_frenos(settings: Settings, args) -> int:
    """Muestra el estado de las protecciones por portal y libera frenos a mano."""
    from .guardia import Guardia, _local

    db, _ = _abrir(settings)
    guardia = Guardia(db, {c: p.proteccion for c, p in settings.portales.items() if p.proteccion})
    if args.liberar:
        portal = settings.portal(args.liberar.lower()).codigo
        guardia.liberar(portal)
        print(f"Freno de {portal} liberado. Los fallos anteriores ya no cuentan.")
    for codigo, p in settings.portales.items():
        prot = p.proteccion
        if not (prot and prot.activa) and not guardia.freno_vigente(codigo):
            continue
        hoy = guardia.ejecuciones_hoy(codigo)
        limite = f"{hoy}/{prot.limite_diario} hoy" if prot and prot.limite_diario else f"{hoy} hoy"
        estado = guardia.motivo_espera(codigo) or "puede trabajar"
        print(f"{codigo:<11} {limite:<10} {estado}")
    return 0


def cmd_reclasificar(settings: Settings, args) -> int:
    """Vuelve a aplicar clasificacion.yaml a lo ya descargado, sin tocar los portales."""
    from .motor import Motor

    motor = Motor(settings)
    antes = {op["id"]: op["unidad"] for op in motor.db.oportunidades()}
    cambios = 0
    for op_id, unidad_previa in antes.items():
        motor.clasificar(op_id)
        op = motor.db.oportunidad(op_id)
        if op["unidad"] != unidad_previa:
            cambios += 1
            print(f"  {op['portal']:<10} {op['numero']:<34} {unidad_previa} -> {op['unidad']}")
    print(f"{len(antes)} expediente(s) revisados, {cambios} cambiaron de unidad. "
          f"Unidades activas: {', '.join(motor.clasificador.unidades_activas()) or 'ninguna'}.")
    return 0


def cmd_organizar(settings: Settings, args) -> int:
    from .organizar import construir_vistas, generar_indice

    db, _ = _abrir(settings)
    r = construir_vistas(settings, db)
    if r.carpeta:
        print(f"Vistas: {r.archivos} archivos en {r.carpeta} ({r.enlaces} enlaces, {r.copias} copias, "
              f"{r.omitidos} omitidos)")
    indice = generar_indice(settings, db)
    print(f"Índice: {indice}")
    return 0


def cmd_validar(settings: Settings, args) -> int:
    info = validar_archivo(Path(args.archivo), settings.archivos, Path(args.archivo).name)
    datos = info.a_dict()
    if args.esperados is not None and info.miembros is not None:
        datos["cobertura_conteo"] = len(info.miembros) == args.esperados
    print(json.dumps(datos, ensure_ascii=False, indent=2))
    return 1 if datos.get("cobertura_conteo") is False else 0


def cmd_verificar(settings: Settings, args) -> int:
    """Recalcula el SHA-256 de todo el almacén y reporta archivos alterados o faltantes."""
    db, _ = _abrir(settings)
    malos = 0
    filas = db.cx.execute("SELECT sha256, ruta FROM blob").fetchall()
    for f in filas:
        ruta = Path(f["ruta"])
        if not ruta.exists():
            print(f"FALTA     {ruta}")
            malos += 1
        elif sha256_archivo(ruta) != f["sha256"]:
            print(f"ALTERADO  {ruta}")
            malos += 1
    print(f"{len(filas)} archivos revisados, {malos} con problema.")
    return 1 if malos else 0


# ---------------------------------------------------------------------- parser
def _parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="cmrg-bases", description="Descarga y organiza bases de licitación de CMRG.")
    ap.add_argument("--version", action="version", version=f"cmrg-bases {__version__}")
    ap.add_argument("--config", help="Ruta a settings.yaml (o variable CMRG_BASES_CONFIG).")
    ap.add_argument("-v", "--verboso", action="store_true")
    sub = ap.add_subparsers(dest="comando", required=True)

    sub.add_parser("portales", help="Lista los portales configurados.").set_defaults(fn=cmd_portales)

    def alta(p):
        p.add_argument("--portal", required=True)
        p.add_argument("--numero", required=True, help="Número del procedimiento.")
        p.add_argument("--url", help="URL pública del detalle (obligatoria para portales genéricos).")
        p.add_argument("--prioridad", type=int, default=0)
        p.add_argument("--forzar", action="store_true", help="Descargar aunque no haya cambios.")
        for campo in ("unidad", "estado", "municipio", "especialidad", "titulo"):
            p.add_argument(f"--{campo}", help=f"{campo} capturado a mano (prevalece sobre lo detectado).")

    p = sub.add_parser("encolar", help="Agrega un expediente a la cola.")
    alta(p)
    p.set_defaults(fn=cmd_encolar)

    p = sub.add_parser("descargar", help="Encola y procesa de inmediato un expediente.")
    alta(p)
    p.add_argument("--organizar", action="store_true")
    p.add_argument("--continuo", action="store_true")
    p.set_defaults(fn=cmd_descargar)

    p = sub.add_parser("importar", help="Encola desde CSV o Excel (columnas: portal, numero, url, ...).")
    p.add_argument("archivo")
    p.add_argument("--forzar", action="store_true")
    p.set_defaults(fn=cmd_importar)

    p = sub.add_parser("correr", help="Procesa la cola (todos los portales en paralelo).")
    p.add_argument("--portal", action="append", help="Limitar a un portal (repetible).")
    p.add_argument("--continuo", action="store_true", help="Esperar los reintentos programados.")
    p.add_argument("--organizar", action="store_true", help="Generar vistas e índice al terminar.")
    p.set_defaults(fn=cmd_correr)

    p = sub.add_parser("iniciar-sesion", help="Abre el portal para iniciar sesión a mano y guarda la sesión.")
    p.add_argument("--portal", required=True)
    p.add_argument("--url", help="Página a abrir (por defecto, la del portal).")
    p.add_argument("--minutos", type=int, default=10)
    p.set_defaults(fn=cmd_iniciar_sesion)

    p = sub.add_parser("buscar", help="Busca vigentes por entidad federativa (sin cuenta) y opcionalmente los encola.")
    p.add_argument("--portal", required=True)
    p.add_argument("--entidad", action="append", help="Entidad (clave o nombre, repetible). Por defecto: la cobertura activa.")
    p.add_argument("--encolar", action="store_true", help="Poner en cola los que no estén completos.")
    p.add_argument("--prioridad", type=int, default=0)
    p.set_defaults(fn=cmd_buscar)

    p = sub.add_parser("autopiloto", help="Busca, descarga, organiza y avisa, sin supervisión (lo usa la tarea programada).")
    p.add_argument("--sin-aviso", action="store_true", help="No mostrar la notificación de Windows.")
    p.set_defaults(fn=cmd_autopiloto)

    p = sub.add_parser("frenos", help="Estado de las protecciones (horario, límite diario, freno).")
    p.add_argument("--liberar", metavar="PORTAL", help="Quita el freno de un portal (después de revisar la causa).")
    p.set_defaults(fn=cmd_frenos)

    sub.add_parser("reclasificar", help="Vuelve a aplicar la cobertura y clasificación a lo ya descargado."
                   ).set_defaults(fn=cmd_reclasificar)

    p = sub.add_parser("estado", help="Resumen de la cola y los expedientes.")
    p.add_argument("--portal")
    p.add_argument("--detalle", action="store_true")
    p.set_defaults(fn=cmd_estado)

    p = sub.add_parser("reintentar", help="Reactiva trabajos.")
    p.add_argument("--id", type=int, action="append")
    p.add_argument("--espera", action="store_true", help="Los que esperan operador (CAPTCHA).")
    p.add_argument("--fallidos", action="store_true", help="Fallidos y parciales.")
    p.add_argument("--programados", action="store_true", help="Adelantar reintentos programados.")
    p.add_argument("--portal")
    p.set_defaults(fn=cmd_reintentar)

    p = sub.add_parser("cancelar", help="Cancela trabajos pendientes.")
    p.add_argument("--id", type=int, action="append", required=True)
    p.set_defaults(fn=cmd_cancelar)

    sub.add_parser("organizar", help="Genera carpetas organizadas e índice Excel.").set_defaults(fn=cmd_organizar)

    p = sub.add_parser("validar", help="Valida un archivo local sin descargar nada.")
    p.add_argument("archivo")
    p.add_argument("--esperados", type=int)
    p.set_defaults(fn=cmd_validar)

    sub.add_parser("verificar", help="Comprueba la integridad del almacén (SHA-256).").set_defaults(fn=cmd_verificar)
    return ap


def main(argv: list[str] | None = None) -> int:
    # Con pythonw (tarea programada, sin consola) no hay salida estándar.
    if sys.stdout is None:
        sys.stdout = open(os.devnull, "w", encoding="utf-8")
    if sys.stderr is None:
        sys.stderr = open(os.devnull, "w", encoding="utf-8")
    if sys.platform == "win32":
        for s in (sys.stdout, sys.stderr):
            try:
                s.reconfigure(encoding="utf-8")
            except (AttributeError, ValueError):
                pass
    args = _parser().parse_args(argv)
    try:
        settings = cargar(args.config)
        registro.configurar(settings.datos, args.verboso)
        return args.fn(settings, args)
    except ErrorBases as e:
        print(f"Error: {e}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print("\nInterrumpido. Los trabajos en curso se reanudan en la próxima ejecución.", file=sys.stderr)
        return 130


if __name__ == "__main__":
    sys.exit(main())
