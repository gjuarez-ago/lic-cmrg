package com.cmrg.visor.dominio;

import com.fasterxml.jackson.core.type.TypeReference;
import com.fasterxml.jackson.databind.ObjectMapper;
import java.sql.ResultSet;
import java.sql.SQLException;
import java.time.LocalDate;
import java.time.LocalDateTime;
import java.time.format.DateTimeFormatter;
import java.time.temporal.ChronoUnit;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Optional;
import java.util.function.Predicate;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Service;

/** Lee los expedientes de la base de cmrg-bases y calcula lo que el visor necesita. */
@Service
public class ExpedienteService {

    private static final TypeReference<Map<String, Object>> MAPA = new TypeReference<>() {};
    private static final DateTimeFormatter TEXTO = DateTimeFormatter.ofPattern("dd/MM/yyyy HH:mm");
    private static final String COLUMNAS = "id, portal, numero, url, titulo, dependencia, estado, municipio, unidad, "
            + "especialidad, tipo_procedimiento, fecha_publicacion, fecha_limite, metadatos, manual, "
            + "estado_expediente, docs_esperados, docs_obtenidos, actualizado, ";
    private static final String LIMITE_BASES = "(SELECT CASE WHEN json_valid(r.datos) THEN "
            + "json_extract(r.datos, '$.limite') END FROM requisitos r WHERE r.oportunidad_id = oportunidad.id)";

    private final JdbcTemplate jdbc;
    private final ObjectMapper json;
    private final GoNoGo goNoGo;
    private final Seguimientos seguimientos;

    public ExpedienteService(JdbcTemplate jdbc, ObjectMapper json, GoNoGo goNoGo, Seguimientos seguimientos) {
        this.jdbc = jdbc;
        this.json = json;
        this.goNoGo = goNoGo;
        this.seguimientos = seguimientos;
    }

    public List<Expediente> todos() {
        LocalDateTime ahora = Fechas.ahora();
        Map<String, Seguimiento> decisiones = seguimientos.todas();
        return jdbc.query(consulta(), (rs, i) -> leer(rs, ahora).expediente)
                .stream().map(e -> e.conSeguimiento(decisiones.get(Seguimientos.clave(e.portal(), e.numero()))))
                .toList();
    }

    /** Solo los datos del expediente (sin documentos ni cronograma). */
    public Optional<Expediente> uno(long id) {
        LocalDateTime ahora = Fechas.ahora();
        return jdbc.query(consulta() + " WHERE id = ?",
                (rs, i) -> leer(rs, ahora).expediente, id).stream().findFirst()
                .map(e -> e.conSeguimiento(seguimientos.de(e.portal(), e.numero()).orElse(null)));
    }

    public List<Expediente> buscar(Filtro f) {
        return todos().stream().filter(f.predicado()).sorted(ORDEN).toList();
    }

    public Optional<Detalle> detalle(long id) {
        LocalDateTime ahora = Fechas.ahora();
        List<Fila> filas = jdbc.query(consulta() + " WHERE id = ?", (rs, i) -> leer(rs, ahora), id);
        if (filas.isEmpty()) return Optional.empty();
        Fila f = filas.get(0);
        Expediente e = f.expediente.conSeguimiento(
                seguimientos.de(f.expediente.portal(), f.expediente.numero()).orElse(null));
        Map<String, String> datos = datosPortal(f.meta);
        return Optional.of(new Detalle(e, cronograma(datos, ahora), datos, gruposAnexos(f.meta),
                documentos(id), eventos(id), mapa(f.meta.get("clasificacion")), requisitos(id)));
    }

    public Optional<ArchivoDocumento> archivo(long documentoId) {
        return jdbc.query("SELECT d.nombre, b.ruta, b.tipo, b.mime FROM documento d "
                        + "JOIN blob b ON b.sha256 = d.sha256 WHERE d.id = ?",
                (rs, i) -> new ArchivoDocumento(rs.getString(1), rs.getString(2), rs.getString(3), rs.getString(4)),
                documentoId).stream().findFirst();
    }

