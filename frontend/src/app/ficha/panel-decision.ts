import { Component, computed, effect, inject, input, output, signal } from '@angular/core';
import { HttpErrorResponse } from '@angular/common/http';
import { Api, EstadoDecision, Historial, Movimiento, Seguimiento } from '../api';
import { Autor, DECISIONES, DecisionChip, fechaCorta, momento, textoDecision } from '../comun/decision';

const CAMPOS: Record<string, string> = {
  estado: 'Decisión',
  responsable: 'Responsable',
  motivo: 'Motivo',
  proximaAccion: 'Próxima acción',
  fechaSeguimiento: 'Seguimiento',
};

/** Tarjeta "Decisión" de la ficha: estado, responsable, próxima acción, notas e historial. */
@Component({
  selector: 'app-panel-decision',
  imports: [DecisionChip],
  template: `
  <div class="tarjeta overflow-hidden">
    <div class="px-5 py-4 border-b border-slate-100 flex items-center justify-between gap-3">
      <h3 class="text-xs font-bold text-slate-800 uppercase tracking-wider">Decisión</h3>
      <app-decision [valor]="actual()?.estado ?? 'SIN_REVISAR'" />
    </div>

    @if (cargando()) {
      <p class="p-5 text-xs text-slate-400 font-semibold">Cargando decisión…</p>
    } @else {
      <form class="p-5 flex flex-col gap-4" (submit)="$event.preventDefault(); guardar()">
        @if (actual(); as a) {
          <p class="text-[11px] text-slate-400 -mt-1">Último cambio: {{ a.actualizadoPor }} · {{ momento(a.actualizado) }}</p>
        }

        <fieldset>
          <legend class="etiqueta mb-2">¿Qué hacemos?</legend>
          <div class="grid grid-cols-2 gap-2">
            @for (d of decisiones; track d.valor) {
              <button type="button" (click)="estado.set(d.valor)" [attr.aria-pressed]="estado() === d.valor" [title]="d.ayuda"
                      [class]="'flex items-center gap-1.5 px-2.5 py-2 rounded-lg border text-xs font-bold text-left transition-all '
                        + (estado() === d.valor ? d.colores + ' ring-2 ring-offset-1 ring-kmg-green/40 !border-solid' : 'bg-white text-slate-500 border-slate-200 hover:border-slate-300 hover:text-slate-700')">
                <svg class="h-3.5 w-3.5 shrink-0" fill="none" viewBox="0 0 24 24" stroke="currentColor" aria-hidden="true"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2.2" [attr.d]="d.icono"/></svg>
                {{ d.texto }}
              </button>
            }
          </div>
        </fieldset>

        <label class="block">
          <span class="etiqueta mb-1">Motivo {{ estado() === 'NO_PARTICIPAMOS' ? '(obligatorio)' : '(opcional)' }}</span>
          <textarea class="campo min-h-16" rows="2" maxlength="500" [value]="motivo()" (input)="motivo.set($any($event.target).value)"
                    [placeholder]="estado() === 'NO_PARTICIPAMOS' ? 'Ej.: fuera de zona, plazo muy corto, no es nuestra especialidad…' : 'Por qué se tomó esta decisión'"></textarea>
        </label>

        <label class="block">
          <span class="etiqueta mb-1">Responsable</span>
          <input class="campo" maxlength="60" [value]="responsable()" (input)="responsable.set($any($event.target).value)" placeholder="Quién lleva este procedimiento">
        </label>

        <div class="grid grid-cols-1 sm:grid-cols-[1fr_auto] gap-3">
          <label class="block">
            <span class="etiqueta mb-1">Próxima acción</span>
            <input class="campo" maxlength="200" [value]="proximaAccion()" (input)="proximaAccion.set($any($event.target).value)" placeholder="Ej.: asistir a la junta de aclaraciones">
          </label>
          <label class="block">
            <span class="etiqueta mb-1">Para el día</span>
            <input class="campo" type="date" [value]="fechaSeguimiento()" (input)="fechaSeguimiento.set($any($event.target).value)">
          </label>
        </div>

        @if (!autor.nombre()) {
          <label class="block bg-amber-50 border border-amber-200 rounded-xl p-3">
            <span class="block text-xs font-bold text-amber-800 mb-1">¿Quién eres?</span>
            <span class="block text-[11px] text-amber-700 mb-2">Tu nombre queda en el historial de cada cambio. Se pide una sola vez en esta PC.</span>
            <input class="campo !bg-white" maxlength="60" [value]="nombreNuevo()" (input)="nombreNuevo.set($any($event.target).value)" placeholder="Tu nombre">
          </label>
        }

        @if (error()) {
          <p class="text-xs font-semibold text-red-700 bg-red-50 border border-red-200 rounded-lg px-3 py-2" role="alert">{{ error() }}</p>
        }

        <div class="flex flex-wrap items-center justify-between gap-3">
          <span class="text-[11px] text-slate-400">
            @if (autor.nombre()) { Firmas como <strong class="text-slate-600">{{ autor.nombre() }}</strong> · <button type="button" class="underline hover:text-kmg-green" (click)="autor.poner('')">cambiar</button> }
          </span>
          <div class="flex items-center gap-3">
            @if (aviso()) { <span class="text-xs font-bold text-emerald-700 whitespace-nowrap animate-fade-in" role="status">✓ {{ aviso() }}</span> }
            <button type="submit" class="boton-oscuro disabled:opacity-50 disabled:cursor-not-allowed" [disabled]="!cambio() || guardando()">
              {{ guardando() ? 'Guardando…' : 'Guardar' }}
            </button>
          </div>
        </div>
      </form>

      <!-- Notas -->
      <div class="border-t border-slate-100 p-5">
        <span class="etiqueta mb-2">Notas ({{ historial()?.notas?.length ?? 0 }})</span>
        <div class="flex gap-2 items-start">
          <textarea class="campo min-h-10" rows="2" maxlength="2000" [value]="nota()" (input)="nota.set($any($event.target).value)"
                    placeholder="Algo que el equipo deba saber: visita de obra, dudas para la junta…" aria-label="Nueva nota"></textarea>
          <button type="button" class="boton-claro !py-2 shrink-0" (click)="anotar()" [disabled]="!nota().trim() || guardando()">Agregar</button>
        </div>
        <ul class="mt-3 flex flex-col gap-2">
          @for (n of historial()?.notas ?? []; track n.id) {
            <li class="bg-slate-50 border border-slate-200 rounded-xl px-3 py-2">
              <p class="text-xs text-slate-800 whitespace-pre-line break-words">{{ n.texto }}</p>
              <p class="text-[10px] font-bold text-slate-400 mt-1">{{ n.autor }} · {{ momento(n.creada) }}</p>
            </li>
          }
        </ul>
      </div>

      @if (historial()?.movimientos?.length) {
        <details class="border-t border-slate-100 group">
          <summary class="px-5 py-3 cursor-pointer flex items-center justify-between list-none">
            <span class="etiqueta">Historial de cambios ({{ historial()!.movimientos.length }})</span>
            <svg class="h-4 w-4 text-slate-400 transition-transform group-open:rotate-180" fill="none" viewBox="0 0 24 24" stroke="currentColor"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M19 9l-7 7-7-7"/></svg>
          </summary>
          <ul class="px-5 pb-4 flex flex-col gap-2">
            @for (m of historial()!.movimientos; track $index) {
              <li class="text-[11px] text-slate-600 leading-snug">
                <span class="font-bold text-slate-700">{{ m.autor }}</span> cambió <span class="font-bold">{{ campo(m.campo) }}</span>:
                <span class="line-through text-slate-400">{{ valor(m, m.antes) }}</span> → <span class="font-semibold text-slate-800">{{ valor(m, m.despues) }}</span>
                <span class="block text-[10px] text-slate-400">{{ momento(m.cuando) }}</span>
              </li>
            }
          </ul>
        </details>
      }
    }
  </div>`,
})
export class PanelDecision {
  private readonly api = inject(Api);
  protected readonly autor = inject(Autor);

