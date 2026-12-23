package com.cmrg.visor.dominio;

public record Documento(
        long id,
        String grupo,
        String nombre,
        String rutaEnZip,
        Long padreId,
        String fechaPublicacion,
        String descripcion,
        String tipoDocumento,
        String estado,
        int version,
        String advertencias,
        String error,
        boolean disponible,
        Long bytes,
        String tipo) {}
