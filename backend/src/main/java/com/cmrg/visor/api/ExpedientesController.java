package com.cmrg.visor.api;

import com.cmrg.visor.dominio.Detalle;
import com.cmrg.visor.dominio.Expediente;
import com.cmrg.visor.dominio.ExpedienteService;
import com.cmrg.visor.dominio.Fechas;
import com.cmrg.visor.dominio.GoNoGo;
import com.cmrg.visor.dominio.Seguimiento;
import java.time.LocalDate;
import java.util.Comparator;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.TreeMap;
import java.util.function.Function;
import java.util.stream.Collectors;
import org.springframework.http.HttpStatus;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;
import org.springframework.web.server.ResponseStatusException;

@RestController
@RequestMapping("/api/v1")
public class ExpedientesController {

    private final ExpedienteService servicio;
    private final GoNoGo goNoGo;

    public ExpedientesController(ExpedienteService servicio, GoNoGo goNoGo) {
        this.servicio = servicio;
        this.goNoGo = goNoGo;
    }

    @GetMapping("/expedientes")
    public List<Expediente> lista(@RequestParam(required = false) String q,
                                  @RequestParam(required = false) String portal,
                                  @RequestParam(required = false) String estado,
                                  @RequestParam(required = false) String unidad,
                                  @RequestParam(required = false) String especialidad,
                                  @RequestParam(required = false) String expediente,
                                  @RequestParam(required = false) String dictamen,
                                  @RequestParam(required = false) Boolean vigentes,
                                  @RequestParam(required = false) Integer venceEnDias,
                                  @RequestParam(required = false) String decision,
                                  @RequestParam(required = false) Boolean tocaSeguimiento) {
        return servicio.buscar(new ExpedienteService.Filtro(q, portal, estado, unidad, especialidad, expediente,
                dictamen, vigentes, venceEnDias, decision, tocaSeguimiento));
    }

    @GetMapping("/expedientes/{id}")
    public Detalle detalle(@PathVariable long id) {
        return servicio.detalle(id).orElseThrow(() -> new ResponseStatusException(HttpStatus.NOT_FOUND,
                "No existe el expediente " + id));
    }

    /** Conteos para el tablero y los valores disponibles en cada filtro. */
    @GetMapping("/resumen")
    public Map<String, Object> resumen() {
        List<Expediente> todos = servicio.todos();
        List<Expediente> vigentes = todos.stream().filter(e -> !e.vencido()).toList();
        Map<String, Object> r = new LinkedHashMap<>();
        r.put("total", todos.size());
        r.put("vigentes", vigentes.size());
        r.put("completos", todos.stream().filter(e -> "COMPLETO".equals(e.estadoExpediente())).count());
        r.put("porVencer", vigentes.stream()
                .filter(e -> e.diasRestantes() != null && e.diasRestantes() <= 7).count());
        // Vencen en 2 días o menos, el pre-filtro no los descarta y nadie ha decidido: lo que hay que decidir ya.
        r.put("urgentes", vigentes.stream().filter(e -> e.diasRestantes() != null && e.diasRestantes() <= 2
                && !"NO_CONVIENE".equals(e.dictamen().resultado()) && Seguimiento.porDecidir(e.seguimiento()))
                .count());
        LocalDate hoy = Fechas.ahora().toLocalDate();
        r.put("seguimientosHoy", todos.stream()
                .filter(e -> e.seguimiento() != null && e.seguimiento().tocaSeguimiento(hoy)).count());
        r.put("decisionVigentes", contar(vigentes, e -> Seguimiento.estadoDe(e.seguimiento()).name()));
        r.put("dictamenVigentes", contar(vigentes, e -> e.dictamen().resultado()));
        r.put("porPortal", contar(todos, Expediente::portal));
        r.put("porEstado", contar(todos, Expediente::estado));
        r.put("porUnidad", contar(todos, Expediente::unidad));
        r.put("porEspecialidad", contar(todos, Expediente::especialidad));
        r.put("porExpediente", contar(todos, Expediente::estadoExpediente));
        r.put("documentos", servicio.totalesDocumentos());
        r.put("actualizado", todos.stream().map(Expediente::actualizado).filter(s -> s != null)
                .max(Comparator.naturalOrder()).orElse(null));
        return r;
    }

    @GetMapping("/reglas")
    public Object reglas() {
        return goNoGo.reglas();
    }

    private static Map<String, Long> contar(List<Expediente> lista, Function<Expediente, String> clave) {
        return lista.stream().collect(Collectors.groupingBy(e -> {
            String k = clave.apply(e);
            return k == null || k.isBlank() ? "SIN_DATO" : k;
        }, TreeMap::new, Collectors.counting()));
    }
}
