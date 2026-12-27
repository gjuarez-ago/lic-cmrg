import { Component, inject } from '@angular/core';
import { toSignal } from '@angular/core/rxjs-interop';
import { NavigationEnd, Router, RouterLink } from '@angular/router';
import { filter, map } from 'rxjs';

const SECCIONES = [
  { id: 'licitaciones', etiqueta: 'Licitaciones', ruta: '/' },
  { id: 'busquedas', etiqueta: 'Búsquedas', ruta: '/busquedas' },
  { id: 'reglas', etiqueta: 'Reglas', ruta: '/reglas' },
  { id: 'perfil', etiqueta: 'Perfil', ruta: '/perfil' },
] as const;

/** Barra superior con el mismo diseño que app-main-nav de la intranet. */
@Component({
  selector: 'app-barra',
  imports: [RouterLink],
  template: `
    <header class="bg-white border-b border-slate-200 shadow-sm shrink-0 sticky top-0 z-20">
      <div class="h-16 flex items-center justify-between gap-2 px-4 sm:px-6">
        <div class="flex items-center gap-3 sm:gap-6 min-w-0">
          <a routerLink="/" class="shrink-0"><img src="/icono.png" alt="CMRG" class="h-9 sm:h-10 w-auto object-contain"></a>
          <nav class="flex items-center gap-1 min-w-0 overflow-x-auto whitespace-nowrap bg-slate-100 p-1 rounded-lg border border-slate-200">
            @for (s of secciones; track s.id) {
              <a [routerLink]="s.ruta"
                 [class]="s.id === activa()
                   ? 'px-3 sm:px-4 py-1.5 rounded-md text-sm font-bold bg-white text-kmg-dark shadow-sm'
                   : 'px-3 sm:px-4 py-1.5 rounded-md text-sm font-bold text-slate-500 hover:text-slate-700 hover:bg-slate-200 transition-colors'">
                {{ s.etiqueta }}
              </a>
            }
          </nav>
        </div>
        <span class="hidden sm:inline-flex items-center gap-1.5 text-[10px] font-bold uppercase tracking-wider text-slate-400 bg-slate-50 border border-slate-200 rounded-full px-3 py-1"
              title="Lee la base de cmrg-bases sin modificarla; las decisiones van en una base propia. Solo abre en esta computadora.">
          <span class="h-1.5 w-1.5 rounded-full bg-kmg-green"></span> Solo en esta PC
        </span>
      </div>
    </header>
  `,
})
export class Barra {
  private readonly router = inject(Router);
  protected readonly secciones = SECCIONES;
  protected readonly activa = toSignal(
    this.router.events.pipe(
      filter((e): e is NavigationEnd => e instanceof NavigationEnd),
      map(e => SECCIONES.find(s => s.ruta !== '/' && e.urlAfterRedirects.startsWith(s.ruta))?.id ?? 'licitaciones'),
    ),
    { initialValue: 'licitaciones' as (typeof SECCIONES)[number]['id'] },
  );
}
