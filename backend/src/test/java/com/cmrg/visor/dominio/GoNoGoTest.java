package com.cmrg.visor.dominio;

import static org.assertj.core.api.Assertions.assertThat;

import com.cmrg.visor.config.VisorProperties;
import java.time.LocalDateTime;
import java.util.List;
import org.junit.jupiter.api.Test;

class GoNoGoTest {

    private final GoNoGo goNoGo = new GoNoGo(new VisorProperties(null, null, null, new VisorProperties.Reglas(
            List.of("MANZANILLO", "SURESTE"), List.of("MANTENIMIENTO", "OBRA_CIVIL"), List.of("SUMINISTROS"), 5,
            List.of("CANCELAD", "DESIERT")), null, null));

    private static Expediente exp(String unidad, String especialidad, Long dias, boolean vencido,
                                  String estatus, String expediente) {
        LocalDateTime limite = dias == null ? null : LocalDateTime.now().plusDays(dias);
        return new Expediente(1, "cfe", "X-1", "t", "d", "COL", "COLIMA", null, unidad, especialidad, null, null,
                estatus, null, limite, "01/01/2027 10:00", null, dias, vencido, expediente, 3, 3, null, null, null, null);
    }

    @Test
    void todoEnOrdenConviene() {
        Dictamen d = goNoGo.evaluar(exp("MANZANILLO", "MANTENIMIENTO", 10L, false, "VIGENTE", "COMPLETO"));
        assertThat(d.resultado()).isEqualTo("CONVIENE");
        assertThat(d.reglas()).extracting(Regla::resultado).containsOnly("PASA");
    }

    @Test
    void especialidadRechazadaNoConviene() {
        Dictamen d = goNoGo.evaluar(exp("SURESTE", "SUMINISTROS", 10L, false, null, "COMPLETO"));
        assertThat(d.resultado()).isEqualTo("NO_CONVIENE");
        assertThat(d.motivo()).contains("Suministros");
    }

    @Test
    void vencidoNoConviene() {
        assertThat(goNoGo.evaluar(exp("SURESTE", "MANTENIMIENTO", -2L, true, null, "COMPLETO")).resultado())
                .isEqualTo("NO_CONVIENE");
    }

    @Test
    void estatusCanceladoNoConviene() {
        assertThat(goNoGo.evaluar(exp("SURESTE", "MANTENIMIENTO", 9L, false, "Cancelado", "COMPLETO")).resultado())
                .isEqualTo("NO_CONVIENE");
    }

    @Test
    void loDesconocidoVaARevision() {
        assertThat(goNoGo.evaluar(exp("REVISAR_COBERTURA", "MANTENIMIENTO", 9L, false, null, "COMPLETO")).resultado())
                .isEqualTo("REVISAR");
        assertThat(goNoGo.evaluar(exp("SURESTE", "SIN_ESPECIALIDAD", 9L, false, null, "COMPLETO")).resultado())
                .isEqualTo("REVISAR");
        assertThat(goNoGo.evaluar(exp("SURESTE", "MANTENIMIENTO", null, false, null, "COMPLETO")).resultado())
                .isEqualTo("REVISAR");
        assertThat(goNoGo.evaluar(exp("SURESTE", "MANTENIMIENTO", 9L, false, null, "SIN_DESCARGAR")).resultado())
                .isEqualTo("REVISAR");
    }

    @Test
    void plazoCortoVaARevision() {
        Dictamen d = goNoGo.evaluar(exp("SURESTE", "MANTENIMIENTO", 2L, false, null, "COMPLETO"));
        assertThat(d.resultado()).isEqualTo("REVISAR");
        assertThat(d.motivo()).contains("Quedan 2 días");
    }

    @Test
    void sinEstatusEsInformativo() {
        Dictamen d = goNoGo.evaluar(exp("SURESTE", "OBRA_CIVIL", 9L, false, null, "COMPLETO"));
        assertThat(d.resultado()).isEqualTo("CONVIENE");
    }
}
