package com.cmrg.visor.config;

import jakarta.servlet.FilterChain;
import jakarta.servlet.ServletException;
import jakarta.servlet.http.HttpServletRequest;
import jakarta.servlet.http.HttpServletResponse;
import java.io.IOException;
import java.net.URI;
import java.util.Set;
import org.springframework.stereotype.Component;
import org.springframework.web.filter.OncePerRequestFilter;

/**
 * El visor no tiene inicio de sesión: solo atiende a esta PC. Rechaza peticiones a la API con otro
 * nombre de servidor (evita que una página web "renombre" 127.0.0.1) y escrituras que vengan de otra página.
 */
@Component
public class SoloEstaPc extends OncePerRequestFilter {

    private static final Set<String> LOCALES = Set.of("127.0.0.1", "localhost", "[::1]");

    @Override
    protected boolean shouldNotFilter(HttpServletRequest req) {
        return !req.getRequestURI().startsWith("/api/");
    }

    @Override
    protected void doFilterInternal(HttpServletRequest req, HttpServletResponse res, FilterChain chain)
            throws ServletException, IOException {
        if (!LOCALES.contains(req.getServerName())) {
            res.sendError(HttpServletResponse.SC_FORBIDDEN, "El visor solo atiende a esta PC");
            return;
        }
        boolean escribe = !"GET".equals(req.getMethod()) && !"HEAD".equals(req.getMethod());
        String origen = req.getHeader("Origin");
        if (escribe && origen != null && !local(origen)) {
            res.sendError(HttpServletResponse.SC_FORBIDDEN, "Cambio rechazado: viene de otra página");
            return;
        }
        chain.doFilter(req, res);
    }

    private static boolean local(String origen) {
        try {
            String host = URI.create(origen).getHost();
            return host != null && (LOCALES.contains(host) || "::1".equals(host));
        } catch (IllegalArgumentException e) {
            return false;
        }
    }
}
