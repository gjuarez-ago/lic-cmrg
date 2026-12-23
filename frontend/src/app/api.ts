import { HttpClient, HttpParams } from '@angular/common/http';
import { Injectable, inject } from '@angular/core';
import { Observable } from 'rxjs';

export type ResultadoRegla = 'PASA' | 'REVISAR' | 'FALLA' | 'INFO';
export type ResultadoDictamen = 'CONVIENE' | 'REVISAR' | 'NO_CONVIENE';

export interface Regla { nombre: string; resultado: ResultadoRegla; motivo: string; }
export interface Dictamen { resultado: ResultadoDictamen; motivo: string; reglas: Regla[]; }

export interface Expediente {
  id: number;
  portal: string;
  numero: string;
  titulo: string | null;
  dependencia: string | null;
  estado: string | null;
  estadoNombre: string | null;
  municipio: string | null;
  unidad: string | null;
  especialidad: string | null;
  tipoProcedimiento: string | null;
  caracter: string | null;
  estatusPortal: string | null;
  fechaPublicacion: string | null;
  fechaLimite: string | null;
  fechaLimiteTexto: string | null;
  diasRestantes: number | null;
  vencido: boolean;
  estadoExpediente: string;
  docsEsperados: number | null;
  docsObtenidos: number | null;
  url: string | null;
  actualizado: string | null;
  dictamen: Dictamen;
}

export interface Documento {
  id: number;
  grupo: string;
  nombre: string;
  rutaEnZip: string;
  padreId: number | null;
  fechaPublicacion: string | null;
  descripcion: string | null;
  tipoDocumento: string | null;
  estado: string;
  version: number;
  advertencias: string | null;
  error: string | null;
  disponible: boolean;
  bytes: number | null;
  tipo: string | null;
}

export interface Fecha { evento: string; fecha: string; texto: string; pasada: boolean; }
export interface Evento { tipo: string; detalle: string | null; creado: string; }

export interface Detalle {
  expediente: Expediente;
  cronograma: Fecha[];
  datosPortal: Record<string, string>;
  gruposAnexos: { descripcion?: string; tipo?: string; archivos?: number }[];
  documentos: Documento[];
  eventos: Evento[];
  clasificacion: Record<string, unknown>;
}

export type Conteo = Partial<Record<string, number>>;

export interface Resumen {
  total: number;
  vigentes: number;
  completos: number;
  porVencer: number;
  urgentes: number;
  dictamenVigentes: Conteo;
  porPortal: Conteo;
  porEstado: Conteo;
  porUnidad: Conteo;
  porEspecialidad: Conteo;
  porExpediente: Conteo;
  documentos: { verificados: number; bytes: number };
  actualizado: string | null;
}

export interface Reglas {
  unidadesActivas: string[];
  especialidadesAceptadas: string[];
  especialidadesRechazadas: string[];
  diasMinimos: number;
  estatusDescartados: string[];
}

export interface Filtros {
  q?: string;
  portal?: string;
  estado?: string;
  unidad?: string;
  especialidad?: string;
  expediente?: string;
  dictamen?: string;
  vigentes?: boolean;
  venceEnDias?: number;
}

@Injectable({ providedIn: 'root' })
export class Api {
  private readonly http = inject(HttpClient);
  private readonly base = '/api/v1';

  resumen(): Observable<Resumen> {
    return this.http.get<Resumen>(`${this.base}/resumen`);
  }

  expedientes(f: Filtros): Observable<Expediente[]> {
    let params = new HttpParams();
    for (const [k, v] of Object.entries(f)) {
      if (v !== undefined && v !== null && v !== '') params = params.set(k, String(v));
    }
    return this.http.get<Expediente[]>(`${this.base}/expedientes`, { params });
  }

  detalle(id: number): Observable<Detalle> {
    return this.http.get<Detalle>(`${this.base}/expedientes/${id}`);
  }

  reglas(): Observable<Reglas> {
    return this.http.get<Reglas>(`${this.base}/reglas`);
  }

  urlArchivo(documentoId: number, descargar = false): string {
    return `${this.base}/documentos/${documentoId}/archivo${descargar ? '?descargar=true' : ''}`;
  }
}
