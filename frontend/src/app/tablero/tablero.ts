import { Component, computed, inject, signal } from '@angular/core';
import { toSignal } from '@angular/core/rxjs-interop';
import { ActivatedRoute, ParamMap, Router, RouterLink } from '@angular/router';
import { catchError, map, of, startWith, switchMap } from 'rxjs';
import { Api, Conteo, Expediente, Filtros, Resumen } from '../api';
import { DECISIONES, DecisionChip, fechaCorta, textoDecision } from '../comun/decision';
import { EstadoChip, PlazoChip } from '../comun/dictamen';
import { etiqueta, tamano } from '../comun/etiquetas';

type Carga = { estado: 'cargando' } | { estado: 'listo'; filas: Expediente[] } | { estado: 'error' };
type Vista = 'tarjetas' | 'tabla';
type Orden = 'presentacion' | 'dictamen' | 'publicacion' | 'numero';

const CAMPOS = ['q', 'portal', 'estado', 'unidad', 'especialidad', 'expediente', 'dictamen', 'decision'] as const;
const PESO_DICTAMEN: Record<string, number> = { CONVIENE: 0, REVISAR: 1, NO_CONVIENE: 2 };

function leerFiltros(p: ParamMap): Filtros {
  const f: Filtros = {};
  for (const c of CAMPOS) {
    const v = p.get(c);
    if (v) f[c] = v;
  }
  f.vigentes = p.get('vigentes') !== '0';
  const d = p.get('venceEnDias');
  if (d && !isNaN(+d)) f.venceEnDias = +d;
  if (p.get('tocaSeguimiento') === '1') f.tocaSeguimiento = true;
  return f;
}

/** "08/12/2026 08:26" -> número ordenable (aaaammddhhmm). */
function clave(fecha: string | null): number {
  const m = fecha?.match(/(\d{1,2})\/(\d{1,2})\/(\d{4})(?:\D+(\d{1,2}):(\d{2}))?/);
  if (!m) return 0;
  return +`${m[3]}${m[2].padStart(2, '0')}${m[1].padStart(2, '0')}${(m[4] ?? '0').padStart(2, '0')}${m[5] ?? '00'}`;
}

@Component({
  selector: 'app-tablero',
  imports: [RouterLink, EstadoChip, PlazoChip, DecisionChip],
  templateUrl: './tablero.html',
})
export class Tablero {
  private readonly api = inject(Api);
  private readonly router = inject(Router);
  private readonly route = inject(ActivatedRoute);

  protected readonly etiqueta = etiqueta;
  protected readonly tamano = tamano;
  protected readonly decisiones = DECISIONES;
  protected readonly fechaCorta = fechaCorta;

  protected readonly filtros = toSignal(this.route.queryParamMap.pipe(map(leerFiltros)), { requireSync: true });
  protected readonly resumen = signal<Resumen | null>(null);
  protected readonly sinConexion = signal(false);

  protected readonly vista = signal<Vista>((localStorage.getItem('visor.vista') as Vista) || 'tarjetas');
  protected readonly orden = signal<Orden>((localStorage.getItem('visor.orden') as Orden) || 'presentacion');

  private readonly carga = toSignal(
    this.route.queryParamMap.pipe(
      map(leerFiltros),
      switchMap(f => this.api.expedientes(f).pipe(
        map(filas => ({ estado: 'listo', filas }) as Carga),
        catchError(() => of({ estado: 'error' } as Carga)),
        startWith({ estado: 'cargando' } as Carga),
      )),
    ),
    { initialValue: { estado: 'cargando' } as Carga },
  );

  protected readonly cargando = computed(() => this.carga().estado === 'cargando');
  protected readonly error = computed(() => this.carga().estado === 'error' || this.sinConexion());

  /** La API ya ordena por presentación; los demás órdenes se hacen aquí. */
  protected readonly filas = computed<Expediente[]>(() => {
    const c = this.carga();
    if (c.estado !== 'listo') return [];
    const filas = [...c.filas];
    switch (this.orden()) {
      case 'dictamen':
        return filas.sort((a, b) => PESO_DICTAMEN[a.dictamen.resultado] - PESO_DICTAMEN[b.dictamen.resultado]);
      case 'publicacion':
        return filas.sort((a, b) => clave(b.fechaPublicacion) - clave(a.fechaPublicacion));
      case 'numero':
        return filas.sort((a, b) => a.numero.localeCompare(b.numero));
      default:
        return filas;
    }
  });

