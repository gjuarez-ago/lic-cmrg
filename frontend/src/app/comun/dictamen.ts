import { Component, computed, input } from '@angular/core';
import { etiqueta } from './etiquetas';

/** Insignia de estado como las de la intranet. Siempre icono + texto: el color nunca va solo. */
@Component({
  selector: 'app-estado',
  template: `
    <span [class]="'inline-flex items-center gap-1 rounded-full border font-bold uppercase tracking-wider whitespace-nowrap '
                   + (grande() ? 'px-3 py-1 text-xs ' : 'px-2.5 py-0.5 text-[10px] ') + colores()"
          [attr.title]="titulo() || null">
      <svg [class]="grande() ? 'h-3.5 w-3.5' : 'h-3 w-3'" viewBox="0 0 20 20" fill="currentColor" aria-hidden="true">
        @switch (tipo()) {
          @case ('bien') { <path fill-rule="evenodd" d="M16.7 5.3a1 1 0 010 1.4l-8 8a1 1 0 01-1.4 0l-4-4a1 1 0 111.4-1.4L8 12.58l7.3-7.3a1 1 0 011.4 0z" clip-rule="evenodd"/> }
          @case ('mal') { <path fill-rule="evenodd" d="M4.3 4.3a1 1 0 011.4 0L10 8.58l4.3-4.3a1 1 0 111.4 1.42L11.42 10l4.3 4.3a1 1 0 01-1.42 1.4L10 11.42l-4.3 4.3a1 1 0 01-1.4-1.42L8.58 10l-4.3-4.3a1 1 0 010-1.4z" clip-rule="evenodd"/> }
          @case ('aviso') { <path fill-rule="evenodd" d="M8.26 3.1c.77-1.36 2.72-1.36 3.48 0l5.58 9.92c.75 1.34-.21 2.98-1.74 2.98H4.42c-1.53 0-2.49-1.64-1.74-2.98L8.26 3.1zM11 13a1 1 0 11-2 0 1 1 0 012 0zm-1-8a1 1 0 00-1 1v3a1 1 0 002 0V6a1 1 0 00-1-1z" clip-rule="evenodd"/> }
          @default { <path fill-rule="evenodd" d="M18 10a8 8 0 11-16 0 8 8 0 0116 0zm-7-4a1 1 0 11-2 0 1 1 0 012 0zM9 9a1 1 0 000 2v3a1 1 0 001 1h1a1 1 0 100-2v-3a1 1 0 00-1-1H9z" clip-rule="evenodd"/> }
        }
      </svg>
      {{ texto() }}
    </span>`,
})
export class EstadoChip {
  readonly valor = input.required<string>();
  readonly titulo = input<string>('');
  readonly etiquetaPropia = input<string>('');
  readonly grande = input(false);

  protected readonly tipo = computed(() => {
    const v = this.valor();
    if (v === 'CONVIENE' || v === 'PASA') return 'bien';
    if (v === 'NO_CONVIENE' || v === 'FALLA') return 'mal';
    if (v === 'INFO') return 'info';
    return 'aviso';
  });
  protected readonly colores = computed(() => ({
    bien: 'bg-emerald-100 text-emerald-800 border-emerald-200',
    mal: 'bg-red-100 text-red-800 border-red-200',
    aviso: 'bg-amber-100 text-amber-800 border-amber-200',
    info: 'bg-slate-100 text-slate-600 border-slate-200',
  })[this.tipo()]);
  protected readonly texto = computed(() => {
    if (this.etiquetaPropia()) return this.etiquetaPropia();
    const v = this.valor();
    return v === 'PASA' ? 'Pasa' : v === 'FALLA' ? 'Falla' : v === 'INFO' ? 'Info' : etiqueta(v);
  });
}

/** Insignia del plazo: urgencia por días restantes, con los colores de prioridad de la intranet. */
@Component({
  selector: 'app-plazo',
  template: `<span [class]="'inline-flex items-center gap-1 px-2 py-0.5 rounded text-[10px] font-bold border whitespace-nowrap ' + clase()">
    <svg class="h-3 w-3" fill="none" viewBox="0 0 24 24" stroke="currentColor" aria-hidden="true"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M12 8v4l3 3m6-3a9 9 0 11-18 0 9 9 0 0118 0z"/></svg>
    {{ texto() }}</span>`,
})
export class PlazoChip {
  readonly dias = input<number | null>(null);
  readonly vencido = input(false);

  protected readonly texto = computed(() => {
    const d = this.dias();
    if (d == null) return 'Sin fecha';
    if (this.vencido()) return 'Vencido';
    if (d === 0) return 'Hoy';
    if (d === 1) return 'Mañana';
    return `${d} días`;
  });
  protected readonly clase = computed(() => {
    const d = this.dias();
    if (d == null || this.vencido()) return 'bg-slate-100 text-slate-500 border-slate-200';
    if (d <= 2) return 'bg-red-100 text-red-800 border-red-200';
    if (d <= 7) return 'bg-orange-100 text-orange-800 border-orange-200';
    return 'bg-slate-100 text-slate-700 border-slate-200';
  });
}
