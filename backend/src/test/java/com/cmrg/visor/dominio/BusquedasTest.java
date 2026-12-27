package com.cmrg.visor.dominio;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

import com.fasterxml.jackson.databind.ObjectMapper;
import java.io.IOException;
import java.io.UncheckedIOException;
import java.nio.charset.StandardCharsets;
import java.util.concurrent.atomic.AtomicReference;
import org.junit.jupiter.api.Test;

class BusquedasTest {

    private final ObjectMapper json = new ObjectMapper();
    private final AtomicReference<String> pedido = new AtomicReference<>();

    private Busquedas contesta(String respuesta) {
        return new Busquedas(p -> {
            pedido.set(new String(p, StandardCharsets.UTF_8));
            return respuesta.getBytes(StandardCharsets.UTF_8);
        });
    }

    @Test
    void guardarSoloPasaLosCamposConocidosYNoDejaCambiarLaAccion() throws IOException {
        contesta("{}").guardar(json.readTree(
                "{\"nombre\":\"Señal\",\"criterios\":{\"palabras\":[\"x\"]},\"activa\":false,\"accion\":\"borrar\",\"otro\":1}"));
        assertThat(json.readTree(pedido.get())).isEqualTo(json.readTree(
                "{\"nombre\":\"Señal\",\"original\":null,\"criterios\":{\"palabras\":[\"x\"]},\"activa\":false,\"accion\":\"guardar\"}"));
    }

    @Test
    void elMotivoDelRechazoLlegaALaPersona() {
        assertThatThrownBy(() -> contesta("{\"error\":\"Estado no reconocido\"}").ver())
                .isInstanceOf(IllegalArgumentException.class).hasMessage("Estado no reconocido");
    }

    @Test
    void sinRespuestaUtilEsFalloDelPrograma() {
        assertThatThrownBy(() -> contesta("").ver()).isInstanceOf(UncheckedIOException.class);
        assertThatThrownBy(() -> new Busquedas(p -> { throw new IOException("x"); }).ver())
                .isInstanceOf(UncheckedIOException.class).hasMessageContaining("visor.conexion");
    }
}
