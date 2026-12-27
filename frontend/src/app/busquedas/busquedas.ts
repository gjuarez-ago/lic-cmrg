import { HttpErrorResponse } from '@angular/common/http';
import { Component, computed, inject, signal } from '@angular/core';
import { Api, Busqueda, Busquedas, Criterios, ResultadoBusqueda } from '../api';
import { etiqueta } from '../comun/etiquetas';
import { ListaResultados } from './lista-resultados';

type Lista = 'estados' | 'portales' | 'especialidades';
type Numero = 'dias_minimos' | 'capital_maximo' | 'experiencia_maxima_anios' | 'contratos_maximos' | 'precio_minimo' | 'precio_maximo';

const LISTAS: { clave: Lista; texto: string }[] = [
  { clave: 'estados', texto: 'Estados' },
  { clave: 'portales', texto: 'Portales' },
  { clave: 'especialidades', texto: 'Especialidades' },
];
const NUMEROS: { clave: Numero; texto: string; ayuda: string }[] = [
  { clave: 'dias_minimos', texto: 'Días para preparar', ayuda: 'Mínimo que debe quedar' },
  { clave: 'capital_maximo', texto: 'Capital contable de CMRG ($)', ayuda: 'El que puedes comprobar' },
  { clave: 'experiencia_maxima_anios', texto: 'Años de experiencia', ayuda: 'Los que puedes comprobar' },
  { clave: 'contratos_maximos', texto: 'Contratos terminados', ayuda: 'Los que puedes comprobar' },
  { clave: 'precio_minimo', texto: 'Precio desde ($)', ayuda: 'Según el precio máximo de las bases' },
  { clave: 'precio_maximo', texto: 'Precio hasta ($)', ayuda: 'Según el precio máximo de las bases' },
];

const separar = (t: string) => t.split(',').map(x => x.trim()).filter(Boolean);
const numero = (n: number) => n.toLocaleString('es-MX');

