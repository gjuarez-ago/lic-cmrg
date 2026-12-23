package com.cmrg.visor.dominio;

import java.util.List;

/** resultado: CONVIENE, REVISAR o NO_CONVIENE. motivo: la razón que más pesa. */
public record Dictamen(String resultado, String motivo, List<Regla> reglas) {}
