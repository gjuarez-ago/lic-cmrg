package com.cmrg.visor.dominio;

import java.time.LocalDate;
import java.util.List;

/** La decisión vigente sobre un procedimiento. */
public record Seguimiento(
        EstadoDecision estado,
        String responsable,
        String motivo,
        String proximaAccion,
        LocalDate fechaSeguimiento,
        String actualizado,
        String actualizadoPor) {

    /** Tiene una fecha de seguimiento que ya llegó y sigue abierto. */
    public boolean tocaSeguimiento(LocalDate hoy) {
        return fechaSeguimiento != null && !fechaSeguimiento.isAfter(hoy) && !estado.cerrado();
    }

    public static boolean porDecidir(Seguimiento s) {
        return s == null || s.estado().porDecidir();
    }

    public static EstadoDecision estadoDe(Seguimiento s) {
        return s == null ? EstadoDecision.SIN_REVISAR : s.estado();
    }

    /** Lo que llega del visor al guardar. fechaSeguimiento en aaaa-mm-dd. */
    public record Cambio(String estado, String responsable, String motivo, String proximaAccion,
                         String fechaSeguimiento, String autor) {}

    public record Nota(long id, String texto, String autor, String creada) {}

    public record NuevaNota(String texto, String autor) {}

    public record Movimiento(String campo, String antes, String despues, String autor, String cuando) {}

    /** Todo el seguimiento de un expediente: decisión, notas y quién cambió qué. */
    public record Historial(Seguimiento decision, List<Nota> notas, List<Movimiento> movimientos) {}
}
