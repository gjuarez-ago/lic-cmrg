package com.cmrg.visor.api;

import com.cmrg.visor.dominio.ConexionPortal;
import java.io.UncheckedIOException;
import java.util.Map;
import org.springframework.http.HttpStatus;
import org.springframework.http.MediaType;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.ExceptionHandler;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.ResponseStatus;
import org.springframework.web.bind.annotation.RestController;

/** Cuenta de Compras MX: estado y botón Conectar. No recibe ni devuelve credenciales. */
@RestController
@RequestMapping("/api/v1/conexion")
public class ConexionController {

    private final ConexionPortal conexion;

    public ConexionController(ConexionPortal conexion) {
        this.conexion = conexion;
    }

    @GetMapping
    public ConexionPortal.Conexion ver() {
        return conexion.ver();
    }

    /** Solo JSON: así un formulario de otra página no puede abrir la ventana. */
    @PostMapping(consumes = MediaType.APPLICATION_JSON_VALUE)
    @ResponseStatus(HttpStatus.ACCEPTED)
    public ConexionPortal.Conexion conectar() {
        return conexion.conectar();
    }

    @ExceptionHandler(IllegalStateException.class)
    public ResponseEntity<Map<String, String>> ocupado(IllegalStateException ex) {
        return ResponseEntity.status(HttpStatus.CONFLICT).body(Map.of("mensaje", ex.getMessage()));
    }

    @ExceptionHandler(UncheckedIOException.class)
    public ResponseEntity<Map<String, String>> noAbre(UncheckedIOException ex) {
        return ResponseEntity.internalServerError().body(Map.of("mensaje", ex.getMessage()));
    }
}
