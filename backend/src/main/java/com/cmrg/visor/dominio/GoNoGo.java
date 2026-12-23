package com.cmrg.visor.dominio;

import com.cmrg.visor.config.VisorProperties;
import java.util.ArrayList;
import java.util.List;
import java.util.Locale;
import org.springframework.stereotype.Component;

/**
 * Pre-filtro determinista para ordenar el trabajo comercial. No aprueba nada:
 * lo desconocido va a REVISAR y la decisión final es de una persona.
 */
@Component
public class GoNoGo {

    public static final String PASA = "PASA", REVISAR = "REVISAR", FALLA = "FALLA", INFO = "INFO";
    public static final String CONVIENE = "CONVIENE", NO_CONVIENE = "NO_CONVIENE";

    private final VisorProperties.Reglas reglas;

    public GoNoGo(VisorProperties props) {
        this.reglas = props.reglas();
    }

    public VisorProperties.Reglas reglas() {
        return reglas;
    }

    public Dictamen evaluar(Expediente e) {
        List<Regla> r = new ArrayList<>();
        r.add(cobertura(e));
        r.add(especialidad(e));
        r.add(plazo(e));
        r.add(estatus(e));
        r.add(expediente(e));

        Regla falla = r.stream().filter(x -> FALLA.equals(x.resultado())).findFirst().orElse(null);
        if (falla != null) return new Dictamen(NO_CONVIENE, falla.motivo(), r);
        Regla revisar = r.stream().filter(x -> REVISAR.equals(x.resultado())).findFirst().orElse(null);
        if (revisar != null) return new Dictamen(REVISAR, revisar.motivo(), r);
        return new Dictamen(CONVIENE, "Cumple todas las reglas", r);
    }

    private Regla cobertura(Expediente e) {
        String u = e.unidad();
        String n = "Cobertura";
        if (u == null || u.isBlank()) return new Regla(n, REVISAR, "Sin unidad asignada");
        if (reglas.unidadesActivas().contains(u)) return new Regla(n, PASA, "Unidad " + titulo(u));
        if ("FUERA_DE_COBERTURA".equals(u)) return new Regla(n, FALLA, "Fuera de la zona de cobertura");
        if ("REVISAR_COBERTURA".equals(u))
            return new Regla(n, REVISAR, "Zona por confirmar (municipios autorizados sin definir)");
        return new Regla(n, REVISAR, "Unidad " + titulo(u) + " no está activa");
    }

    private Regla especialidad(Expediente e) {
        String s = e.especialidad();
        String n = "Especialidad";
        if (s == null || s.isBlank() || "SIN_ESPECIALIDAD".equals(s))
            return new Regla(n, REVISAR, "No se detectó la especialidad");
        if (reglas.especialidadesRechazadas().contains(s))
            return new Regla(n, FALLA, titulo(s) + ": CMRG no participa en esta especialidad");
        if (reglas.especialidadesAceptadas().contains(s)) return new Regla(n, PASA, titulo(s));
        return new Regla(n, REVISAR, titulo(s) + " no está en las especialidades aceptadas");
    }

    private Regla plazo(Expediente e) {
        String n = "Plazo";
        if (e.fechaLimite() == null) return new Regla(n, REVISAR, "Sin fecha de presentación de proposiciones");
        if (e.vencido()) return new Regla(n, FALLA, "La presentación ya pasó (" + e.fechaLimiteTexto() + ")");
        long d = e.diasRestantes() == null ? 0 : e.diasRestantes();
        String texto = d == 0 ? "La presentación es hoy" : "Quedan " + d + (d == 1 ? " día" : " días");
        if (d < reglas.diasMinimos())
            return new Regla(n, REVISAR, texto + " (mínimo " + reglas.diasMinimos() + ")");
        return new Regla(n, PASA, texto);
    }

    private Regla estatus(Expediente e) {
        String n = "Estatus en el portal";
        String s = e.estatusPortal();
        if (s == null || s.isBlank()) return new Regla(n, INFO, "El portal no lo informa");
        String mayus = Fechas.normalizar(s).toUpperCase(Locale.ROOT);
        for (String palabra : reglas.estatusDescartados()) {
            if (mayus.contains(palabra.toUpperCase(Locale.ROOT))) return new Regla(n, FALLA, s);
        }
        return new Regla(n, PASA, s);
    }

    private Regla expediente(Expediente e) {
        String n = "Expediente";
        String s = e.estadoExpediente() == null ? "" : e.estadoExpediente();
        String conteo = e.docsEsperados() == null ? "" : " (" + nz(e.docsObtenidos()) + " de " + e.docsEsperados() + ")";
        return switch (s) {
            case "COMPLETO" -> new Regla(n, PASA, "Bases completas y verificadas" + conteo);
            case "PARCIAL" -> new Regla(n, REVISAR, "Bases incompletas" + conteo);
            case "SIN_DESCARGAR" -> new Regla(n, REVISAR, "Falta descargar las bases");
            default -> new Regla(n, REVISAR, "Expediente " + titulo(s) + conteo);
        };
    }

    private static int nz(Integer i) {
        return i == null ? 0 : i;
    }

    static String titulo(String clave) {
        if (clave == null || clave.isBlank()) return "";
        String t = clave.replace('_', ' ').toLowerCase(Locale.ROOT);
        return Character.toUpperCase(t.charAt(0)) + t.substring(1);
    }
}
