package com.cmrg.visor.dominio;

import static org.assertj.core.api.Assertions.assertThat;

import java.time.LocalDateTime;
import java.util.Map;
import org.junit.jupiter.api.Test;

class FechasTest {

    @Test
    void formatosDeLosPortales() {
        assertThat(Fechas.leer("23/12/2026 10:00")).isEqualTo(LocalDateTime.of(2026, 12, 23, 10, 0));
        assertThat(Fechas.leer("07/01/2027 10:00 hrs")).isEqualTo(LocalDateTime.of(2027, 1, 7, 10, 0));
        assertThat(Fechas.leer("15/12/2026")).isEqualTo(LocalDateTime.of(2026, 12, 15, 0, 0));
        assertThat(Fechas.leer("sin fecha")).isNull();
        assertThat(Fechas.leer("31/02/2026")).isNull();
    }

    @Test
    void etiquetasSinAcentos() {
        Map<String, Object> busq = Map.of("Fecha de presentación y apertura de proposiciones", "28/12/2026 11:00",
                "Carácter", "NACIONAL");
        assertThat(ExpedienteService.etiqueta(busq, "presentacion y apertura")).isEqualTo("28/12/2026 11:00");
        assertThat(ExpedienteService.etiqueta(busq, "caracter")).isEqualTo("NACIONAL");
    }
}