@Component({
  selector: 'app-busquedas',
  imports: [ListaResultados],
  template: `
    <div class="mb-6 flex flex-wrap items-start justify-between gap-4">
      <div>
        <h2 class="text-2xl font-bold text-kmg-dark">Búsquedas</h2>
        <p class="text-sm text-slate-500 mt-1">Di qué te interesa y qué puede cumplir CMRG. De lunes a viernes a las 9:00 se revisan y te avisa de las nuevas.</p>
      </div>
      @if (datos() && !abierto()) {
        <button type="button" class="boton-oscuro" (click)="abrir(null)">Nueva búsqueda</button>
      }
    </div>

    @if (error(); as e) {
      <p role="alert" class="bg-red-50 border-l-4 border-red-500 p-4 rounded-r-lg text-sm text-red-700 mb-6">{{ e }}</p>
    }

    @if (abierto()) {
      <form class="tarjeta p-5 sm:p-6 mb-6 flex flex-col gap-5" (submit)="$event.preventDefault(); guardar()">
        <h3 class="text-lg font-bold text-kmg-dark">{{ original() === null ? 'Nueva búsqueda' : 'Editar búsqueda' }}</h3>
        <label class="block">
          <span class="etiqueta mb-1">Nombre</span>
          <input class="campo" maxlength="80" [value]="nombre()" (input)="nombre.set(texto($event))" placeholder="Ej.: Pintura y mantenimiento en Colima">
        </label>
        <div class="grid grid-cols-1 md:grid-cols-2 gap-4">
          <label class="block">
            <span class="etiqueta mb-1">El título debe decir alguna (separa con comas)</span>
            <input class="campo" [value]="palabras()" (input)="cambia(palabras, $event)" placeholder="pintur, mantenimiento, jardin">
            <span class="text-[11px] text-slate-400">Basta el inicio: «pintur» encuentra pintura y pinturas.</span>
          </label>
          <label class="block">
            <span class="etiqueta mb-1">Descartar si el título dice (separa con comas)</span>
            <input class="campo" [value]="excluir()" (input)="cambia(excluir, $event)" placeholder="vehículos, montacargas">
          </label>
        </div>
        @for (l of listas; track l.clave) {
          <fieldset>
            <legend class="etiqueta mb-2">{{ l.texto }} (sin marcar: todos)</legend>
            <div class="flex flex-wrap gap-2">
              @for (o of opciones(l.clave); track o) {
                <button type="button" (click)="alternar(l.clave, o)" [attr.aria-pressed]="marcada(l.clave, o)"
                        [class]="'px-3 py-1.5 rounded-lg border text-xs font-bold transition-all ' + (marcada(l.clave, o)
                          ? 'bg-emerald-50 text-emerald-700 border-emerald-300' : 'bg-white text-slate-500 border-slate-200 hover:border-slate-300')">{{ etiqueta(o) }}</button>
              }
            </div>
          </fieldset>
        }
        <div class="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-4">
          @for (n of numeros; track n.clave) {
            <label class="block">
              <span class="etiqueta mb-1">{{ n.texto }}</span>
              <input class="campo" type="number" min="0" step="any" [value]="valores()[n.clave] ?? ''" (input)="poner(n.clave, $event)">
              <span class="text-[11px] text-slate-400">{{ n.ayuda }}</span>
            </label>
          }
        </div>
        <div class="flex flex-wrap gap-x-6 gap-y-2 text-sm text-slate-700">
          <label class="flex items-center gap-2"><input type="checkbox" [checked]="sinRepse()" (change)="marca(sinRepse, $event)"> Descartar las que piden REPSE</label>
          <label class="flex items-center gap-2"><input type="checkbox" [checked]="conAnticipo()" (change)="marca(conAnticipo, $event)"> Solo con anticipo</label>
          <label class="flex items-center gap-2"><input type="checkbox" [checked]="activa()" (change)="activa.set(palomeado($event))"> Avisarme cada día</label>
        </div>

        @if (errorForma(); as e) {
          <p role="alert" class="text-xs font-semibold text-red-700 bg-red-50 border border-red-200 rounded-lg px-3 py-2">{{ e }}</p>
        }
        <div class="flex flex-wrap gap-3">
          <button type="submit" class="boton-oscuro disabled:opacity-50 disabled:cursor-not-allowed" [disabled]="ocupado() || !nombre().trim() || !hayCriterios()">Guardar</button>
          <button type="button" class="boton-claro disabled:opacity-50" (click)="probar()" [disabled]="ocupado() || !hayCriterios()">{{ ocupado() ? 'Un momento…' : 'Probar sin guardar' }}</button>
          <button type="button" class="boton-claro" (click)="cerrar()">Cancelar</button>
        </div>
        <div aria-live="polite">
          @if (prueba(); as p) { <app-lista-resultados [resultado]="p" /> }
        </div>
      </form>
    }

    @if (datos(); as d) {
      @for (b of d.busquedas; track b.nombre) {
        <section class="tarjeta p-5 sm:p-6 mb-6">
          <div class="flex flex-wrap items-start justify-between gap-3">
            <div class="min-w-0">
              <h3 class="text-lg font-bold text-kmg-dark break-words">{{ b.nombre }}
                @if (!b.activa) { <span class="align-middle text-xs font-bold border rounded-full px-3 py-1 bg-slate-50 text-slate-500 border-slate-200">En pausa</span> }
              </h3>
              <p class="text-xs text-slate-500 mt-1">{{ describir(b.criterios) }}</p>
            </div>
            <div class="flex flex-wrap gap-2">
              <button type="button" class="boton-claro" (click)="abrir(b)" [disabled]="ocupado()">Editar</button>
              <button type="button" class="boton-claro" (click)="pausar(b)" [disabled]="ocupado()">{{ b.activa ? 'Pausar' : 'Activar' }}</button>
              @if (porBorrar() === b.nombre) {
                <button type="button" class="boton-claro !text-red-700 !border-red-300" (click)="borrar(b)" [disabled]="ocupado()">Sí, borrar</button>
                <button type="button" class="boton-claro" (click)="porBorrar.set(null)">No</button>
              } @else {
                <button type="button" class="boton-claro" (click)="porBorrar.set(b.nombre)" [disabled]="ocupado()">Borrar</button>
              }
            </div>
          </div>
          <app-lista-resultados class="block mt-4" [resultado]="b" />
        </section>
      } @empty {
        @if (!abierto()) {
          <div class="tarjeta p-10 text-center">
            <p class="font-bold text-slate-700">Todavía no hay búsquedas</p>
            <p class="text-sm text-slate-500 mt-1">Crea la primera aquí, o pídesela a Claude con tus palabras.</p>
          </div>
        }
      }
    } @else if (!error()) {
      <div class="text-center py-20">
        <div class="inline-block animate-spin rounded-full h-8 w-8 border-4 border-slate-300 border-t-kmg-green"></div>
      </div>
    }
  `,
})
export class BusquedasPagina {
  private readonly api = inject(Api);
  protected readonly listas = LISTAS;
  protected readonly numeros = NUMEROS;
  protected readonly etiqueta = etiqueta;