  readonly expedienteId = input.required<number>();
  /** Avisa a la ficha para que actualice la insignia de la cabecera. */
  readonly guardado = output<Seguimiento>();

  protected readonly decisiones = DECISIONES;
  protected readonly momento = momento;

  protected readonly cargando = signal(true);
  protected readonly historial = signal<Historial | null>(null);
  protected readonly actual = computed(() => this.historial()?.decision ?? null);

  protected readonly estado = signal<EstadoDecision>('SIN_REVISAR');
  protected readonly responsable = signal('');
  protected readonly motivo = signal('');
  protected readonly proximaAccion = signal('');
  protected readonly fechaSeguimiento = signal('');
  protected readonly nombreNuevo = signal('');
  protected readonly nota = signal('');

  protected readonly guardando = signal(false);
  protected readonly error = signal('');
  protected readonly aviso = signal('');

  /** Hay algo distinto de lo guardado. */
  protected readonly cambio = computed(() => {
    const a = this.actual();
    return this.estado() !== (a?.estado ?? 'SIN_REVISAR')
      || this.responsable().trim() !== (a?.responsable ?? '')
      || this.motivo().trim() !== (a?.motivo ?? '')
      || this.proximaAccion().trim() !== (a?.proximaAccion ?? '')
      || this.fechaSeguimiento() !== (a?.fechaSeguimiento ?? '');
  });

