const ESPECIALES: Record<string, string> = {
  comprasmx: 'Compras MX',
  cfe: 'CFE',
  CONVIENE: 'Conviene',
  REVISAR: 'Revisar',
  NO_CONVIENE: 'No conviene',
  REVISAR_COBERTURA: 'Cobertura por confirmar',
  FUERA_DE_COBERTURA: 'Fuera de cobertura',
  SIN_ESPECIALIDAD: 'Sin especialidad',
  OBRA_CIVIL: 'Obra civil',
  ELECTRICO: 'Eléctrico',
  SIN_DESCARGAR: 'Sin descargar',
  SIN_DATO: 'Sin dato',
  EXPEDIENTE_ZIP: 'ZIP del expediente',
  ANEXO_TECNICO: 'Anexo técnico',
  COL: 'Colima',
  JAL: 'Jalisco',
  YUC: 'Yucatán',
  CAM: 'Campeche',
};

/** Texto para mostrar a partir de una clave interna (MANTENIMIENTO -> Mantenimiento). */
export function etiqueta(clave: string | null | undefined): string {
  if (!clave) return '—';
  if (ESPECIALES[clave]) return ESPECIALES[clave];
  const t = clave.replace(/_/g, ' ').toLowerCase();
  return t.charAt(0).toUpperCase() + t.slice(1);
}

export function tamano(bytes: number | null | undefined): string {
  if (bytes == null) return '';
  if (bytes < 1024) return `${bytes} B`;
  const u = ['KB', 'MB', 'GB'];
  let v = bytes / 1024;
  let i = 0;
  while (v >= 1024 && i < u.length - 1) { v /= 1024; i++; }
  return `${v.toLocaleString('es-MX', { maximumFractionDigits: v < 10 ? 1 : 0 })} ${u[i]}`;
}

export function plazo(dias: number | null, vencido: boolean): string {
  if (dias == null) return 'Sin fecha';
  if (vencido) return 'Ya pasó';
  if (dias === 0) return 'Hoy';
  if (dias === 1) return 'Mañana';
  return `En ${dias} días`;
}
