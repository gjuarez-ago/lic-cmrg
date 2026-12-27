import { Component, HostListener, computed, inject, input, linkedSignal, signal } from '@angular/core';
import { toObservable, toSignal } from '@angular/core/rxjs-interop';
import { DomSanitizer, SafeResourceUrl } from '@angular/platform-browser';
import { RouterLink } from '@angular/router';
import { catchError, map, of, startWith, switchMap } from 'rxjs';
import { Api, Detalle, Documento, Evento } from '../api';
import { DecisionChip } from '../comun/decision';
import { EstadoChip, PlazoChip } from '../comun/dictamen';
import { PanelDecision } from './panel-decision';
import { PanelRequisitos } from './panel-requisitos';
import { etiqueta, tamano } from '../comun/etiquetas';

type Carga = { estado: 'cargando' } | { estado: 'listo'; d: Detalle } | { estado: 'error'; noExiste: boolean };
interface Grupo { nombre: string; docs: Documento[]; }

const sinAcentos = (s: string) => s.normalize('NFD').replace(/\p{M}/gu, '').toLowerCase();

@Component({
  selector: 'app-ficha',
  imports: [RouterLink, EstadoChip, PlazoChip, DecisionChip, PanelDecision, PanelRequisitos],
  templateUrl: './ficha.html',
})
export class Ficha {
  private readonly api = inject(Api);
  private readonly sanitizer = inject(DomSanitizer);

  /** Viene de la ruta expedientes/:id. */
  readonly id = input.required<string>();

  protected readonly etiqueta = etiqueta;
  protected readonly tamano = tamano;

  protected readonly carga = toSignal(
    toObservable(this.id).pipe(
      switchMap(id => this.api.detalle(+id).pipe(
        map(d => ({ estado: 'listo', d }) as Carga),
        catchError(err => of({ estado: 'error', noExiste: err?.status === 404 } as Carga)),
        startWith({ estado: 'cargando' } as Carga),
      )),
    ),
    { initialValue: { estado: 'cargando' } as Carga },
  );

  protected readonly detalle = computed(() => {
    const c = this.carga();
    return c.estado === 'listo' ? c.d : null;
  });

  /** Decisión vigente; el panel la actualiza al guardar sin recargar toda la ficha. */
  protected readonly seguimiento = linkedSignal(() => this.detalle()?.expediente.seguimiento ?? null);

  protected readonly buscaDoc = signal('');
  protected readonly buscaDato = signal('');

  protected readonly grupos = computed<Grupo[]>(() => {
    const d = this.detalle();
    if (!d) return [];
    const q = sinAcentos(this.buscaDoc().trim());
    const porGrupo = new Map<string, Documento[]>();
    for (const doc of d.documentos) {
      if (q && !sinAcentos(`${doc.nombre} ${doc.rutaEnZip} ${doc.descripcion ?? ''} ${etiqueta(doc.tipoDocumento)}`).includes(q)) continue;
      const g = doc.grupo || 'Documentos';
      if (!porGrupo.has(g)) porGrupo.set(g, []);
      porGrupo.get(g)!.push(doc);
    }
    return [...porGrupo].map(([nombre, docs]) => ({ nombre, docs }));
  });

  protected readonly pdfs = computed(() => this.detalle()?.documentos.filter(d => d.disponible && d.tipo === 'pdf') ?? []);
  protected readonly proxima = computed(() => this.detalle()?.cronograma.find(f => !f.pasada) ?? null);

  protected readonly datos = computed(() => {
    const q = sinAcentos(this.buscaDato().trim());
    return Object.entries(this.detalle()?.datosPortal ?? {})
      .filter(([k, v]) => !q || sinAcentos(`${k} ${v}`).includes(q));
  });

  protected readonly avance = computed(() => {
    const e = this.detalle()?.expediente;
    if (!e) return 0;
    if (!e.docsEsperados) return e.estadoExpediente === 'COMPLETO' ? 100 : 0;
    return Math.min(100, Math.round(((e.docsObtenidos ?? 0) / e.docsEsperados) * 100));
  });

