package com.cmrg.visor.config;

import java.nio.file.Path;
import java.util.List;
import org.springframework.boot.context.properties.ConfigurationProperties;

@ConfigurationProperties("visor")
/** decisiones: base propia del visor (decisiones, notas, historial); la de cmrg-bases solo se lee. */
public record VisorProperties(Path baseDatos, Path blobs, String frontend, Reglas reglas, Path decisiones,
                              Conexion conexion) {

    /** Programa que abre la ventana para entrar a Compras MX (cmrg-bases). */
    public record Conexion(Path python, Path proyecto) {
    }

    public record Reglas(
            List<String> unidadesActivas,
            List<String> especialidadesAceptadas,
            List<String> especialidadesRechazadas,
            int diasMinimos,
            List<String> estatusDescartados) {
        public Reglas {
            unidadesActivas = unidadesActivas == null ? List.of() : List.copyOf(unidadesActivas);
            especialidadesAceptadas = especialidadesAceptadas == null ? List.of() : List.copyOf(especialidadesAceptadas);
            especialidadesRechazadas = especialidadesRechazadas == null ? List.of() : List.copyOf(especialidadesRechazadas);
            estatusDescartados = estatusDescartados == null ? List.of() : List.copyOf(estatusDescartados);
        }
    }
}
