import { HttpClient, HttpParams } from '@angular/common/http';
import { Injectable, inject } from '@angular/core';
import { Observable } from 'rxjs';

export type ResultadoRegla = 'PASA' | 'REVISAR' | 'FALLA' | 'INFO';
export type ResultadoDictamen = 'CONVIENE' | 'REVISAR' | 'NO_CONVIENE';

export type EstadoDecision =
  'SIN_REVISAR' | 'EN_ANALISIS' | 'PARTICIPAMOS' | 'NO_PARTICIPAMOS' | 'PRESENTADA' | 'GANADA' | 'PERDIDA';

export interface Seguimiento {
  estado: EstadoDecision;
  responsable: string | null;
  motivo: string | null;
  proximaAccion: string | null;
  /** aaaa-mm-dd */
  fechaSeguimiento: string | null;
  actualizado: string;
  actualizadoPor: string;
}

export interface CambioDecision {
  estado: EstadoDecision;
  responsable: string | null;
  motivo: string | null;
  proximaAccion: string | null;
  fechaSeguimiento: string | null;
  autor: string;
}

export interface Nota { id: number; texto: string; autor: string; creada: string; }
export interface Movimiento { campo: string; antes: string | null; despues: string | null; autor: string; cuando: string; }
export interface Historial { decision: Seguimiento | null; notas: Nota[]; movimientos: Movimiento[]; }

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
  /** Por qué la hora puede no ser el límite real; null si no hay duda */
  avisoHora: string | null;
  diasRestantes: number | null;
  vencido: boolean;
  estadoExpediente: string;
  docsEsperados: number | null;
  docsObtenidos: number | null;
  url: string | null;
  actualizado: string | null;
  dictamen: Dictamen;
  seguimiento: Seguimiento | null;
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

export interface Cita { texto: string; documento_id: number; documento: string; pagina: number | null; }
export interface Requisito {
  clave: string;
  nombre: string;
  encontrado: boolean;
  /** null con encontrado = true: lo mencionan, pero hay que leerlo. */
  valor: string | null;
  citas: Cita[];
}
export interface Requisitos {
  items: Requisito[];
  fuentes: { documento_id: number; documento: string; ocr: boolean }[];
  hay_bases: boolean;
  sin_leer: { documento_id: number; documento: string; motivo: string }[];
  aclaraciones: { documento_id: number; documento: string }[];
}

export interface Detalle {
  expediente: Expediente;
  cronograma: Fecha[];
  datosPortal: Record<string, string>;
  gruposAnexos: { descripcion?: string; tipo?: string; archivos?: number }[];
  documentos: Documento[];
  eventos: Evento[];
  clasificacion: Record<string, unknown>;
  requisitos: Requisitos | null;
}

export type Conteo = Partial<Record<string, number>>;

export interface Resumen {
  total: number;
  vigentes: number;
  completos: number;
  porVencer: number;
  urgentes: number;
  seguimientosHoy: number;
  decisionVigentes: Conteo;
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

/** Cuenta de Compras MX. No incluye credenciales ni la sesión: el visor nunca las ve. */
export interface Conexion {
  estado: 'CONECTADO' | 'POR_COMPROBAR' | 'HAY_QUE_ENTRAR';
  motivo: string | null;
  ultimaEntrada: string | null;
  enProceso: boolean;
  fase: string | null;
  mensaje: string | null;
  pasadaEnMarcha: boolean;
  ultimaPasada: string | null;
  resumen: string | null;
}

/** Mismos nombres que interes.py de cmrg-bases, que es quien los aplica. */
export interface Criterios {
  palabras?: string[];
  excluir?: string[];
  estados?: string[];
  portales?: string[];
  especialidades?: string[];
  dias_minimos?: number;
  capital_maximo?: number;
  experiencia_maxima_anios?: number;
  contratos_maximos?: number;
  precio_minimo?: number;
  precio_maximo?: number;
  sin_repse?: boolean;
  con_anticipo?: boolean;
}
export interface Hallazgo {
  id: number;
  numero: string;
  titulo: string | null;
  portal: string;
  estado: string | null;
  dependencia: string | null;
  /** aaaa-mm-dd hh:mm, hora del centro de México */
  cierra: string | null;
  aviso_hora?: string;
  veredicto: 'CUMPLE' | 'POR_CONFIRMAR';
  por_confirmar?: string[];
}
export interface ResultadoBusqueda {
  criterios: Criterios;
  avisos: string[];
  total: { CUMPLE: number; POR_CONFIRMAR: number; NO_CUMPLE: number };
  licitaciones: Hallazgo[];
}
export interface Busqueda extends ResultadoBusqueda { nombre: string; activa: boolean; }
export interface Busquedas {
  busquedas: Busqueda[];
  opciones: { estados: string[]; portales: string[]; especialidades: string[] };
}
export interface CambioBusqueda { nombre: string; original: string | null; criterios: Criterios; activa: boolean; }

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
  decision?: string;
  tocaSeguimiento?: boolean;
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

  seguimiento(id: number): Observable<Historial> {
    return this.http.get<Historial>(`${this.base}/expedientes/${id}/seguimiento`);
  }

  decidir(id: number, cambio: CambioDecision): Observable<Seguimiento> {
    return this.http.put<Seguimiento>(`${this.base}/expedientes/${id}/decision`, cambio);
  }

  anotar(id: number, texto: string, autor: string): Observable<Nota> {
    return this.http.post<Nota>(`${this.base}/expedientes/${id}/notas`, { texto, autor });
  }

  reglas(): Observable<Reglas> {
    return this.http.get<Reglas>(`${this.base}/reglas`);
  }

  conexion(): Observable<Conexion> {
    return this.http.get<Conexion>(`${this.base}/conexion`);
  }

  conectar(): Observable<Conexion> {
    return this.http.post<Conexion>(`${this.base}/conexion`, {});
  }

  busquedas(): Observable<Busquedas> {
    return this.http.get<Busquedas>(`${this.base}/busquedas`);
  }

  probarBusqueda(c: Criterios): Observable<ResultadoBusqueda> {
    return this.http.post<ResultadoBusqueda>(`${this.base}/busquedas/probar`, c);
  }

  guardarBusqueda(b: CambioBusqueda): Observable<unknown> {
    return this.http.post(`${this.base}/busquedas`, b);
  }

  borrarBusqueda(nombre: string): Observable<unknown> {
    return this.http.post(`${this.base}/busquedas/borrar`, { nombre });
  }

  urlArchivo(documentoId: number, descargar = false): string {
    return `${this.base}/documentos/${documentoId}/archivo${descargar ? '?descargar=true' : ''}`;
  }
}