  protected readonly datos = signal<Busquedas | null>(null);
  protected readonly error = signal<string | null>(null);
  protected readonly errorForma = signal<string | null>(null);
  protected readonly ocupado = signal(false);
  protected readonly porBorrar = signal<string | null>(null);

  protected readonly abierto = signal(false);
  /** Nombre con el que está guardada la que se edita; null si es nueva. */
  protected readonly original = signal<string | null>(null);
  protected readonly nombre = signal('');
  protected readonly palabras = signal('');
  protected readonly excluir = signal('');
  protected readonly valores = signal<Criterios>({});
  protected readonly sinRepse = signal(false);
  protected readonly conAnticipo = signal(false);
  protected readonly activa = signal(true);
  protected readonly prueba = signal<ResultadoBusqueda | null>(null);

  private readonly criterios = computed<Criterios>(() => {
    const c: Criterios = { ...this.valores() };
    const palabras = separar(this.palabras());
    const excluir = separar(this.excluir());
    if (palabras.length) c.palabras = palabras;
    if (excluir.length) c.excluir = excluir;
    if (this.sinRepse()) c.sin_repse = true;
    if (this.conAnticipo()) c.con_anticipo = true;
    return c;
  });
  protected readonly hayCriterios = computed(() => Object.keys(this.criterios()).length > 0);

  constructor() {
    this.cargar();
  }

  private cargar(): void {
    this.api.busquedas().subscribe({
      next: d => { this.datos.set(d); this.error.set(null); },
      error: (e: HttpErrorResponse) => this.error.set(e.error?.mensaje ?? 'No hay respuesta del visor. Revisa que siga abierto en esta PC.'),
    });
  }

  protected abrir(b: Busqueda | null): void {
    const { palabras, excluir, sin_repse, con_anticipo, ...resto } = b?.criterios ?? {};
    this.original.set(b?.nombre ?? null);
    this.nombre.set(b?.nombre ?? '');
    this.palabras.set((palabras ?? []).join(', '));
    this.excluir.set((excluir ?? []).join(', '));
    this.sinRepse.set(!!sin_repse);
    this.conAnticipo.set(!!con_anticipo);
    this.valores.set(resto);
    this.activa.set(b?.activa ?? true);
    this.prueba.set(null);
    this.errorForma.set(null);
    this.abierto.set(true);
    scrollTo({ top: 0, behavior: 'smooth' });
  }

  protected cerrar(): void {
    this.abierto.set(false);
  }

  protected probar(): void {
    this.ocupado.set(true);
    this.errorForma.set(null);
    this.api.probarBusqueda(this.criterios()).subscribe({
      next: r => { this.prueba.set(r); this.ocupado.set(false); },
      error: e => this.fallo(e, this.errorForma),
    });
  }

