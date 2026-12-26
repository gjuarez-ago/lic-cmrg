package com.cmrg.visor.dominio;

import com.cmrg.visor.config.VisorProperties;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import java.io.IOException;
import java.io.UncheckedIOException;
import java.nio.file.Files;
import java.nio.file.Path;
import java.time.Clock;
import java.time.Duration;
import java.time.Instant;
import java.time.OffsetDateTime;
import java.time.ZoneId;
import java.time.format.DateTimeParseException;
import java.util.List;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Component;

/**
 * Estado de la cuenta de Compras MX y arranque de la ventana para entrar. La contraseña se escribe en la
 * ventana oficial del portal: nunca pasa por el visor. El contenido de la sesión tampoco se lee ni se entrega.
 */
@Component
public class ConexionPortal {

    private static final String PORTAL = "comprasmx";
    private static final ZoneId CDMX = ZoneId.of("America/Mexico_City");
    private static final Duration AVISO_VIGENTE = Duration.ofHours(1);
    private static final Duration PASADA_MAX = Duration.ofHours(4);

    public enum Estado { CONECTADO, POR_COMPROBAR, HAY_QUE_ENTRAR }

    public record Conexion(Estado estado, String motivo, String ultimaEntrada, boolean enProceso, String fase,
                           String mensaje, boolean pasadaEnMarcha, String ultimaPasada, String resumen) {
    }

    /** Abre el programa que muestra la ventana; aparte para poder probar sin abrir nada. */
    public interface Lanzador {
        void lanzar() throws IOException;
    }

    private final JdbcTemplate jdbc;
    private final Path datos;
    private final Lanzador lanzador;
    private final Clock reloj;
    private final ObjectMapper json = new ObjectMapper();
    private Instant lanzado = Instant.EPOCH;

    @Autowired
    public ConexionPortal(JdbcTemplate jdbc, VisorProperties props) {
        this(jdbc, props.baseDatos().toAbsolutePath().getParent(), () -> abrir(props.conexion()), Clock.systemUTC());
    }

    ConexionPortal(JdbcTemplate jdbc, Path datos, Lanzador lanzador, Clock reloj) {
        this.jdbc = jdbc;
        this.datos = datos;
        this.lanzador = lanzador;
        this.reloj = reloj;
    }

    private static void abrir(VisorProperties.Conexion c) throws IOException {
        if (c == null || c.python() == null || c.proyecto() == null) {
            throw new IOException("Falta visor.conexion en application.yml");
        }
        // Argumentos fijos: nada de lo que llega por la API entra en el comando.
        new ProcessBuilder(c.python().toString(), "-m", "cmrg_bases.cli", "iniciar-sesion",
                "--portal", PORTAL, "--continuar")
                .directory(c.proyecto().toFile())
                .redirectOutput(ProcessBuilder.Redirect.DISCARD)
                .redirectError(ProcessBuilder.Redirect.DISCARD)
                .start();
    }

    public Conexion ver() {
        String entrada = leer(sesion(".iniciada"));
        JsonNode avance = avance();
        boolean enProceso = enProceso(avance);
        String fase = avance == null ? null : avance.path("fase").asText(null);
        String mensaje = avance == null ? null : avance.path("mensaje").asText(null);
        if (enProceso && !vivo(avance)) { // recién lanzado: el avance que hay es del intento anterior
            fase = "ABRIENDO";
            mensaje = "Abriendo la ventana de Compras MX…";
        } else if (!enProceso && ("ENTRANDO".equals(fase) || "ESPERANDO_PASADA".equals(fase))) {
            fase = "ERROR";
            mensaje = "El último intento se cortó. Vuelve a pulsar Conectar.";
        }
        if (!enProceso && avance != null
                && Duration.between(momento(avance), reloj.instant()).compareTo(AVISO_VIGENTE) > 0) {
            fase = null; // un aviso de ayer solo confunde
            mensaje = null;
        }
        Path resumen = datos.resolve("autopiloto_ultimo.txt");
        String motivo = motivoParaEntrar(entrada);
        Estado estado = motivo != null ? Estado.HAY_QUE_ENTRAR
                : esDeHoy(entrada) ? Estado.CONECTADO : Estado.POR_COMPROBAR;
        if (estado == Estado.POR_COMPROBAR) {
            motivo = "Entraste otro día. La sesión suele durar menos de un día: lo más seguro es volver a entrar.";
        }
        return new Conexion(estado, motivo, entrada, enProceso, fase, mensaje, pasadaEnMarcha(), modificado(resumen),
                leer(resumen));
    }

