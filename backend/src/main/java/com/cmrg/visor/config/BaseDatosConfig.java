package com.cmrg.visor.config;

import java.nio.file.Files;
import javax.sql.DataSource;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.sqlite.SQLiteConfig;
import org.sqlite.SQLiteDataSource;

/** La base es de cmrg-bases (Python): aquí solo se lee, nunca se escribe. */
@Configuration
public class BaseDatosConfig {

    @Bean
    public DataSource dataSource(VisorProperties props) {
        if (props.baseDatos() == null || !Files.isRegularFile(props.baseDatos())) {
            throw new IllegalStateException("No encuentro la base de cmrg-bases en " + props.baseDatos()
                    + ". Revisa visor.base-datos en application.yml.");
        }
        SQLiteConfig cfg = new SQLiteConfig();
        cfg.setReadOnly(true);
        cfg.setBusyTimeout(5000);
        SQLiteDataSource ds = new SQLiteDataSource(cfg);
        ds.setUrl("jdbc:sqlite:" + props.baseDatos().toAbsolutePath());
        return ds;
    }
}
