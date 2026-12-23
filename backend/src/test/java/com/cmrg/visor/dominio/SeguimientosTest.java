package com.cmrg.visor.dominio;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

import java.nio.file.Path;
import java.time.LocalDate;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;

class SeguimientosTest {

    @TempDir
    Path carpeta;

    private Seguimientos s;

    @BeforeEach
    void preparar() {
        s = new Seguimientos(carpeta.resolve("sub/decisiones.db"));
    }

    private static Seguimiento.Cambio cambio(String estado, String responsable, String motivo, String fecha) {
        return new Seguimiento.Cambio(estado, responsable, motivo, null, fecha, "Ana");
    }

    @Test
    void guardaYDejaHistorialDeCadaCampo() {
        s.guardar("cfe", "X-1", cambio("EN_ANALISIS", "Luis", null, "2027-01-05"));
        s.guardar("cfe", "X-1", cambio("PARTICIPAMOS", "Luis", null, "2027-01-05"));

        Seguimiento.Historial h = s.historial("cfe", "X-1");
        assertThat(h.decision().estado()).isEqualTo(EstadoDecision.PARTICIPAMOS);
        assertThat(h.decision().actualizadoPor()).isEqualTo("Ana");
        // Primer guardado: estado, responsable y fecha. Segundo: solo el estado.
        assertThat(h.movimientos()).extracting(Seguimiento.Movimiento::campo)
                .containsExactly("estado", "fechaSeguimiento", "responsable", "estado");
        assertThat(h.movimientos().get(0).antes()).isEqualTo("EN_ANALISIS");
        assertThat(h.movimientos().get(0).despues()).isEqualTo("PARTICIPAMOS");
    }

    @Test
    void sinCambiosNoEscribeHistorial() {
        s.guardar("cfe", "X-1", cambio("EN_ANALISIS", "Luis", null, null));
        s.guardar("cfe", "X-1", cambio("EN_ANALISIS", " Luis ", "", null));
        assertThat(s.historial("cfe", "X-1").movimientos()).hasSize(2);
    }

    @Test
    void noParticiparPideMotivo() {
        assertThatThrownBy(() -> s.guardar("cfe", "X-1", cambio("NO_PARTICIPAMOS", null, "  ", null)))
                .isInstanceOf(IllegalArgumentException.class).hasMessageContaining("motivo");
        assertThat(s.de("cfe", "X-1")).isEmpty();
    }

    @Test
    void validaNombreEstadoYFecha() {
        assertThatThrownBy(() -> s.guardar("cfe", "X-1",
                new Seguimiento.Cambio("EN_ANALISIS", null, null, null, null, " ")))
                .hasMessageContaining("nombre");
        assertThatThrownBy(() -> s.guardar("cfe", "X-1", cambio("QUIZAS", null, null, null)))
                .hasMessageContaining("desconocido");
        assertThatThrownBy(() -> s.guardar("cfe", "X-1", cambio("EN_ANALISIS", null, null, "05/01/2027")))
                .hasMessageContaining("fecha");
    }

    @Test
    void notasSeListanDeLaMasNueva() {
        s.anotar("comprasmx", "LA-1", new Seguimiento.NuevaNota("Pedir visita de obra", "Ana"));
        s.anotar("comprasmx", "LA-1", new Seguimiento.NuevaNota("Visita confirmada", "Luis"));
        assertThat(s.historial("comprasmx", "LA-1").notas()).extracting(Seguimiento.Nota::texto)
                .containsExactly("Visita confirmada", "Pedir visita de obra");
        assertThat(s.historial("cfe", "LA-1").notas()).isEmpty();
    }

    @Test
    void seguimientoTocaSoloSiSigueAbierto() {
        LocalDate hoy = LocalDate.of(2027, 1, 5);
        Seguimiento abierto = new Seguimiento(EstadoDecision.PARTICIPAMOS, null, null, null, hoy, null, null);
        Seguimiento cerrado = new Seguimiento(EstadoDecision.PERDIDA, null, null, null, hoy, null, null);
        Seguimiento futuro = new Seguimiento(EstadoDecision.EN_ANALISIS, null, null, null, hoy.plusDays(1), null, null);
        assertThat(abierto.tocaSeguimiento(hoy)).isTrue();
        assertThat(cerrado.tocaSeguimiento(hoy)).isFalse();
        assertThat(futuro.tocaSeguimiento(hoy)).isFalse();
    }
}
