package com.cmrg.visor.api;

import com.cmrg.visor.dominio.Busquedas;
import com.fasterxml.jackson.databind.JsonNode;
import java.io.UncheckedIOException;
import java.util.Map;
import org.springframework.http.MediaType;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.ExceptionHandler;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

/** Búsquedas guardadas. Solo JSON: un formulario de otra página no puede escribir aquí. */
@RestController
@RequestMapping("/api/v1/busquedas")
public class BusquedasController {

    private final Busquedas busquedas;

    public BusquedasController(Busquedas busquedas) {
        this.busquedas = busquedas;
    }

    @GetMapping
    public JsonNode ver() {
        return busquedas.ver();
    }

    /** Enseña qué encontraría, sin guardar nada. */
    @PostMapping(path = "/probar", consumes = MediaType.APPLICATION_JSON_VALUE)
    public JsonNode probar(@RequestBody JsonNode criterios) {
        return busquedas.probar(criterios);
    }

    @PostMapping(consumes = MediaType.APPLICATION_JSON_VALUE)
    public JsonNode guardar(@RequestBody JsonNode busqueda) {
        return busquedas.guardar(busqueda);
    }

    @PostMapping(path = "/borrar", consumes = MediaType.APPLICATION_JSON_VALUE)
    public JsonNode borrar(@RequestBody JsonNode busqueda) {
        return busquedas.borrar(busqueda.path("nombre").asText(null));
    }

    @ExceptionHandler(IllegalArgumentException.class)
    public ResponseEntity<Map<String, String>> invalido(IllegalArgumentException ex) {
        return ResponseEntity.badRequest().body(Map.of("mensaje", ex.getMessage()));
    }

    @ExceptionHandler(UncheckedIOException.class)
    public ResponseEntity<Map<String, String>> noContesta(UncheckedIOException ex) {
        return ResponseEntity.internalServerError().body(Map.of("mensaje", ex.getMessage()));
    }
}
