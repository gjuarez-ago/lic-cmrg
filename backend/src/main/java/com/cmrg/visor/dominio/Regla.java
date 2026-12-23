package com.cmrg.visor.dominio;

/** resultado: PASA, REVISAR, FALLA o INFO (informativa: no cambia el dictamen). */
public record Regla(String nombre, String resultado, String motivo) {}
