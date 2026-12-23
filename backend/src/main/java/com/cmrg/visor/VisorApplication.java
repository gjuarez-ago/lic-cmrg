package com.cmrg.visor;

import org.springframework.boot.SpringApplication;
import org.springframework.boot.autoconfigure.SpringBootApplication;
import org.springframework.boot.context.properties.ConfigurationPropertiesScan;

@SpringBootApplication
@ConfigurationPropertiesScan
public class VisorApplication {
    public static void main(String[] args) {
        SpringApplication.run(VisorApplication.class, args);
    }
}
