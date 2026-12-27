package com.cmrg.visor.dominio;

import static org.assertj.core.api.Assertions.assertThat;

import com.cmrg.visor.config.VisorProperties;
import com.fasterxml.jackson.databind.ObjectMapper;
import java.nio.file.Path;
import java.time.LocalDateTime;
import java.util.List;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;
import org.springframework.jdbc.core.JdbcTemplate;
import org.sqlite.SQLiteDataSource;

/** CFE publica la hora de apertura, no la hora en que deja de recibir ofertas. */
class LimiteTest {

    private static final LocalDateTime APERTURA = LocalDateTime.of(2090, 1, 7, 10, 0);

    @TempDir
    Path carpeta;

    @Test
    void mandaLaHoraDeLasBasesSiEsDelMismoDia() {
        assertThat(ExpedienteService.limite("cfe", APERTURA, APERTURA.minusMinutes(30)))
                .isEqualTo(new ExpedienteService.Limite(APERTURA.minusMinutes(30), null));
        assertThat(ExpedienteService.limite("comprasmx", APERTURA, null).aviso()).isNull();
        assertThat(ExpedienteService.limite("cfe", null, APERTURA).fecha()).isNull();
    }

    @Test
    void siNoCoincidenMandaElPortalYAvisa() {
        for (LocalDateTime bases : new LocalDateTime[] {APERTURA.minusDays(3), APERTURA.plusHours(1), null}) {
            ExpedienteService.Limite l = ExpedienteService.limite("cfe", APERTURA, bases);
            assertThat(l.fecha()).isEqualTo(APERTURA);
            assertThat(l.aviso()).isNotBlank();
        }
    }

    @Test
    void seLeeDeLaBaseYToleraQueFalteLaTabla() {
        SQLiteDataSource ds = new SQLiteDataSource();
        ds.setUrl("jdbc:sqlite:" + carpeta.resolve("prueba.db"));
        JdbcTemplate jdbc = new JdbcTemplate(ds);
        jdbc.execute("CREATE TABLE oportunidad (id INTEGER PRIMARY KEY, portal, numero, url, titulo, dependencia, estado, "
                + "municipio, unidad, especialidad, tipo_procedimiento, fecha_publicacion, fecha_limite, metadatos, manual, "
                + "estado_expediente, docs_esperados, docs_obtenidos, actualizado)");
        for (int id = 1; id <= 3; id++)
            jdbc.update("INSERT INTO oportunidad(id, portal, numero, fecha_limite, manual, estado_expediente) "
                    + "VALUES (?, 'cfe', ?, '07/01/2090 10:00 hrs', ?, 'COMPLETO')", id, "N-" + id,
                    id == 3 ? "{\"fecha_limite\":\"07/01/2090 08:00\"}" : null);
        Seguimientos sin = org.mockito.Mockito.mock(Seguimientos.class);
        GoNoGo reglas = new GoNoGo(new VisorProperties(null, null, null, new VisorProperties.Reglas(
                List.of(), List.of(), List.of(), 5, List.of()), null, null));
        ExpedienteService servicio = new ExpedienteService(jdbc, new ObjectMapper(), reglas, sin);

        assertThat(servicio.uno(1).orElseThrow().fechaLimiteTexto()).isEqualTo("07/01/2090 10:00");
        assertThat(servicio.uno(3).orElseThrow().avisoHora()).isNull();

        jdbc.execute("CREATE TABLE requisitos (oportunidad_id INTEGER PRIMARY KEY, datos TEXT)");
        jdbc.update("INSERT INTO requisitos VALUES (1, '{\"limite\":\"07/01/2090 09:30\"}'), (2, 'esto no es json')");
        assertThat(servicio.todos()).extracting(Expediente::fechaLimiteTexto)
                .containsExactly("07/01/2090 09:30", "07/01/2090 10:00", "07/01/2090 08:00");
        assertThat(servicio.uno(1).orElseThrow().avisoHora()).isNull();
        assertThat(servicio.uno(2).orElseThrow().avisoHora()).contains("hora de apertura");
    }
}
