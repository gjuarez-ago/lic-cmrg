package com.cmrg.visor.api;

import org.springframework.stereotype.Controller;
import org.springframework.web.bind.annotation.GetMapping;

/** Las rutas de Angular se recargan sin 404: todas entregan index.html. */
@Controller
public class SpaController {

    @GetMapping({"/", "/expedientes/**", "/busquedas", "/reglas", "/perfil"})
    public String index() {
        return "forward:/index.html";
    }
}