  protected guardar(): void {
    if (this.ocupado() || !this.nombre().trim() || !this.hayCriterios()) return;
    this.ocupado.set(true);
    this.errorForma.set(null);
    this.api.guardarBusqueda({ nombre: this.nombre().trim(), original: this.original(), criterios: this.criterios(), activa: this.activa() })
      .subscribe({ next: () => { this.cerrar(); this.listo(); }, error: e => this.fallo(e, this.errorForma) });
  }

  protected pausar(b: Busqueda): void {
    this.ocupado.set(true);
    this.api.guardarBusqueda({ nombre: b.nombre, original: b.nombre, criterios: b.criterios, activa: !b.activa })
      .subscribe({ next: () => this.listo(), error: e => this.fallo(e, this.error) });
  }

  protected borrar(b: Busqueda): void {
    this.ocupado.set(true);
    this.api.borrarBusqueda(b.nombre).subscribe({
      next: () => { if (this.original() === b.nombre) this.cerrar(); this.listo(); },
      error: e => this.fallo(e, this.error),
    });
  }

  private listo(): void {
    this.ocupado.set(false);
    this.porBorrar.set(null);
    this.cargar();
  }

  private fallo(e: HttpErrorResponse, donde: typeof this.error): void {
    donde.set(e.error?.mensaje ?? 'No hay respuesta del visor. Revisa que siga abierto en esta PC.');
    this.ocupado.set(false);
  }

  // Al cambiar un criterio, la prueba anterior ya no corresponde.
  protected cambia(s: typeof this.palabras, e: Event): void { s.set(this.texto(e)); this.prueba.set(null); }
  protected marca(s: typeof this.sinRepse, e: Event): void { s.set(this.palomeado(e)); this.prueba.set(null); }

  protected poner(clave: Numero, e: Event): void {
    const t = this.texto(e);
    const { [clave]: _, ...resto } = this.valores();
    this.valores.set(t === '' ? resto : { ...resto, [clave]: Number(t) });
    this.prueba.set(null);
  }

  protected marcada(l: Lista, o: string): boolean { return this.valores()[l]?.includes(o) ?? false; }

  protected alternar(l: Lista, o: string): void {
    const { [l]: antes = [], ...resto } = this.valores();
    const nuevas = antes.includes(o) ? antes.filter(x => x !== o) : [...antes, o];
    this.valores.set(nuevas.length ? { ...resto, [l]: nuevas } : resto);
    this.prueba.set(null);
  }

  /** Las del autopiloto, más las que ya tenga la búsqueda (Claude pudo guardar otro estado). */
  protected opciones(l: Lista): string[] {
    return [...new Set([...(this.datos()?.opciones[l] ?? []), ...(this.valores()[l] ?? [])])];
  }

  protected texto(e: Event): string { return (e.target as HTMLInputElement).value; }
  protected palomeado(e: Event): boolean { return (e.target as HTMLInputElement).checked; }

  protected describir(c: Criterios): string {
    const p: string[] = [];
    if (c.palabras) p.push(`dice ${c.palabras.join(' o ')}`);
    if (c.excluir) p.push(`sin ${c.excluir.join(', ')}`);
    for (const { clave } of LISTAS) if (c[clave]) p.push(c[clave].map(etiqueta).join(', '));
    if (c.dias_minimos != null) p.push(`al menos ${numero(c.dias_minimos)} días`);
    if (c.capital_maximo != null) p.push(`capital hasta $${numero(c.capital_maximo)}`);
    if (c.experiencia_maxima_anios != null) p.push(`hasta ${numero(c.experiencia_maxima_anios)} años de experiencia`);
    if (c.contratos_maximos != null) p.push(`hasta ${numero(c.contratos_maximos)} contratos`);
    if (c.precio_minimo != null) p.push(`precio desde $${numero(c.precio_minimo)}`);
    if (c.precio_maximo != null) p.push(`precio hasta $${numero(c.precio_maximo)}`);
    if (c.sin_repse) p.push('sin REPSE');
    if (c.con_anticipo) p.push('con anticipo');
    return p.join(' · ');
  }
}