    /** Archivos verificados y bytes únicos (un mismo archivo en dos expedientes cuenta una vez). */
    public Map<String, Long> totalesDocumentos() {
        return jdbc.queryForObject("SELECT (SELECT COUNT(*) FROM documento WHERE estado = 'VERIFICADO'), "
                        + "(SELECT COALESCE(SUM(bytes), 0) FROM blob)",
                (rs, i) -> Map.of("verificados", rs.getLong(1), "bytes", rs.getLong(2)));
    }

    /** Vigentes primero, por fecha de presentación más próxima; sin fecha después; vencidos al final. */
    static final Comparator<Expediente> ORDEN = Comparator
            .comparingInt((Expediente e) -> e.vencido() ? 2 : e.fechaLimite() == null ? 1 : 0)
            .thenComparing((a, b) -> {
                if (a.fechaLimite() == null || b.fechaLimite() == null) return 0;
                return a.vencido() ? b.fechaLimite().compareTo(a.fechaLimite()) : a.fechaLimite().compareTo(b.fechaLimite());
            })
            .thenComparing(Expediente::numero);

    // ---------------------------------------------------------------- lectura

    record Limite(LocalDateTime fecha, String aviso) {}

    /**
     * CFE publica la hora de apertura; las ofertas suelen cerrar antes, a la hora que dicen las bases.
     * Misma regla que cmrg-bases (fechas.py).
     */
    static Limite limite(String portal, LocalDateTime delPortal, LocalDateTime deBases) {
        if (!"cfe".equals(portal) || delPortal == null) return new Limite(delPortal, null);
        if (deBases == null)
            return new Limite(delPortal, "Es la hora de apertura: las ofertas pueden cerrar antes. "
                    + "Busca la hora límite en las bases.");
        if (!deBases.toLocalDate().equals(delPortal.toLocalDate()) || deBases.isAfter(delPortal))
            return new Limite(delPortal, "El portal y las bases no coinciden (las bases dicen "
                    + deBases.format(TEXTO) + "). Confirma la fecha en el portal.");
        return new Limite(deBases, null);
    }

    private String consulta() {
        return "SELECT " + COLUMNAS + (hayRequisitos() ? LIMITE_BASES : "NULL") + " AS limite_bases FROM oportunidad";
    }

    private boolean hayRequisitos() {
        Integer tabla = jdbc.queryForObject(
                "SELECT COUNT(*) FROM sqlite_master WHERE type = 'table' AND name = 'requisitos'", Integer.class);
        return tabla != null && tabla > 0;
    }

    private record Fila(Expediente expediente, Map<String, Object> meta) {}

