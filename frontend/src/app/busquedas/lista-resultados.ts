import { Component, computed, input } from '@angular/core';
import { RouterLink } from '@angular/router';
import { ResultadoBusqueda } from '../api';
import { etiqueta } from '../comun/etiquetas';

const FECHA = new Intl.DateTimeFormat('es-MX', { dateStyle: 'medium', timeStyle: 'short' });

/** Lo que encontró una búsqueda. "Cumple" es solo respecto a los criterios escritos. */
@Component({
  selector: 'app-lista-resultados',
  imports: [RouterLink],
  template: `
    <p class="text-sm text-slate-600">
      <strong class="text-emerald-700">{{ resultado().total.CUMPLE }}</strong> cumplen ·
      <strong class="text-amber-700">{{ resultado().total.POR_CONFIRMAR }}</strong> por confirmar ·
      {{ resultado().total.NO_CUMPLE }} no cumplen
    </p>
    @for (a of resultado().avisos; track a) {
      <p class="mt-2 text-xs text-amber-800 bg-amber-50 border border-amber-200 rounded-lg px-3 py-2">{{ a }}</p>
    }
    @if (filas().length) {
      <ul class="mt-3 divide-y divide-slate-100 border border-slate-200 rounded-xl max-h-[28rem] overflow-y-auto custom-scrollbar">
        @for (l of filas(); track l.id) {
          <li class="p-3 sm:p-4">
            <div class="flex flex-wrap items-center gap-2">
              <span [class]="'text-[11px] font-bold border rounded-full px-2.5 py-0.5 ' + (l.veredicto === 'CUMPLE'
                  ? 'bg-emerald-50 text-emerald-700 border-emerald-200' : 'bg-amber-50 text-amber-700 border-amber-200')">{{ l.veredicto === 'CUMPLE' ? 'Cumple' : 'Por confirmar' }}</span>
              <span class="folio">{{ l.numero }}</span>
              <span class="text-xs text-slate-500">{{ etiqueta(l.estado) }} · cierra {{ l.fecha }}</span>
            </div>
            <a [routerLink]="['/expedientes', l.id]" class="block mt-1.5 text-sm font-semibold text-slate-800 hover:text-kmg-green break-words">{{ l.titulo ?? 'Sin título' }}</a>
            @if (l.aviso_hora) { <p class="mt-1 text-xs text-amber-800">{{ l.aviso_hora }}</p> }
            @if (l.por_confirmar) { <p class="mt-1 text-xs text-amber-800">Falta confirmar: {{ l.por_confirmar.join(' · ') }}</p> }
          </li>
        }
      </ul>
      <p class="mt-2 text-[11px] text-slate-400">Los requisitos se leen automáticamente: confírmalos en las bases antes de decidir.</p>
    }
  `,
})
export class ListaResultados {
  readonly resultado = input.required<ResultadoBusqueda>();
  protected readonly etiqueta = etiqueta;
  protected readonly filas = computed(() => this.resultado().licitaciones.map(l => ({
    ...l, fecha: l.cierra ? FECHA.format(new Date(l.cierra.replace(' ', 'T'))) : 'sin fecha',
  })));
}
