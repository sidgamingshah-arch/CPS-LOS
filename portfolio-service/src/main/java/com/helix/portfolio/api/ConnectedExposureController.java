package com.helix.portfolio.api;

import com.helix.portfolio.service.ConnectedExposureService;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestHeader;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

import java.util.Map;

/** Theme P (week 4, P2c): the SERVICE-only connected-exposure door (read-only; see {@link ConnectedExposureService}). */
@RestController
@RequestMapping("/api/portfolio/exposures")
public class ConnectedExposureController {

    private final ConnectedExposureService service;

    public ConnectedExposureController(ConnectedExposureService service) {
        this.service = service;
    }

    @PostMapping("/connected")
    public Map<String, Object> connected(@RequestBody(required = false) ConnectedExposureService.Request req,
                                         @RequestHeader(value = "X-Actor", required = false) String actor) {
        return service.connected(req, actor);
    }
}
