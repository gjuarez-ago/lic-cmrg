package com.cmrg.visor.dominio;

import com.cmrg.visor.config.VisorProperties;
import java.io.IOException;
import java.io.UncheckedIOException;
import java.nio.file.Files;
import java.nio.file.Path;
import java.sql.ResultSet;
import java.sql.SQLException;
import java.time.LocalDate;
import java.time.format.DateTimeFormatter;
import java.time.format.DateTimeParseException;
import java.time.temporal.ChronoUnit;
import java.util.HashMap;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Objects;
import java.util.Optional;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.jdbc.datasource.DataSourceTransactionManager;
import org.springframework.stereotype.Component;
import org.springframework.transaction.support.TransactionTemplate;
import org.sqlite.SQLiteConfig;
import org.sqlite.SQLiteDataSource;

/**
 * Decisiones, notas e historial del visor. Van en su propia base (no en la de cmrg-bases, que es de
 * solo lectura) y se ligan al procedimiento por portal + número, que no cambian aunque cmrg-bases
 * vuelva a crear su base.
 */
@Component
public class Seguimientos {

    private static final DateTimeFormatter MOMENTO = DateTimeFormatter.ofPattern("yyyy-MM-dd'T'HH:mm:ss");

    private final JdbcTemplate jdbc;
    private final TransactionTemplate tx;

    @Autowired
    public Seguimientos(VisorProperties props) {
        this(props.decisiones());
    }

    public Seguimientos(Path archivo) {
        if (archivo == null) {
            throw new IllegalStateException("Falta visor.decisiones en application.yml (base de decisiones del visor).");
        }
        Path absoluto = archivo.toAbsolutePath();
        try {
            Files.createDirectories(absoluto.getParent());
        } catch (IOException e) {
            throw new UncheckedIOException("No puedo crear la carpeta de " + absoluto, e);
        }
        SQLiteConfig cfg = new SQLiteConfig();
        cfg.setBusyTimeout(5000);
        cfg.setJournalMode(SQLiteConfig.JournalMode.WAL);
        SQLiteDataSource ds = new SQLiteDataSource(cfg);
        ds.setUrl("jdbc:sqlite:" + absoluto);
        this.jdbc = new JdbcTemplate(ds);
        this.tx = new TransactionTemplate(new DataSourceTransactionManager(ds));
        crearTablas();
    }

    private void crearTablas() {
        jdbc.execute("""
                CREATE TABLE IF NOT EXISTS decision (
                  portal TEXT NOT NULL,
                  numero TEXT NOT NULL,
                  estado TEXT NOT NULL,
                  responsable TEXT,
                  motivo TEXT,
                  proxima_accion TEXT,
                  fecha_seguimiento TEXT,
                  actualizado TEXT NOT NULL,
                  actualizado_por TEXT NOT NULL,
                  PRIMARY KEY (portal, numero))""");
        jdbc.execute("""
                CREATE TABLE IF NOT EXISTS nota (
                  id INTEGER PRIMARY KEY AUTOINCREMENT,
                  portal TEXT NOT NULL,
                  numero TEXT NOT NULL,
                  texto TEXT NOT NULL,
                  autor TEXT NOT NULL,
                  creada TEXT NOT NULL)""");
        jdbc.execute("CREATE INDEX IF NOT EXISTS nota_expediente ON nota (portal, numero)");
        jdbc.execute("""
                CREATE TABLE IF NOT EXISTS movimiento (
                  id INTEGER PRIMARY KEY AUTOINCREMENT,
                  portal TEXT NOT NULL,
                  numero TEXT NOT NULL,
                  campo TEXT NOT NULL,
                  antes TEXT,
                  despues TEXT,
                  autor TEXT NOT NULL,
                  cuando TEXT NOT NULL)""");
        jdbc.execute("CREATE INDEX IF NOT EXISTS movimiento_expediente ON movimiento (portal, numero)");
    }

    public static String clave(String portal, String numero) {
        return portal + "\u0000" + numero;
    }

    // ---------------------------------------------------------------- lectura

    public Map<String, Seguimiento> todas() {
        Map<String, Seguimiento> mapa = new HashMap<>();
        jdbc.query("SELECT * FROM decision", rs -> {
            mapa.put(clave(rs.getString("portal"), rs.getString("numero")), leer(rs));
        });
        return mapa;
    }

    public Optional<Seguimiento> de(String portal, String numero) {
        return jdbc.query("SELECT * FROM decision WHERE portal = ? AND numero = ?", (rs, i) -> leer(rs),
                portal, numero).stream().findFirst();
    }

    public Seguimiento.Historial historial(String portal, String numero) {
        List<Seguimiento.Nota> notas = jdbc.query(
                "SELECT id, texto, autor, creada FROM nota WHERE portal = ? AND numero = ? ORDER BY id DESC",
                (rs, i) -> new Seguimiento.Nota(rs.getLong(1), rs.getString(2), rs.getString(3), rs.getString(4)),
                portal, numero);
        List<Seguimiento.Movimiento> movimientos = jdbc.query(
                "SELECT campo, antes, despues, autor, cuando FROM movimiento WHERE portal = ? AND numero = ? "
                        + "ORDER BY id DESC LIMIT 200",
                (rs, i) -> new Seguimiento.Movimiento(rs.getString(1), rs.getString(2), rs.getString(3),
                        rs.getString(4), rs.getString(5)),
                portal, numero);
        return new Seguimiento.Historial(de(portal, numero).orElse(null), notas, movimientos);
    }