  protected readonly hayFiltros = computed(() => {
    const f = this.filtros();
    return CAMPOS.some(c => !!f[c]) || f.venceEnDias != null || f.vigentes === false || !!f.tocaSeguimiento;
  });

  constructor() {
    this.api.resumen().subscribe({ next: r => this.resumen.set(r), error: () => this.sinConexion.set(true) });
  }

  protected opciones(c: Conteo | undefined): string[] {
    return c ? Object.keys(c) : [];
  }

  protected cambiar(campo: string, valor: string | number | null): void {
    this.router.navigate([], {
      queryParams: { [campo]: valor === '' ? null : valor },
      queryParamsHandling: 'merge',
      replaceUrl: true,
    });
  }

  protected atajo(params: Record<string, string | number | null>): void {
    this.router.navigate([], { queryParams: params, queryParamsHandling: 'merge' });
  }

  protected limpiar(): void {
    this.router.navigate([], { queryParams: {} });
  }

  protected ponerVista(v: Vista): void {
    this.vista.set(v);
    localStorage.setItem('visor.vista', v);
  }

  protected ponerOrden(o: string): void {
    this.orden.set(o as Orden);
    localStorage.setItem('visor.orden', o);
  }

  protected abrir(e: Expediente): void {
    this.router.navigate(['/expedientes', e.id]);
  }

  protected avance(e: Expediente): number {
    if (!e.docsEsperados) return e.estadoExpediente === 'COMPLETO' ? 100 : 0;
    return Math.min(100, Math.round(((e.docsObtenidos ?? 0) / e.docsEsperados) * 100));
  }

  private temporizador: ReturnType<typeof setTimeout> | undefined;
  protected buscarTexto(v: string): void {
    clearTimeout(this.temporizador);
    this.temporizador = setTimeout(() => this.cambiar('q', v.trim()), 300);
  }

  /** CSV con BOM y punto y coma: Excel en español lo abre con acentos y columnas bien. */
  protected exportar(): void {
    const encabezado = ['Número', 'Portal', 'Procedimiento', 'Dependencia', 'Entidad', 'Municipio', 'Unidad',
      'Especialidad', 'Tipo', 'Presentación', 'Días restantes', 'Bases', 'Archivos', 'Dictamen', 'Motivo',
      'Decisión', 'Responsable', 'Próxima acción', 'Seguimiento', 'Motivo de la decisión', 'Enlace'];
    const filas = this.filas().map(e => [
      e.numero, etiqueta(e.portal), e.titulo, e.dependencia, etiqueta(e.estado), e.municipio, etiqueta(e.unidad),
      etiqueta(e.especialidad), e.tipoProcedimiento, e.fechaLimiteTexto, e.vencido ? 'Vencido' : e.diasRestantes,
      etiqueta(e.estadoExpediente), e.docsEsperados != null ? `${e.docsObtenidos ?? 0} de ${e.docsEsperados}` : '',
      etiqueta(e.dictamen.resultado), e.dictamen.motivo,
      textoDecision(e.seguimiento?.estado ?? 'SIN_REVISAR'), e.seguimiento?.responsable, e.seguimiento?.proximaAccion,
      fechaCorta(e.seguimiento?.fechaSeguimiento), e.seguimiento?.motivo, e.url,
    ]);
    const celda = (v: unknown) => {
      const s = v == null ? '' : String(v);
      // Evita que Excel interprete =, +, -, @ como fórmula.
      const seguro = /^[=+\-@]/.test(s) ? `'${s}` : s;
      return `"${seguro.replace(/"/g, '""')}"`;
    };
    const texto = [encabezado, ...filas].map(f => f.map(celda).join(';')).join('\r\n');
    const url = URL.createObjectURL(new Blob(['\ufeff' + texto], { type: 'text/csv;charset=utf-8' }));
    const a = document.createElement('a');
    a.href = url;
    a.download = `licitaciones-${new Date().toISOString().slice(0, 10)}.csv`;
    a.click();
    URL.revokeObjectURL(url);
  }
}
