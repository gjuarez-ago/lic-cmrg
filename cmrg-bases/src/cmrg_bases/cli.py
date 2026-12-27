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
    from .conexion import conectar

    portal = settings.portal(args.portal.lower())
    print(f"\n{'=' * 70}\n  Inicia sesión en {portal.nombre} en la ventana que se abrió.\n"
          f"  Cuando termines, CIERRA la ventana. Tienes {args.minutos} min.\n{'=' * 70}\n", flush=True)
    if not conectar(settings, portal, args.url, args.minutos, args.continuar):
        print("No se detectó que hayas entrado. No se cambió la sesión guardada; vuelve a intentarlo.")
        return 1
    print("Sesión guardada. Solo tu usuario de Windows en esta PC puede abrirla."
          + (" El autopiloto ya empezó." if args.continuar else ""))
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


def cmd_r2_configurar(settings: Settings, args) -> int:
    """Pide las llaves en la consola (el secreto no se ve), las prueba y las guarda cifradas."""
    from getpass import getpass

    from .r2 import configurar

    print("Datos del bucket PRIVADO de Cloudflare R2. Se guardan cifrados en esta PC.\n")
    try:
        datos = (input("Account ID o dirección S3: "), input("Nombre del bucket: "),
                 getpass("Access Key ID (no se ve al pegar): "), getpass("Secret Access Key (no se ve al pegar): "))
    except (EOFError, KeyboardInterrupt):
        print("\nCancelado. No se guardó nada.")
        return 1
    configurar(settings, *datos)
    print("Listo: R2 respondió bien y las llaves quedaron cifradas.")
    return 0


def cmd_r2_subir(settings: Settings, args) -> int:
    from .autopiloto import pc_despierta
    from .r2 import subir

    def avance(n: int, total: int, b: int) -> None:
        if n % 10 == 0 or n == total:
            print(f"  {n} de {total} subidos ({b / 1e6:.0f} MB)", flush=True)

    with pc_despierta():
        res = subir(settings, avance=avance)
    print(res.texto() + f"; {res.respaldos} base(s) respaldadas.")
    for e in res.errores:
        print(f"  ERROR {e}")
    return 0 if res.completo else 1


def cmd_drive_configurar(settings: Settings, args) -> int:
    """La persona autoriza en su navegador; aquí solo se guarda, cifrado, el permiso que da Google."""
    import webbrowser

    from .drive import configurar

    print("Copia en Google Drive. El permiso solo alcanza a los archivos que cree este programa.\n")
    try:
        ruta = args.archivo or input("Arrastra aquí el archivo client_secret_....json y presiona Enter: ")
        print("Se abre el navegador: entra con la cuenta de CMRG y autoriza. Tienes 10 minutos.", flush=True)
        correo = configurar(settings, Path(ruta.strip().strip('"')), webbrowser.open)
    except (EOFError, KeyboardInterrupt):
        print("\nCancelado. No se guardó nada.")
        return 1
    print(f"Listo: se usará el Drive de {correo}. El permiso quedó cifrado en esta PC.")
    return 0


def cmd_drive_subir(settings: Settings, args) -> int:
    from datetime import datetime, timedelta, timezone

    from .autopiloto import pc_despierta
    from .drive import sincronizar

    db, _ = _abrir(settings)
    hasta = datetime.now(timezone.utc) + timedelta(minutes=args.minutos) if args.minutos else None
    with pc_despierta():
        res = sincronizar(settings, db, hasta, lambda nombre, r: print(f"  {r.subidos}: {nombre}", flush=True))
    for e in res.errores:
        print(f"  ERROR {e}")
    print(res.texto())
    return 1 if res.errores else 0


