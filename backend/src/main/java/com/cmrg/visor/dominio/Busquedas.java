package com.cmrg.visor.dominio;

import com.cmrg.visor.config.VisorProperties;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.node.ObjectNode;
import java.io.IOException;
import java.io.OutputStream;
import java.io.UncheckedIOException;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.ExecutionException;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.TimeoutException;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.stereotype.Component;

/**
 * Búsquedas guardadas. Las reglas viven en un solo lugar, cmrg-bases (interes.py), que también las usa en la
 * pasada diaria y desde Claude: aquí solo se le pregunta, con JSON por su entrada y salida.
 */
@Component
public class Busquedas {

    private static final int ESPERA_S = 60;

    /** Entrega el pedido al programa y devuelve lo que contesta; aparte para poder probar. */
    public interface Programa {
        byte[] preguntar(byte[] pedido) throws IOException;
    }

    private final Programa programa;
    private final ObjectMapper json = new ObjectMapper();

    @Autowired
    public Busquedas(VisorProperties props) {
        this(pedido -> ejecutar(props.conexion(), pedido));
    }

    Busquedas(Programa programa) {
        this.programa = programa;
    }

    public JsonNode ver() {
        return pedir("ver", json.createObjectNode());
    }

    public JsonNode probar(JsonNode criterios) {
        ObjectNode p = json.createObjectNode();
        p.set("criterios", criterios);
        return pedir("probar", p);
    }

    public JsonNode guardar(JsonNode busqueda) {
        ObjectNode p = json.createObjectNode();
        for (String campo : new String[] {"nombre", "original", "criterios", "activa"}) {
            p.set(campo, busqueda.get(campo));
        }
        return pedir("guardar", p);
    }

    public JsonNode borrar(String nombre) {
        return pedir("borrar", json.createObjectNode().put("nombre", nombre));
    }

    private synchronized JsonNode pedir(String accion, ObjectNode pedido) {
        try {
            JsonNode r = json.readTree(programa.preguntar(json.writeValueAsBytes(pedido.put("accion", accion))));
            if (r == null || !r.isObject()) {
                throw new IOException("respuesta vacía");
            }
            if (r.hasNonNull("error")) {
                throw new IllegalArgumentException(r.get("error").asText());
            }
            return r;
        } catch (IOException e) {
            throw new UncheckedIOException("No pude consultar las búsquedas. Revisa visor.conexion en application.yml.", e);
        }
    }

    private static byte[] ejecutar(VisorProperties.Conexion c, byte[] pedido) throws IOException {
        if (c == null || c.python() == null || c.proyecto() == null) {
            throw new IOException("Falta visor.conexion en application.yml");
        }
        // Argumentos fijos: lo que llega por la API viaja como datos, nunca en el comando.
        Process p = new ProcessBuilder(c.python().toString(), "-m", "cmrg_bases.cli", "busquedas-json")
                .directory(c.proyecto().toFile())
                .redirectError(ProcessBuilder.Redirect.DISCARD)
                .start();
        try {
            CompletableFuture<byte[]> salida = CompletableFuture.supplyAsync(() -> {
                try {
                    return p.getInputStream().readAllBytes();
                } catch (IOException e) {
                    throw new UncheckedIOException(e);
                }
            });
            try (OutputStream entrada = p.getOutputStream()) {
                entrada.write(pedido);
            }
            byte[] r = salida.get(ESPERA_S, TimeUnit.SECONDS);
            if (!p.waitFor(5, TimeUnit.SECONDS) || p.exitValue() != 0) {
                throw new IOException("cmrg-bases terminó con error");
            }
            return r;
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
            throw new IOException("Se interrumpió la consulta", e);
        } catch (ExecutionException | TimeoutException e) {
            throw new IOException("cmrg-bases no contestó", e);
        } finally {
            p.descendants().forEach(ProcessHandle::destroyForcibly); // el Python del venv lanza otro
            p.destroyForcibly();
        }
    }
}
