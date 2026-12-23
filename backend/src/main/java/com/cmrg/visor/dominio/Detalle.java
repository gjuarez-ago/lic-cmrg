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
        Map<String, Object> clasificacion) {}
