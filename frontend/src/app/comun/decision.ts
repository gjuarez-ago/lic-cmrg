import { Component, Injectable, computed, input, signal } from '@angular/core';
import { EstadoDecision } from '../api';

export interface InfoDecision {
  valor: EstadoDecision;
  texto: string;
  ayuda: string;
  colores: string;
  /** Trazo del icono (24x24, stroke). */
  icono: string;
}

/** En orden de avance. El color nunca va solo: siempre icono + texto. */
export const DECISIONES: InfoDecision[] = [
  { valor: 'SIN_REVISAR', texto: 'Sin revisar', ayuda: 'Nadie lo ha visto todavía',
    colores: 'bg-white text-slate-500 border-slate-300 border-dashed', icono: 'M12 8v4m0 4h.01M21 12a9 9 0 11-18 0 9 9 0 0118 0z' },
  { valor: 'EN_ANALISIS', texto: 'En análisis', ayuda: 'Alguien está revisando las bases',
    colores: 'bg-blue-50 text-blue-800 border-blue-200', icono: 'M21 21l-6-6m2-5a7 7 0 11-14 0 7 7 0 0114 0z' },
  { valor: 'PARTICIPAMOS', texto: 'Participamos', ayuda: 'Se prepara la propuesta',
    colores: 'bg-violet-50 text-violet-800 border-violet-200', icono: 'M9 5H7a2 2 0 00-2 2v12a2 2 0 002 2h10a2 2 0 002-2V7a2 2 0 00-2-2h-2M9 5a2 2 0 002 2h2a2 2 0 002-2M9 5a2 2 0 012-2h2a2 2 0 012 2m-6 9l2 2 4-4' },
  { valor: 'NO_PARTICIPAMOS', texto: 'No participamos', ayuda: 'Se descartó (con motivo)',
    colores: 'bg-slate-100 text-slate-700 border-slate-300', icono: 'M18.364 18.364A9 9 0 005.636 5.636m12.728 12.728A9 9 0 015.636 5.636m12.728 12.728L5.636 5.636' },
  { valor: 'PRESENTADA', texto: 'Presentada', ayuda: 'La propuesta ya se entregó',
    colores: 'bg-indigo-50 text-indigo-800 border-indigo-200', icono: 'M12 19l9 2-9-18-9 18 9-2zm0 0v-8' },
  { valor: 'GANADA', texto: 'Ganada', ayuda: 'Fallo a favor de CMRG',
    colores: 'bg-emerald-100 text-emerald-800 border-emerald-200', icono: 'M5 13l4 4L19 7' },
  { valor: 'PERDIDA', texto: 'Perdida', ayuda: 'Fallo a favor de otro licitante',
    colores: 'bg-rose-50 text-rose-800 border-rose-200', icono: 'M6 18L18 6M6 6l12 12' },
];

export function infoDecision(v: EstadoDecision | null | undefined): InfoDecision {
  return DECISIONES.find(d => d.valor === v) ?? DECISIONES[0];
}

export function textoDecision(v: string | null | undefined): string {
  return DECISIONES.find(d => d.valor === v)?.texto ?? '—';
}

/** Insignia de la decisión humana (distinta del dictamen automático). */
@Component({
  selector: 'app-decision',
  template: `
    <span [class]="'inline-flex items-center gap-1 rounded-full border font-bold whitespace-nowrap '
                   + (grande() ? 'px-3 py-1 text-xs ' : 'px-2.5 py-0.5 text-[10px] ') + info().colores"
          [attr.title]="info().ayuda">
      <svg [class]="grande() ? 'h-3.5 w-3.5' : 'h-3 w-3'" fill="none" viewBox="0 0 24 24" stroke="currentColor" aria-hidden="true">
        <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2.2" [attr.d]="info().icono"/>
      </svg>
      {{ info().texto }}
    </span>`,
})
export class DecisionChip {
  readonly valor = input<EstadoDecision | null | undefined>(null);
  readonly grande = input(false);
  protected readonly info = computed(() => infoDecision(this.valor()));
}

/**
 * Quién está usando el visor. No hay inicio de sesión: el nombre se pide una vez, se guarda en este
 * navegador y firma cada cambio del historial.
 */
@Injectable({ providedIn: 'root' })
export class Autor {
  readonly nombre = signal(localStorage.getItem('visor.autor') ?? '');

  poner(nombre: string): void {
    const n = nombre.trim().slice(0, 60);
    this.nombre.set(n);
    if (n) localStorage.setItem('visor.autor', n);
    else localStorage.removeItem('visor.autor');
  }
}

/** "2027-01-05" -> "05/01/2027". */
export function fechaCorta(iso: string | null | undefined): string {
  const m = iso?.match(/^(\d{4})-(\d{2})-(\d{2})/);
  return m ? `${m[3]}/${m[2]}/${m[1]}` : '';
}

/** "2026-12-23T10:15:00" -> "23/12/2026 10:15". */
export function momento(iso: string | null | undefined): string {
  const m = iso?.match(/^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2})/);
  return m ? `${m[3]}/${m[2]}/${m[1]} ${m[4]}:${m[5]}` : iso ?? '';
}
