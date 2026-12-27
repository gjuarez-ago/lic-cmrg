import { Component, input, output } from '@angular/core';
import { Requisitos } from '../api';

/** Lo que piden las bases, cada dato con su cita textual y su página para comprobarlo. */
@Component({
  selector: 'app-panel-requisitos',
  template: `
    <section class="tarjeta overflow-hidden">
      <div class="px-5 py-4 border-b border-slate-100">
        <h3 class="text-xs font-bold text-slate-800 uppercase tracking-wider">Qué piden para participar</h3>
      </div>
      @if (datos(); as r) {
        @if (r.aclaraciones.length) {
          <div class="mx-5 mt-4 bg-amber-50 border-l-4 border-amber-400 p-3 rounded-r-lg text-xs text-amber-900">
            <p class="font-bold">Hay aclaraciones que pueden cambiar estos datos. Revísalas:</p>
            <ul class="mt-1 space-y-0.5">
              @for (a of r.aclaraciones; track a.documento_id) {
                <li><button type="button" class="underline font-semibold text-left break-all"
                            (click)="abrir.emit({ id: a.documento_id, pagina: null })">{{ a.documento }}</button></li>
              }
            </ul>
          </div>
        }
        @if (!r.hay_bases) {
          <p class="px-5 pt-4 text-xs text-slate-600">No pude leer el documento principal de las bases.
            @if (r.items.length) { Lo de abajo sale solo de los anexos. } @else { Ábrelo en Documentos. }</p>
        }
        @if (r.items.length) {
          <ul class="divide-y divide-slate-100">
            @for (i of r.items; track i.clave) {
              <li class="px-5 py-3">
                @if (i.encontrado) {
                  <details>
                    <summary class="cursor-pointer flex flex-col sm:flex-row sm:items-baseline gap-x-4">
                      <span class="text-xs font-semibold text-slate-500 sm:w-52 shrink-0">{{ i.nombre }}</span>
                      <span class="text-sm font-bold flex-1" [class]="i.valor ? 'text-kmg-dark' : 'text-amber-700'">{{ i.valor ?? 'Lo mencionan: léelo en la cita' }}</span>
                      <span class="text-[11px] font-bold text-kmg-green-dark underline shrink-0">Ver cita</span>
                    </summary>
                    @for (c of i.citas; track $index) {
                      <blockquote class="mt-2 border-l-2 border-slate-200 pl-3 text-xs text-slate-600 break-words">
                        «{{ c.texto }}»
                        <button type="button" class="block mt-1 font-bold text-kmg-green-dark hover:underline text-left break-all"
                                (click)="abrir.emit({ id: c.documento_id, pagina: c.pagina })">
                          {{ c.documento }}@if (c.pagina) {, página {{ c.pagina }}}
                        </button>
                      </blockquote>
                    }
                  </details>
                } @else {
                  <div class="flex flex-col sm:flex-row sm:items-baseline gap-x-4">
                    <span class="text-xs font-semibold text-slate-500 sm:w-52 shrink-0">{{ i.nombre }}</span>
                    <span class="text-xs text-slate-500">No lo encontré en el texto</span>
                  </div>
                }
              </li>
            }
          </ul>
        }
        <div class="px-5 py-3 border-t border-slate-100 text-[11px] text-slate-500 space-y-1">
          <p>Lectura automática: confirma cada dato en su cita. «No lo encontré» no significa que no lo pidan.</p>
          @if (conOcr(r)) { <p>Algunas hojas son escaneadas: puede haber letras o números mal leídos.</p> }
          @if (r.sin_leer.length) {
            <details>
              <summary class="cursor-pointer font-bold text-amber-700">Archivos sin leer completos ({{ r.sin_leer.length }})</summary>
              @for (s of r.sin_leer; track $index) { <p class="break-words mt-1">{{ s.documento }}: {{ s.motivo }}</p> }
            </details>
          }
        </div>
      } @else {
        <p class="p-5 text-xs text-slate-500">Todavía no se han leído estas bases. Se leen solas en la próxima pasada, si no han vencido.</p>
      }
    </section>
  `,
})
export class PanelRequisitos {
  readonly datos = input.required<Requisitos | null>();
  readonly abrir = output<{ id: number; pagina: number | null }>();

  protected conOcr(r: Requisitos): boolean {
    return r.fuentes.some(f => f.ocr);
  }
}
