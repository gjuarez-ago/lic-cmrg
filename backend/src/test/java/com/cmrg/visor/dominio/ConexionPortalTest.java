package com.cmrg.visor.dominio;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

import com.cmrg.visor.dominio.ConexionPortal.Estado;
import java.io.IOException;
import java.nio.file.Files;
import java.nio.file.Path;
import java.time.Clock;
import java.time.Instant;
import java.time.ZoneOffset;
import java.util.concurrent.atomic.AtomicInteger;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;
import org.springframework.jdbc.core.JdbcTemplate;
import org.sqlite.SQLiteDataSource;

class ConexionPortalTest {

    @TempDir
    Path datos;

    private final AtomicInteger lanzados = new AtomicInteger();
    private JdbcTemplate jdbc;
    private ConexionPortal c;

    @BeforeEach
    void preparar() throws IOException {
        Files.createDirectories(datos.resolve("sesiones"));
        SQLiteDataSource ds = new SQLiteDataSource();
        ds.setUrl("jdbc:sqlite:" + datos.resolve("x.db"));
        jdbc = new JdbcTemplate(ds);
        jdbc.execute("CREATE TABLE trabajo (id INTEGER, portal TEXT)");
        jdbc.execute("CREATE TABLE ejecucion (trabajo_id INTEGER, inicio TEXT, error_codigo TEXT)");
        jdbc.execute("INSERT INTO trabajo VALUES (1, 'comprasmx')");
        // 28/12 a las 20:00 de CDMX: en UTC ya es 29.
        c = new ConexionPortal(jdbc, datos, lanzados::incrementAndGet,
                Clock.fixed(Instant.parse("2026-12-29T02:00:00Z"), ZoneOffset.UTC));
    }

    private void archivo(String nombre, String texto) throws IOException {
        Files.writeString(datos.resolve("sesiones").resolve("comprasmx" + nombre), texto);
    }

    private void entro(String cuando) throws IOException {
        archivo(".json", "{\"cifrado\":\"SECRETO\"}");
        archivo(".iniciada", cuando);
    }

    private void avance(String fase, long pid) throws IOException {
        archivo(".conexion", "{\"fase\":\"%s\",\"mensaje\":\"m\",\"cuando\":\"2026-12-29T01:00:00.000+00:00\",\"pid\":%d}"
                .formatted(fase, pid));
    }

    @Test
    void sinSesionHayQueEntrar() {
        assertThat(c.ver().estado()).isEqualTo(Estado.HAY_QUE_ENTRAR);
    }

    @Test
    void entradaDeHoyEnHoraDeMexico() throws IOException {
        entro("2026-12-28T15:00:00.000+00:00");
        assertThat(c.ver().estado()).isEqualTo(Estado.CONECTADO);
        entro("2026-12-28T03:00:00.000+00:00"); // 27/12 21:00 en CDMX
        assertThat(c.ver().estado()).isEqualTo(Estado.POR_COMPROBAR);
    }

    @Test
    void caducadaDespuesDeEntrar() throws IOException {
        entro("2026-12-28T15:00:00.000+00:00");
        jdbc.execute("INSERT INTO ejecucion VALUES (1, '2026-12-28T14:00:00.000+00:00', 'SESION')");
        assertThat(c.ver().estado()).isEqualTo(Estado.CONECTADO);
        jdbc.execute("INSERT INTO ejecucion VALUES (1, '2026-12-28T16:00:00.000+00:00', 'SESION')");
        assertThat(c.ver().estado()).isEqualTo(Estado.HAY_QUE_ENTRAR);
    }

    @Test
    void nuncaEntregaLaSesion() throws IOException {
        entro("2026-12-28T15:00:00.000+00:00");
        assertThat(c.ver().toString()).doesNotContain("SECRETO").doesNotContain("cifrado");
    }

    @Test
    void dobleClicAbreUnaSolaVentana() {
        assertThat(c.conectar().fase()).isEqualTo("ABRIENDO");
        assertThatThrownBy(c::conectar).isInstanceOf(IllegalStateException.class);
        assertThat(lanzados).hasValue(1);
    }

    @Test
    void ventanaAbiertaBloqueaYUnaCortadaNo() throws IOException {
        avance("ENTRANDO", ProcessHandle.current().pid());
        assertThat(c.ver().enProceso()).isTrue();
        assertThatThrownBy(c::conectar).isInstanceOf(IllegalStateException.class);

        avance("ENTRANDO", 999_999_999L);
        assertThat(c.ver().enProceso()).isFalse();
        assertThat(c.ver().fase()).isEqualTo("ERROR");
        c.conectar();
        assertThat(lanzados).hasValue(1);
    }
}
