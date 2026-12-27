import { Routes } from '@angular/router';

export const routes: Routes = [
  { path: '', loadComponent: () => import('./tablero/tablero').then(m => m.Tablero), title: 'Expedientes · CMRG' },
  { path: 'expedientes/:id', loadComponent: () => import('./ficha/ficha').then(m => m.Ficha), title: 'Expediente · CMRG' },
  { path: 'busquedas', loadComponent: () => import('./busquedas/busquedas').then(m => m.BusquedasPagina), title: 'Búsquedas · CMRG' },
  { path: 'reglas', loadComponent: () => import('./reglas/reglas').then(m => m.ReglasPagina), title: 'Reglas go / no-go · CMRG' },
  { path: 'perfil', loadComponent: () => import('./perfil/perfil').then(m => m.Perfil), title: 'Perfil · CMRG' },
  { path: '**', redirectTo: '' },
];
