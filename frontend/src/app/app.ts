import { Component } from '@angular/core';
import { RouterOutlet } from '@angular/router';
import { Barra } from './comun/barra';

@Component({
  selector: 'app-root',
  imports: [RouterOutlet, Barra],
  template: `
    <div class="min-h-screen flex flex-col bg-slate-50 font-sans">
      <app-barra />
      <main class="flex-1 max-w-7xl w-full mx-auto p-4 sm:p-6 lg:p-8"><router-outlet /></main>
    </div>
  `,
})
export class App {}
