package com.cmrg.visor.dominio;

import java.time.LocalDateTime;

/** Un evento del cronograma tal como lo publica el portal. */
public record Fecha(String evento, LocalDateTime fecha, String texto, boolean pasada) {}
