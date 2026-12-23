package com.cmrg.visor.dominio;

/** En qué va CMRG con un procedimiento. Lo decide una persona; el go/no-go solo sugiere. */
public enum EstadoDecision {
    SIN_REVISAR,
    EN_ANALISIS,
    PARTICIPAMOS,
    NO_PARTICIPAMOS,
    PRESENTADA,
    GANADA,
    PERDIDA;

    /** Ya no pide nada más: ni urgencias ni seguimientos. */
    public boolean cerrado() {
        return this == NO_PARTICIPAMOS || this == GANADA || this == PERDIDA;
    }

    /** Todavía no hay una decisión firme de participar o no. */
    public boolean porDecidir() {
        return this == SIN_REVISAR || this == EN_ANALISIS;
    }

    public static EstadoDecision de(String texto) {
        if (texto == null || texto.isBlank()) throw new IllegalArgumentException("Falta el estado de la decisión");
        try {
            return valueOf(texto.trim());
        } catch (IllegalArgumentException e) {
            throw new IllegalArgumentException("Estado de decisión desconocido: " + texto);
        }
    }
}