def cmd_interesantes(settings: Settings, args) -> int:
    """Lista lo que hoy cumple cada búsqueda guardada (se crean desde Claude, por MCP)."""
    from . import interes

    db, _ = _abrir(settings)
    busquedas = interes.guardadas(db)
    if not busquedas:
        print("No hay búsquedas guardadas. Pídele a Claude, por ejemplo: guarda una búsqueda de pintura en Colima.")
    for b in busquedas:
        hay = [r for r in interes.buscar(settings, db, b["criterios"]) if r.veredicto != interes.NO_CUMPLE]
        print(f"{b['nombre']}{'' if b['activa'] else ' (en pausa)'}: {len(hay)}")
        for r in hay:
            print(f"  {'CUMPLE       ' if r.veredicto == interes.CUMPLE else 'POR CONFIRMAR'} {interes.linea(r)}")
            for d in r.dudas:
                print(f"                  {d}")
    return 0


def cmd_busquedas_json(settings: Settings, args) -> int:
    """Puente con el visor: un pedido JSON por la entrada, una respuesta JSON por la salida."""
    from . import interes

    db, _ = _abrir(settings)
    try:
        pedido = json.loads(sys.stdin.buffer.read())
        if not isinstance(pedido, dict):
            raise ValueError
        salida = interes.atender(settings, db, pedido)
    except ErrorBases as e:
        salida = {"error": str(e)}
    except ValueError:
        salida = {"error": "No se entendió el pedido."}
    print(json.dumps(salida, ensure_ascii=False))
    return 0


def cmd_mcp(settings: Settings, args) -> int:
    """Servidor MCP para Claude, por la entrada y salida de este proceso. No imprimir nada aquí."""
    from .servidor_mcp import crear

    crear(settings).run("stdio")
    return 0


def cmd_requisitos(settings: Settings, args) -> int:
    """Lee las bases descargadas y guarda qué piden, con cita y página, para el visor."""
    from .requisitos import actualizar

    db, _ = _abrir(settings)

    def avance(numero: str, datos: dict) -> None:
        print(f"  {numero}: {sum(i['encontrado'] for i in datos['items'])} de {len(datos['items'])}", flush=True)

    res = actualizar(settings, db, args.numero, args.forzar, avance)
    for e in res.errores:
        print(f"  ERROR {e}")
    print(res.texto())
    return 1 if res.errores else 0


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
    p.add_argument("--continuar", action="store_true", help="Al terminar, lanzar el autopiloto.")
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

    sub.add_parser("r2-configurar", help="Guarda (cifradas) las llaves del bucket de Cloudflare R2."
                   ).set_defaults(fn=cmd_r2_configurar)
    sub.add_parser("r2-subir", help="Sube a R2 lo que falte y comprueba que todo esté; nunca borra."
                   ).set_defaults(fn=cmd_r2_subir)

    p = sub.add_parser("drive-configurar", help="Autoriza la cuenta de Google Drive y guarda el permiso cifrado.")
    p.add_argument("archivo", nargs="?", help="client_secret_....json de Google Cloud (App de escritorio).")
    p.set_defaults(fn=cmd_drive_configurar)
    p = sub.add_parser("drive-subir", help="Copia a Drive las vigentes marcadas en el visor; nunca borra.")
    p.add_argument("--minutos", type=int, help="Dejar de subir después de este tiempo.")
    p.set_defaults(fn=cmd_drive_subir)

    sub.add_parser("interesantes", help="Licitaciones vigentes que cumplen tus búsquedas guardadas."
                   ).set_defaults(fn=cmd_interesantes)
    sub.add_parser("busquedas-json", help="Uso interno del visor.").set_defaults(fn=cmd_busquedas_json)
    sub.add_parser("mcp", help="Servidor MCP local para Claude (lo arranca Claude).").set_defaults(fn=cmd_mcp)

    p = sub.add_parser("requisitos", help="Lee en las bases qué piden para participar (lo muestra el visor).")
    p.add_argument("--numero", help="Solo este expediente, aunque ya haya vencido.")
    p.add_argument("--forzar", action="store_true", help="Volver a leer aunque no haya cambios.")
    p.set_defaults(fn=cmd_requisitos)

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
