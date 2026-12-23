package com.cmrg.visor.api;

import com.cmrg.visor.config.VisorProperties;
import com.cmrg.visor.dominio.ArchivoDocumento;
import com.cmrg.visor.dominio.ExpedienteService;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import org.springframework.core.io.FileSystemResource;
import org.springframework.core.io.Resource;
import org.springframework.http.ContentDisposition;
import org.springframework.http.HttpHeaders;
import org.springframework.http.HttpStatus;
import org.springframework.http.MediaType;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;
import org.springframework.web.server.ResponseStatusException;

/** Entrega el archivo verificado de un documento. Solo sirve rutas dentro de la carpeta de blobs. */
@RestController
public class DocumentosController {

    private final ExpedienteService servicio;
    private final Path raiz;

    public DocumentosController(ExpedienteService servicio, VisorProperties props) throws IOException {
        this.servicio = servicio;
        this.raiz = props.blobs().toRealPath();
    }

    @GetMapping("/api/v1/documentos/{id}/archivo")
    public ResponseEntity<Resource> archivo(@PathVariable long id,
                                            @RequestParam(defaultValue = "false") boolean descargar) {
        ArchivoDocumento a = servicio.archivo(id).orElseThrow(this::noHay);
        Path ruta;
        try {
            ruta = Path.of(a.ruta()).toRealPath();
        } catch (IOException | RuntimeException e) {
            throw noHay();
        }
        if (!ruta.startsWith(raiz) || !Files.isRegularFile(ruta)) throw noHay();

        // Solo PDF se abre en el navegador; lo demás (Word, Excel, ZIP, DWG...) se descarga.
        boolean enLinea = !descargar && "pdf".equals(a.tipo());
        MediaType tipo = enLinea ? MediaType.APPLICATION_PDF : MediaType.APPLICATION_OCTET_STREAM;
        ContentDisposition disp = (enLinea ? ContentDisposition.inline() : ContentDisposition.attachment())
                .filename(a.nombre(), StandardCharsets.UTF_8).build();
        return ResponseEntity.ok()
                .contentType(tipo)
                .header(HttpHeaders.CONTENT_DISPOSITION, disp.toString())
                .header("X-Content-Type-Options", "nosniff")
                .body(new FileSystemResource(ruta));
    }

    private ResponseStatusException noHay() {
        return new ResponseStatusException(HttpStatus.NOT_FOUND, "Archivo no disponible");
    }
}