    /** Un doble clic o dos pestañas no abren dos ventanas; el programa además tiene su propio candado. */
    public synchronized Conexion conectar() {
        if (enProceso(avance())) {
            throw new IllegalStateException("Ya hay una conexión en proceso. Busca la ventana de Compras MX.");
        }
        try {
            lanzador.lanzar();
        } catch (IOException e) {
            throw new UncheckedIOException("No pude abrir la ventana de Compras MX. Revisa visor.conexion en application.yml.", e);
        }
        lanzado = reloj.instant();
        return ver();
    }

    /** Mismo criterio que problema_sesion() de cmrg-bases (autopiloto.py). */
    private String motivoParaEntrar(String entrada) {
        if (entrada == null || !Files.isRegularFile(sesion(".json"))) {
            return "No hay una sesión guardada en esta PC.";
        }
        String caduco = jdbc.queryForObject("""
                SELECT MAX(e.inicio) FROM ejecucion e JOIN trabajo t ON t.id = e.trabajo_id
                WHERE t.portal = ? AND e.error_codigo = 'SESION'""", String.class, PORTAL);
        return caduco != null && caduco.compareTo(entrada) > 0 ? "La sesión caducó." : null;
    }

    private boolean esDeHoy(String entrada) {
        try {
            return OffsetDateTime.parse(entrada).atZoneSameInstant(CDMX).toLocalDate()
                    .equals(reloj.instant().atZone(CDMX).toLocalDate());
        } catch (DateTimeParseException e) {
            return false;
        }
    }

    private boolean enProceso(JsonNode avance) {
        if (vivo(avance)) {
            return true;
        }
        // Python tarda unos segundos en anotar su avance.
        boolean yaAnoto = avance != null && !momento(avance).isBefore(lanzado);
        return !yaAnoto && Duration.between(lanzado, reloj.instant()).compareTo(Duration.ofSeconds(20)) < 0;
    }

    private static boolean vivo(JsonNode avance) {
        if (avance == null) {
            return false;
        }
        String fase = avance.path("fase").asText();
        return ("ENTRANDO".equals(fase) || "ESPERANDO_PASADA".equals(fase))
                && ProcessHandle.of(avance.path("pid").asLong(-1)).map(ProcessHandle::isAlive).orElse(false);
    }

    private static Instant momento(JsonNode avance) {
        try {
            return OffsetDateTime.parse(avance.path("cuando").asText()).toInstant();
        } catch (DateTimeParseException e) {
            return Instant.EPOCH;
        }
    }

    private boolean pasadaEnMarcha() {
        try {
            Instant inicio = Files.getLastModifiedTime(datos.resolve("autopiloto_en_curso.txt")).toInstant();
            return Duration.between(inicio, reloj.instant()).compareTo(PASADA_MAX) < 0;
        } catch (IOException e) {
            return false;
        }
    }

    private JsonNode avance() {
        String texto = leer(sesion(".conexion"));
        try {
            return texto == null ? null : json.readTree(texto);
        } catch (IOException e) {
            return null;
        }
    }

    private Path sesion(String extension) {
        return datos.resolve("sesiones").resolve(PORTAL + extension);
    }

    private static String leer(Path p) {
        try {
            String t = Files.readString(p).strip();
            return t.isEmpty() ? null : t;
        } catch (IOException e) {
            return null;
        }
    }

    private static String modificado(Path p) {
        try {
            return Files.getLastModifiedTime(p).toInstant().toString();
        } catch (IOException e) {
            return null;
        }
    }
}
