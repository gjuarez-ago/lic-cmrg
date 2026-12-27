package com.cmrg.visor.dominio;

import java.util.List;
import java.util.Map;

public record Detalle(
        Expediente expediente,
        List<Fecha> cronograma,
        Map<String, String> datosPortal,
        List<Map<String, Object>> gruposAnexos,
        List<Documento> documentos,
        List<Map<String, Object>> eventos,
        Map<String, Object> clasificacion,
        /** Lo que piden las bases, con cita y página (cmrg-bases requisitos). null = todavía no se han leído. */
        Map<String, Object> requisitos) {}
