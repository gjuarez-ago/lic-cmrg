package com.cmrg.visor.api;

import com.cmrg.visor.dominio.Expediente;
import com.cmrg.visor.dominio.ExpedienteService;
import com.cmrg.visor.dominio.Seguimiento;
import com.cmrg.visor.dominio.Seguimientos;
import java.util.Map;
import org.springframework.http.HttpStatus;
import org.springframework.http.MediaType;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.ExceptionHandler;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.PutMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.ResponseStatus;
import org.springframework.web.bind.annotation.RestController;
import org.springframework.web.server.ResponseStatusException;

/** Decisión, notas e historial de un expediente. Solo JSON: un formulario de otra página no puede escribir aquí. */
@RestController
@RequestMapping("/api/v1/expedientes/{id}")
public class SeguimientoController {

    private final ExpedienteService expedientes;
    private final Seguimientos seguimientos;

    public SeguimientoController(ExpedienteService expedientes, Seguimientos seguimientos) {
        this.expedientes = expedientes;
        this.seguimientos = seguimientos;
    }

    @GetMapping("/seguimiento")
    public Seguimiento.Historial historial(@PathVariable long id) {
        Expediente e = expediente(id);
        return seguimientos.historial(e.portal(), e.numero());
    }

    @PutMapping(path = "/decision", consumes = MediaType.APPLICATION_JSON_VALUE)
    public Seguimiento decidir(@PathVariable long id, @RequestBody Seguimiento.Cambio cambio) {
        Expediente e = expediente(id);
        return seguimientos.guardar(e.portal(), e.numero(), cambio);
    }

    @PostMapping(path = "/notas", consumes = MediaType.APPLICATION_JSON_VALUE)
    @ResponseStatus(HttpStatus.CREATED)
    public Seguimiento.Nota anotar(@PathVariable long id, @RequestBody Seguimiento.NuevaNota nota) {
        Expediente e = expediente(id);
        return seguimientos.anotar(e.portal(), e.numero(), nota);
    }

    @ExceptionHandler(IllegalArgumentException.class)
    public ResponseEntity<Map<String, String>> invalido(IllegalArgumentException ex) {
        return ResponseEntity.badRequest().body(Map.of("mensaje", ex.getMessage()));
    }

    private Expediente expediente(long id) {
        return expedientes.uno(id).orElseThrow(() -> new ResponseStatusException(HttpStatus.NOT_FOUND,
                "No existe el expediente " + id));
    }
}