  // --- Visor en panel lateral
  protected readonly visible = signal<Documento | null>(null);
  private readonly pagina = signal<number | null>(null);
  protected readonly urlVisible = computed<SafeResourceUrl | null>(() => {
    const doc = this.visible();
    // Ruta propia del backend armada con un id numérico: segura para el iframe.
    const pagina = this.pagina();
    return doc ? this.sanitizer.bypassSecurityTrustResourceUrl(
      this.api.urlArchivo(doc.id) + (pagina ? `#page=${+pagina}` : '')) : null;
  });
  protected readonly posicion = computed(() => {
    const v = this.visible();
    return v ? this.pdfs().findIndex(d => d.id === v.id) : -1;
  });

  protected ver(doc: Documento, pagina: number | null = null): void {
    this.pagina.set(pagina);
    this.visible.set(doc);
  }

  /** Abre el documento de una cita: el PDF en su página; Word se descarga. */
  protected abrirCita(c: { id: number; pagina: number | null }): void {
    const doc = this.detalle()?.documentos.find(d => d.id === c.id);
    if (!doc?.disponible) return;
    if (doc.tipo === 'pdf') this.ver(doc, c.pagina);
    else window.location.assign(this.url(doc, true));
  }

  protected mover(paso: number): void {
    const lista = this.pdfs();
    const i = this.posicion();
    if (i < 0 || !lista.length) return;
    this.ver(lista[(i + paso + lista.length) % lista.length]);
  }

  @HostListener('document:keydown', ['$event'])
  protected teclado(ev: KeyboardEvent): void {
    if (!this.visible()) return;
    if (ev.key === 'Escape') this.visible.set(null);
    else if (ev.key === 'ArrowRight' && ev.altKey) this.mover(1);
    else if (ev.key === 'ArrowLeft' && ev.altKey) this.mover(-1);
  }

  protected url(doc: Documento, descargar: boolean): string {
    return this.api.urlArchivo(doc.id, descargar);
  }

  protected carpeta(doc: Documento): string {
    const i = doc.rutaEnZip.lastIndexOf('/');
    return i > 0 ? doc.rutaEnZip.slice(0, i) : '';
  }

  protected icono(tipo: string | null): string {
    return ({
      pdf: 'bg-red-50 text-red-700 border-red-200',
      doc: 'bg-blue-50 text-blue-700 border-blue-200',
      docx: 'bg-blue-50 text-blue-700 border-blue-200',
      xls: 'bg-emerald-50 text-emerald-700 border-emerald-200',
      xlsx: 'bg-emerald-50 text-emerald-700 border-emerald-200',
      zip: 'bg-amber-50 text-amber-700 border-amber-200',
      rar: 'bg-amber-50 text-amber-700 border-amber-200',
      dwg: 'bg-purple-50 text-purple-700 border-purple-200',
    } as Record<string, string>)[tipo ?? ''] ?? 'bg-slate-50 text-slate-600 border-slate-200';
  }

  protected palabrasDetectadas(): string {
    const c = this.detalle()?.clasificacion as { especialidades_detectadas?: Record<string, number> } | undefined;
    const det = c?.especialidades_detectadas ?? {};
    return Object.entries(det).map(([k, n]) => `${etiqueta(k)} (${n})`).join(', ');
  }

  protected resumenEvento(e: Evento): string {
    if (!e.detalle) return '';
    try {
      const d = JSON.parse(e.detalle);
      return [d.resultado, d.codigo, d.error, d.documento, d.nombre].filter(Boolean).join(' · ') || e.detalle;
    } catch {
      return e.detalle;
    }
  }

  protected fechaEvento(iso: string): string {
    const f = new Date(iso);
    return isNaN(+f) ? iso : f.toLocaleString('es-MX', { timeZone: 'America/Mexico_City', dateStyle: 'short', timeStyle: 'short' });
  }
}
