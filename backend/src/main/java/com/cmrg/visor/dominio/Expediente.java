package com.cmrg.visor.dominio;

import java.time.LocalDateTime;

public record Expediente(
        long id,
        String portal,
        String numero,
        String titulo,
        String dependencia,
        String estado,
        String estadoNombre,
        String municipio,
        String unidad,
        String especialidad,
        String tipoProcedimiento,
        String caracter,
        String estatusPortal,
        String fechaPublicacion,
        LocalDateTime fechaLimite,
        String fechaLimiteTexto,
        String avisoHora,
        Long diasRestantes,
        boolean vencido,
        String estadoExpediente,
        Integer docsEsperados,
        Integer docsObtenidos,
        String url,
        String actualizado,
        Dictamen dictamen,
        Seguimiento seguimiento) {

    public Expediente conDictamen(Dictamen d) {
        return new Expediente(id, portal, numero, titulo, dependencia, estado, estadoNombre, municipio, unidad,
                especialidad, tipoProcedimiento, caracter, estatusPortal, fechaPublicacion, fechaLimite,
                fechaLimiteTexto, avisoHora, diasRestantes, vencido, estadoExpediente, docsEsperados, docsObtenidos, url,
                actualizado, d, seguimiento);
    }

    public Expediente conSeguimiento(Seguimiento s) {
        return new Expediente(id, portal, numero, titulo, dependencia, estado, estadoNombre, municipio, unidad,
                especialidad, tipoProcedimiento, caracter, estatusPortal, fechaPublicacion, fechaLimite,
                fechaLimiteTexto, avisoHora, diasRestantes, vencido, estadoExpediente, docsEsperados, docsObtenidos, url,
                actualizado, dictamen, s);
    }
}
