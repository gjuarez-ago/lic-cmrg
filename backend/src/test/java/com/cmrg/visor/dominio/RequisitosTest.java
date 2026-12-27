package com.cmrg.visor.dominio;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertNull;

import com.fasterxml.jackson.databind.ObjectMapper;
import java.nio.file.Path;
import java.util.List;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;
import org.springframework.jdbc.core.JdbcTemplate;
import org.sqlite.SQLiteDataSource;

class RequisitosTest {

    @TempDir
    Path carpeta;

    @Test
    void leeLoGuardadoYToleraQueFalte() {
        SQLiteDataSource ds = new SQLiteDataSource();
        ds.setUrl("jdbc:sqlite:" + carpeta.resolve("prueba.db"));
        JdbcTemplate jdbc = new JdbcTemplate(ds);
        ExpedienteService servicio = new ExpedienteService(jdbc, new ObjectMapper(), null, null);

        assertNull(servicio.requisitos(1), "base anterior, sin la tabla");

        jdbc.execute("CREATE TABLE requisitos (oportunidad_id INTEGER PRIMARY KEY, datos TEXT)");
        assertNull(servicio.requisitos(1), "expediente todavía sin leer");

        jdbc.update("INSERT INTO requisitos VALUES (1, ?)", "{\"hay_bases\":true,\"items\":[{\"valor\":\"30%\"}]}");
        assertEquals(true, servicio.requisitos(1).get("hay_bases"));
        assertEquals(1, ((List<?>) servicio.requisitos(1).get("items")).size());

        jdbc.update("INSERT INTO requisitos VALUES (2, 'esto no es json')");
        assertNull(servicio.requisitos(2));
    }
}