    private static Seguimiento leer(ResultSet rs) throws SQLException {
        String fecha = rs.getString("fecha_seguimiento");
        return new Seguimiento(EstadoDecision.valueOf(rs.getString("estado")), rs.getString("responsable"),
                rs.getString("motivo"), rs.getString("proxima_accion"),
                fecha == null ? null : LocalDate.parse(fecha), rs.getString("actualizado"),
                rs.getString("actualizado_por"));
    }

    // ---------------------------------------------------------------- escritura

    /** Guarda la decisión y deja en el historial cada campo que cambió. Sin cambios, no escribe nada. */
    public Seguimiento guardar(String portal, String numero, Seguimiento.Cambio c) {
        String autor = obligatorio(c.autor(), 60, "El nombre", "Escribe tu nombre antes de guardar");
        EstadoDecision estado = EstadoDecision.de(c.estado());
        String responsable = limpio(c.responsable(), 60, "El responsable");
        String motivo = limpio(c.motivo(), 500, "El motivo");
        String accion = limpio(c.proximaAccion(), 200, "La próxima acción");
        LocalDate fecha = fecha(c.fechaSeguimiento());
        if (estado == EstadoDecision.NO_PARTICIPAMOS && motivo == null) {
            throw new IllegalArgumentException("Para «No participamos» escribe el motivo: sirve para aprender qué no conviene");
        }

        return tx.execute(st -> {
            Seguimiento antes = de(portal, numero).orElse(null);
            String ahora = Fechas.ahora().truncatedTo(ChronoUnit.SECONDS).format(MOMENTO);
            Seguimiento nuevo = new Seguimiento(estado, responsable, motivo, accion, fecha, ahora, autor);

            Map<String, String[]> cambios = new LinkedHashMap<>();
            comparar(cambios, "estado", antes == null ? EstadoDecision.SIN_REVISAR.name() : antes.estado().name(), estado.name());
            comparar(cambios, "responsable", antes == null ? null : antes.responsable(), responsable);
            comparar(cambios, "motivo", antes == null ? null : antes.motivo(), motivo);
            comparar(cambios, "proximaAccion", antes == null ? null : antes.proximaAccion(), accion);
            comparar(cambios, "fechaSeguimiento", antes == null || antes.fechaSeguimiento() == null ? null
                    : antes.fechaSeguimiento().toString(), fecha == null ? null : fecha.toString());
            if (cambios.isEmpty() && antes != null) return antes;

            jdbc.update("""
                    INSERT INTO decision (portal, numero, estado, responsable, motivo, proxima_accion,
                                          fecha_seguimiento, actualizado, actualizado_por)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT (portal, numero) DO UPDATE SET
                      estado = excluded.estado, responsable = excluded.responsable, motivo = excluded.motivo,
                      proxima_accion = excluded.proxima_accion, fecha_seguimiento = excluded.fecha_seguimiento,
                      actualizado = excluded.actualizado, actualizado_por = excluded.actualizado_por""",
                    portal, numero, estado.name(), responsable, motivo, accion,
                    fecha == null ? null : fecha.toString(), ahora, autor);
            cambios.forEach((campo, par) -> jdbc.update(
                    "INSERT INTO movimiento (portal, numero, campo, antes, despues, autor, cuando) VALUES (?, ?, ?, ?, ?, ?, ?)",
                    portal, numero, campo, par[0], par[1], autor, ahora));
            return nuevo;
        });
    }

    public Seguimiento.Nota anotar(String portal, String numero, Seguimiento.NuevaNota n) {
        String autor = obligatorio(n.autor(), 60, "El nombre", "Escribe tu nombre antes de guardar");
        String texto = obligatorio(n.texto(), 2000, "La nota", "La nota está vacía");
        String ahora = Fechas.ahora().truncatedTo(ChronoUnit.SECONDS).format(MOMENTO);
        return tx.execute(st -> {
            jdbc.update("INSERT INTO nota (portal, numero, texto, autor, creada) VALUES (?, ?, ?, ?, ?)",
                    portal, numero, texto, autor, ahora);
            Long id = jdbc.queryForObject("SELECT last_insert_rowid()", Long.class);
            return new Seguimiento.Nota(id == null ? 0 : id, texto, autor, ahora);
        });
    }

    // ---------------------------------------------------------------- ayudas

    private static void comparar(Map<String, String[]> cambios, String campo, String antes, String despues) {
        if (!Objects.equals(antes, despues)) cambios.put(campo, new String[] {antes, despues});
    }

    private static String limpio(String s, int max, String campo) {
        if (s == null || s.isBlank()) return null;
        String t = s.strip();
        if (t.length() > max) throw new IllegalArgumentException(campo + " pasa de " + max + " caracteres");
        return t;
    }

    private static String obligatorio(String s, int max, String campo, String siFalta) {
        String t = limpio(s, max, campo);
        if (t == null) throw new IllegalArgumentException(siFalta);
        return t;
    }

    private static LocalDate fecha(String s) {
        if (s == null || s.isBlank()) return null;
        try {
            return LocalDate.parse(s.strip());
        } catch (DateTimeParseException e) {
            throw new IllegalArgumentException("La fecha de seguimiento no es válida (usa aaaa-mm-dd)");
        }
    }
}