  constructor() {
    effect(() => this.cargar(this.expedienteId()));
  }

  private cargar(id: number): void {
    this.cargando.set(true);
    this.api.seguimiento(id).subscribe({
      next: h => { this.historial.set(h); this.llenar(h.decision); this.cargando.set(false); },
      error: () => { this.error.set('No pude leer la decisión. ¿Está corriendo el visor?'); this.cargando.set(false); },
    });
  }

  private llenar(s: Seguimiento | null): void {
    this.estado.set(s?.estado ?? 'SIN_REVISAR');
    this.responsable.set(s?.responsable ?? '');
    this.motivo.set(s?.motivo ?? '');
    this.proximaAccion.set(s?.proximaAccion ?? '');
    this.fechaSeguimiento.set(s?.fechaSeguimiento ?? '');
  }

  /** Toma el nombre escrito en «¿Quién eres?» si todavía no hay uno. */
  private firma(): string | null {
    if (!this.autor.nombre() && this.nombreNuevo().trim()) this.autor.poner(this.nombreNuevo());
    if (!this.autor.nombre()) {
      this.error.set('Escribe tu nombre en «¿Quién eres?» antes de guardar.');
      return null;
    }
    return this.autor.nombre();
  }

  protected guardar(): void {
    this.error.set('');
    if (this.estado() === 'NO_PARTICIPAMOS' && !this.motivo().trim()) {
      this.error.set('Para «No participamos» escribe el motivo: sirve para aprender qué no conviene.');
      return;
    }
    const autor = this.firma();
    if (!autor) return;
    this.guardando.set(true);
    this.api.decidir(this.expedienteId(), {
      estado: this.estado(),
      responsable: this.responsable().trim() || null,
      motivo: this.motivo().trim() || null,
      proximaAccion: this.proximaAccion().trim() || null,
      fechaSeguimiento: this.fechaSeguimiento() || null,
      autor,
    }).subscribe({
      next: s => {
        this.guardando.set(false);
        this.guardado.emit(s);
        this.avisar('Guardado');
        this.recargarHistorial();
      },
      error: (e: HttpErrorResponse) => { this.guardando.set(false); this.error.set(this.mensaje(e)); },
    });
  }

  protected anotar(): void {
    this.error.set('');
    const autor = this.firma();
    if (!autor || !this.nota().trim()) return;
    this.guardando.set(true);
    this.api.anotar(this.expedienteId(), this.nota().trim(), autor).subscribe({
      next: n => {
        this.guardando.set(false);
        this.nota.set('');
        const h = this.historial();
        if (h) this.historial.set({ ...h, notas: [n, ...h.notas] });
        this.avisar('Nota agregada');
      },
      error: (e: HttpErrorResponse) => { this.guardando.set(false); this.error.set(this.mensaje(e)); },
    });
  }

  private recargarHistorial(): void {
    this.api.seguimiento(this.expedienteId()).subscribe(h => { this.historial.set(h); this.llenar(h.decision); });
  }

  private temporizador: ReturnType<typeof setTimeout> | undefined;
  private avisar(texto: string): void {
    this.aviso.set(texto);
    clearTimeout(this.temporizador);
    this.temporizador = setTimeout(() => this.aviso.set(''), 2500);
  }

  private mensaje(e: HttpErrorResponse): string {
    if (e.status === 0) return 'Sin conexión con el visor. ¿Está corriendo?';
    return e.error?.mensaje ?? `No se pudo guardar (error ${e.status}).`;
  }

  protected campo(c: string): string {
    return CAMPOS[c] ?? c;
  }

  protected valor(m: Movimiento, v: string | null): string {
    if (v == null || v === '') return '(vacío)';
    if (m.campo === 'estado') return textoDecision(v);
    if (m.campo === 'fechaSeguimiento') return fechaCorta(v);
    return v;
  }
}