    private Fila leer(ResultSet rs, LocalDateTime ahora) throws SQLException {
        Map<String, Object> meta = parsear(rs.getString("metadatos"));
        Map<String, Object> manual = parsear(rs.getString("manual"));
        Map<String, Object> crudo = mapa(meta.get("crudo"));
        Map<String, Object> busq = mapa(meta.get("busqueda"));

        String fechaLimiteTexto = primero(manual.get("fecha_limite"), rs.getString("fecha_limite"),
                etiqueta(busq, "presentacion y apertura"), etiqueta(crudo, "presentacion y apertura"));
        Limite calculado = manual.get("fecha_limite") != null
                ? new Limite(Fechas.leer(fechaLimiteTexto), null)
                : limite(rs.getString("portal"), Fechas.leer(fechaLimiteTexto), Fechas.leer(rs.getString("limite_bases")));
        LocalDateTime limite = calculado.fecha();
        Long dias = limite == null ? null : ChronoUnit.DAYS.between(ahora.toLocalDate(), limite.toLocalDate());
        boolean vencido = limite != null && limite.isBefore(ahora);

        Expediente e = new Expediente(
                rs.getLong("id"),
                rs.getString("portal"),
                rs.getString("numero"),
                primero(manual.get("titulo"), rs.getString("titulo"), etiqueta(busq, "nombre")),
                primero(manual.get("dependencia"), rs.getString("dependencia"), etiqueta(busq, "siglas dependencia")),
                primero(manual.get("estado"), rs.getString("estado")),
                primero(meta.get("estado")),
                primero(manual.get("municipio"), rs.getString("municipio")),
                primero(manual.get("unidad"), rs.getString("unidad")),
                primero(manual.get("especialidad"), rs.getString("especialidad")),
                primero(manual.get("tipo_procedimiento"), rs.getString("tipo_procedimiento"),
                        etiqueta(busq, "tipo de publicacion")),
                primero(etiqueta(crudo, "caracter"), etiqueta(busq, "caracter")),
                primero(etiqueta(crudo, "estatus del procedimiento"), etiqueta(busq, "estatus"),
                        etiqueta(crudo, "estatus")),
                primero(manual.get("fecha_publicacion"), rs.getString("fecha_publicacion")),
                limite,
                limite == null ? fechaLimiteTexto : limite.format(TEXTO),
                vencido ? null : calculado.aviso(),
                dias,
                vencido,
                rs.getString("estado_expediente"),
                (Integer) rs.getObject("docs_esperados"),
                (Integer) rs.getObject("docs_obtenidos"),
                primero(rs.getString("url"), meta.get("url_oficial")),
                rs.getString("actualizado"),
                null,
                null);
        return new Fila(e.conDictamen(goNoGo.evaluar(e)), meta);
    }

    /** Lo que publicó el portal: la ficha completa si se descargó, si no lo del listado de búsqueda. */
    private Map<String, String> datosPortal(Map<String, Object> meta) {
        Map<String, String> datos = new LinkedHashMap<>();
        for (String clave : List.of("busqueda", "crudo")) {
            mapa(meta.get(clave)).forEach((k, v) -> {
                if (v != null && !String.valueOf(v).isBlank()) datos.put(k, String.valueOf(v));
            });
        }
        return datos;
    }

    private List<Fecha> cronograma(Map<String, String> datos, LocalDateTime ahora) {
        Map<String, Fecha> porFecha = new LinkedHashMap<>();
        datos.forEach((k, v) -> {
            if (!Fechas.normalizar(k).contains("fecha")) return;
            LocalDateTime f = Fechas.leer(v);
            if (f == null) return;
            String evento = k.replaceFirst("(?i)^fecha( y hora)?( estimada)?( del| de| l[ií]mite para)? ?", "");
            evento = evento.isBlank() ? k : Character.toUpperCase(evento.charAt(0)) + evento.substring(1);
            porFecha.putIfAbsent(Fechas.normalizar(evento) + "|" + f, new Fecha(evento, f, v, f.isBefore(ahora)));
        });
        List<Fecha> lista = new ArrayList<>(porFecha.values());
        lista.sort(Comparator.comparing(Fecha::fecha));
        return lista;
    }

    @SuppressWarnings("unchecked")
    private List<Map<String, Object>> gruposAnexos(Map<String, Object> meta) {
        Object g = meta.get("grupos_anexos");
        return g instanceof List<?> l ? (List<Map<String, Object>>) l : List.of();
    }

    private List<Documento> documentos(long oportunidadId) {
        return jdbc.query("""
                SELECT d.id, d.grupo, d.nombre, d.ruta_en_zip, d.padre_id, d.fecha_publicacion, d.descripcion,
                       d.tipo_documento, d.estado, d.version, d.advertencias, d.error, b.bytes, b.tipo
                FROM documento d LEFT JOIN blob b ON b.sha256 = d.sha256
                WHERE d.oportunidad_id = ?
                ORDER BY d.grupo, COALESCE(d.padre_id, d.id), d.padre_id IS NOT NULL, d.ruta_en_zip, d.nombre
                """, (rs, i) -> new Documento(
                rs.getLong("id"), rs.getString("grupo"), rs.getString("nombre"), rs.getString("ruta_en_zip"),
                (Long) longOrNull(rs, "padre_id"), rs.getString("fecha_publicacion"), rs.getString("descripcion"),
                rs.getString("tipo_documento"), rs.getString("estado"), rs.getInt("version"),
                rs.getString("advertencias"), rs.getString("error"), rs.getString("tipo") != null,
                (Long) longOrNull(rs, "bytes"), rs.getString("tipo")), oportunidadId);
    }

