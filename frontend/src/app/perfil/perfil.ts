import { HttpErrorResponse } from '@angular/common/http';
import { Component, computed, inject, signal } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { catchError, exhaustMap, of, timer } from 'rxjs';
import { Api, Conexion } from '../api';

const ESTADOS = {
  CONECTADO: { texto: 'Conectado', clase: 'bg-emerald-50 text-emerald-700 border-emerald-200' },
  POR_COMPROBAR: { texto: 'Por comprobar', clase: 'bg-amber-50 text-amber-700 border-amber-200' },
  HAY_QUE_ENTRAR: { texto: 'Hay que entrar', clase: 'bg-red-50 text-red-700 border-red-200' },
} as const;

const FECHA = new Intl.DateTimeFormat('es-MX', {
  dateStyle: 'medium', timeStyle: 'short', timeZone: 'America/Mexico_City',
});

/** Cuenta de Compras MX. Aquí no hay campo de contraseña a propósito: se escribe en la ventana del portal. */
@Component({
  selector: 'app-perfil',
  template: `
    <div class="mb-8">
      <h2 class="text-2xl font-bold text-kmg-dark">Perfil</h2>
      <p class="text-sm text-slate-500 mt-1">Cuenta de Compras MX y proceso automático de lunes a viernes a las 9:00.</p>
    </div>

    @if (errorAccion() ?? error(); as e) {
      <p role="alert" class="bg-red-50 border-l-4 border-red-500 p-4 rounded-r-lg text-sm text-red-700 mb-6">{{ e }}</p>
    }

    @if (conexion(); as c) {
      <section class="tarjeta p-5 sm:p-6 mb-6">
        <div class="flex flex-wrap items-start justify-between gap-4">
          <div class="min-w-0">
            <div class="flex flex-wrap items-center gap-3">
              <h3 class="text-lg font-bold text-kmg-dark">Compras MX</h3>
              <span [class]="'text-xs font-bold border rounded-full px-3 py-1 ' + chip().clase">{{ chip().texto }}</span>
            </div>
            @if (c.motivo) { <p class="text-sm text-slate-600 mt-2">{{ c.motivo }}</p> }
            <p class="text-xs text-slate-500 mt-2">Última entrada: {{ fecha(c.ultimaEntrada) }}</p>
          </div>
          <button type="button" class="boton-oscuro disabled:opacity-50 disabled:cursor-not-allowed"
                  (click)="conectar()" [disabled]="c.enProceso || abriendo()">
            {{ c.enProceso || abriendo() ? 'En proceso…' : c.estado === 'CONECTADO' ? 'Volver a entrar' : 'Conectar' }}
          </button>
        </div>

        <div aria-live="polite">
          @if (c.fase && c.mensaje) {
            <p [class]="'mt-4 p-3 rounded-lg text-sm border ' + (fallo()
                ? 'bg-red-50 border-red-200 text-red-700' : 'bg-blue-50 border-blue-200 text-blue-800')">{{ c.mensaje }}</p>
          }
        </div>

        <ul class="mt-5 pt-4 border-t border-slate-100 text-xs text-slate-500 flex flex-col gap-1.5 list-disc pl-4">
          <li>La contraseña se escribe en la ventana oficial del portal. El visor no la ve ni la guarda.</li>
          <li>La sesión queda en esta PC, cifrada con tu usuario de Windows.</li>
          <li>CFE no necesita cuenta: se descarga aunque Compras MX no esté conectado.</li>
        </ul>
      </section>

      <section class="tarjeta p-5 sm:p-6">
        <div class="flex flex-wrap items-center justify-between gap-2">
          <h3 class="text-lg font-bold text-kmg-dark">Última pasada</h3>
          <span class="text-xs text-slate-500">{{ c.pasadaEnMarcha ? 'Hay una pasada en marcha' : fecha(c.ultimaPasada) }}</span>
        </div>
        <pre class="mt-3 bg-slate-50 border border-slate-200 rounded-xl p-4 text-xs text-slate-700 whitespace-pre-wrap break-words font-sans">{{ c.resumen ?? 'Todavía no hay ninguna.' }}</pre>
      </section>
    } @else if (!error()) {
      <div class="text-center py-20">
        <div class="inline-block animate-spin rounded-full h-8 w-8 border-4 border-slate-300 border-t-kmg-green"></div>
      </div>
    }
  `,
})
export class Perfil {
  private readonly api = inject(Api);
  protected readonly conexion = signal<Conexion | null>(null);
  protected readonly error = signal<string | null>(null);
  /** Aparte de `error`: la consulta periódica no debe borrarlo antes de que se lea. */
  protected readonly errorAccion = signal<string | null>(null);
  protected readonly abriendo = signal(false);
  protected readonly chip = computed(() => ESTADOS[this.conexion()?.estado ?? 'HAY_QUE_ENTRAR']);
  protected readonly fallo = computed(() => ['ERROR', 'SIN_SESION'].includes(this.conexion()?.fase ?? ''));

  constructor() {
    timer(0, 3000)
      .pipe(
        exhaustMap(() => this.api.conexion().pipe(catchError(() => of(null)))),
        takeUntilDestroyed(),
      )
      .subscribe(c => {
        if (c) this.conexion.set(c);
        this.error.set(c ? null : 'No hay respuesta del visor. Revisa que siga abierto en esta PC.');
      });
  }

  protected conectar(): void {
    this.abriendo.set(true);
    this.errorAccion.set(null);
    this.api.conectar().subscribe({
      next: c => {
        this.conexion.set(c);
        this.abriendo.set(false);
      },
      error: (e: HttpErrorResponse) => {
        this.errorAccion.set(e.error?.mensaje ?? 'No se pudo abrir la ventana de Compras MX.');
        this.abriendo.set(false);
      },
    });
  }

  protected fecha(valor: string | null): string {
    const d = valor ? new Date(valor) : null;
    return d && !isNaN(d.getTime()) ? FECHA.format(d) : 'nunca';
  }
}
