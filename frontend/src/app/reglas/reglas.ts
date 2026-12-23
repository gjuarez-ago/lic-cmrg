import { Component, inject } from '@angular/core';
import { toSignal } from '@angular/core/rxjs-interop';
import { catchError, of } from 'rxjs';
import { Api } from '../api';
import { EstadoChip } from '../comun/dictamen';
import { etiqueta } from '../comun/etiquetas';

@Component({
  selector: 'app-reglas',
  imports: [EstadoChip],
  template: `
    <div class="mb-8">
      <h2 class="text-2xl font-bold text-kmg-dark">Reglas go / no-go</h2>
      <p class="text-sm text-slate-500 mt-1">Un pre-filtro para ordenar el trabajo comercial: no aprueba nada, y lo que no se sabe va a revisión.</p>
    </div>

    <div class="grid grid-cols-1 md:grid-cols-3 gap-4 mb-6">
      <div class="tarjeta p-5"><app-estado valor="CONVIENE" /><p class="text-sm text-slate-600 mt-2">Todas las reglas pasan.</p></div>
      <div class="tarjeta p-5"><app-estado valor="REVISAR" /><p class="text-sm text-slate-600 mt-2">Alguna regla necesita que una persona la vea.</p></div>
      <div class="tarjeta p-5"><app-estado valor="NO_CONVIENE" /><p class="text-sm text-slate-600 mt-2">Alguna regla falla.</p></div>
    </div>

    @if (reglas(); as r) {
      <div class="tarjeta overflow-hidden mb-6">
        <table class="w-full text-left border-collapse">
          <thead>
            <tr class="bg-slate-50 border-b border-slate-200">
              <th class="px-5 py-4 text-[10px] font-bold text-slate-400 uppercase tracking-wider w-44">Regla</th>
              <th class="px-5 py-4 text-[10px] font-bold text-slate-400 uppercase tracking-wider"><app-estado valor="PASA" /></th>
              <th class="px-5 py-4 text-[10px] font-bold text-slate-400 uppercase tracking-wider"><app-estado valor="REVISAR" /></th>
              <th class="px-5 py-4 text-[10px] font-bold text-slate-400 uppercase tracking-wider"><app-estado valor="FALLA" /></th>
            </tr>
          </thead>
          <tbody class="divide-y divide-slate-100 text-xs text-slate-700 align-top">
            <tr>
              <td class="px-5 py-4 font-bold text-kmg-dark">Cobertura</td>
              <td class="px-5 py-4">Unidad activa: <strong>{{ lista(r.unidadesActivas) }}</strong></td>
              <td class="px-5 py-4">Cobertura por confirmar (p. ej. Jalisco sin municipios autorizados) u otra unidad</td>
              <td class="px-5 py-4">Fuera de cobertura</td>
            </tr>
            <tr>
              <td class="px-5 py-4 font-bold text-kmg-dark">Especialidad</td>
              <td class="px-5 py-4"><strong>{{ lista(r.especialidadesAceptadas) }}</strong></td>
              <td class="px-5 py-4">Sin especialidad detectada o no listada</td>
              <td class="px-5 py-4"><strong>{{ lista(r.especialidadesRechazadas) }}</strong></td>
            </tr>
            <tr>
              <td class="px-5 py-4 font-bold text-kmg-dark">Plazo</td>
              <td class="px-5 py-4"><strong>{{ r.diasMinimos }} días</strong> naturales o más antes de la presentación de proposiciones</td>
              <td class="px-5 py-4">Menos de {{ r.diasMinimos }} días, o sin fecha</td>
              <td class="px-5 py-4">La presentación ya pasó</td>
            </tr>
            <tr>
              <td class="px-5 py-4 font-bold text-kmg-dark">Estatus en el portal</td>
              <td class="px-5 py-4">Cualquier otro (si el portal no lo informa, no cuenta)</td>
              <td class="px-5 py-4 text-slate-400">—</td>
              <td class="px-5 py-4">Contiene: {{ r.estatusDescartados.join(', ') }}</td>
            </tr>
            <tr>
              <td class="px-5 py-4 font-bold text-kmg-dark">Expediente</td>
              <td class="px-5 py-4">Bases completas y verificadas</td>
              <td class="px-5 py-4">Bases incompletas o sin descargar</td>
              <td class="px-5 py-4 text-slate-400">— (nunca falla)</td>
            </tr>
          </tbody>
        </table>
      </div>

      <div class="bg-blue-50 border-l-4 border-blue-500 p-4 rounded-r-lg shadow-sm">
        <h3 class="text-sm font-bold text-blue-800">¿Cómo se cambian?</h3>
        <p class="text-sm text-blue-700 mt-0.5">
          En la sección <code class="font-mono text-xs bg-white/60 px-1 rounded">visor.reglas</code> de
          <code class="font-mono text-xs bg-white/60 px-1 rounded">C:\\CMRG\\cmrg-visor\\backend\\src\\main\\resources\\application.yml</code>;
          luego se recompila y se reinicia. Cuando el sistema pase a la base de datos se editarán desde aquí.
          La especialidad sale de palabras clave de cmrg-bases: es una señal, no una certeza.
        </p>
      </div>
    } @else {
      <div class="text-center py-20">
        <div class="inline-block animate-spin rounded-full h-8 w-8 border-4 border-slate-300 border-t-kmg-green"></div>
      </div>
    }
  `,
})
export class ReglasPagina {
  private readonly api = inject(Api);
  protected readonly reglas = toSignal(this.api.reglas().pipe(catchError(() => of(null))));
  protected lista(claves: string[]): string {
    return claves.map(etiqueta).join(', ') || '—';
  }
}