    private List<Map<String, Object>> eventos(long oportunidadId) {
        return jdbc.queryForList("SELECT tipo, detalle, creado FROM evento WHERE oportunidad_id = ? "
                + "ORDER BY creado DESC LIMIT 50", oportunidadId);
    }

    /** null si cmrg-bases todavía no lee este expediente (o su base es anterior a los requisitos). */
    Map<String, Object> requisitos(long oportunidadId) {
        if (!hayRequisitos()) return null;
        return jdbc.query("SELECT datos FROM requisitos WHERE oportunidad_id = ?",
                        (rs, i) -> parsear(rs.getString(1)), oportunidadId)
                .stream().filter(m -> !m.isEmpty()).findFirst().orElse(null);
    }

    // ---------------------------------------------------------------- ayudas

    private static Long longOrNull(ResultSet rs, String col) throws SQLException {
        long v = rs.getLong(col);
        return rs.wasNull() ? null : v;
    }

    private Map<String, Object> parsear(String texto) {
        if (texto == null || texto.isBlank()) return Map.of();
        try {
            return json.readValue(texto, MAPA);
        } catch (Exception e) {
            return Map.of();
        }
    }

    @SuppressWarnings("unchecked")
    private static Map<String, Object> mapa(Object o) {
        return o instanceof Map<?, ?> m ? (Map<String, Object>) m : Map.of();
    }

    /** Valor de la primera etiqueta cuyo nombre normalizado empieza con el prefijo dado. */
    static String etiqueta(Map<String, Object> datos, String prefijo) {
        String buscado = Fechas.normalizar(prefijo);
        for (Map.Entry<String, Object> e : datos.entrySet()) {
            String k = Fechas.normalizar(e.getKey());
            if ((k.startsWith(buscado) || k.contains(" " + buscado)) && e.getValue() != null) {
                String v = String.valueOf(e.getValue()).trim();
                if (!v.isEmpty()) return v;
            }
        }
        return null;
    }

    private static String primero(Object... valores) {
        for (Object v : valores) {
            if (v != null && !String.valueOf(v).isBlank()) return String.valueOf(v).trim();
        }
        return null;
    }

    /** Filtros del tablero; null o vacío = sin filtro. */
    public record Filtro(String q, String portal, String estado, String unidad, String especialidad,
                         String expediente, String dictamen, Boolean vigentes, Integer venceEnDias,
                         String decision, Boolean tocaSeguimiento) {
        Predicate<Expediente> predicado() {
            String texto = Fechas.normalizar(q);
            LocalDate hoy = Fechas.ahora().toLocalDate();
            return e -> igual(portal, e.portal()) && igual(estado, e.estado()) && igual(unidad, e.unidad())
                    && igual(especialidad, e.especialidad()) && igual(expediente, e.estadoExpediente())
                    && igual(dictamen, e.dictamen().resultado())
                    && igual(decision, Seguimiento.estadoDe(e.seguimiento()).name())
                    && (!Boolean.TRUE.equals(tocaSeguimiento)
                        || (e.seguimiento() != null && e.seguimiento().tocaSeguimiento(hoy)))
                    && (!Boolean.TRUE.equals(vigentes) || !e.vencido())
                    && (venceEnDias == null || (!e.vencido() && e.diasRestantes() != null && e.diasRestantes() <= venceEnDias))
                    && (texto.isEmpty() || Fechas.normalizar(String.join(" ", nn(e.numero()), nn(e.titulo()),
                            nn(e.dependencia()), nn(e.municipio()))).contains(texto));
        }

        private static boolean igual(String filtro, String valor) {
            return filtro == null || filtro.isBlank() || filtro.equals(valor);
        }

        private static String nn(String s) {
            return s == null ? "" : s;
        }
    }
}
