package com.cmrg.visor.dominio;

import java.text.Normalizer;
import java.time.DateTimeException;
import java.time.LocalDateTime;
import java.time.ZoneOffset;
import java.util.Locale;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/** Los portales publican "dd/mm/aaaa hh:mm" en hora del centro de México (UTC-6, sin horario de verano). */
public final class Fechas {

    public static final ZoneOffset CDMX = ZoneOffset.ofHours(-6);
    private static final Pattern FECHA =
            Pattern.compile("(\\d{1,2})/(\\d{1,2})/(\\d{4})(?:\\D{1,3}(\\d{1,2}):(\\d{2}))?");

    private Fechas() {}

    /** Primera fecha que aparezca en el texto, o null. */
    public static LocalDateTime leer(String texto) {
        if (texto == null) return null;
        Matcher m = FECHA.matcher(texto);
        if (!m.find()) return null;
        try {
            int hora = m.group(4) == null ? 0 : Integer.parseInt(m.group(4));
            int minuto = m.group(5) == null ? 0 : Integer.parseInt(m.group(5));
            return LocalDateTime.of(Integer.parseInt(m.group(3)), Integer.parseInt(m.group(2)),
                    Integer.parseInt(m.group(1)), hora, minuto);
        } catch (DateTimeException e) {
            return null;
        }
    }

    public static LocalDateTime ahora() {
        return LocalDateTime.now(CDMX);
    }

    /** Sin acentos, minúsculas y espacios simples: para comparar etiquetas de los portales. */
    public static String normalizar(String s) {
        if (s == null) return "";
        String sin = Normalizer.normalize(s, Normalizer.Form.NFD).replaceAll("\\p{M}", "");
        return sin.toLowerCase(Locale.ROOT).replaceAll("\\s+", " ").trim();
    }
}
