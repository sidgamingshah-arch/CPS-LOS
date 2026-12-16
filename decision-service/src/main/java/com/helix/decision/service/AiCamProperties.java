package com.helix.decision.service;

import lombok.Getter;
import lombok.Setter;
import org.springframework.boot.context.properties.ConfigurationProperties;
import org.springframework.stereotype.Component;

import java.util.LinkedHashMap;
import java.util.Map;

/**
 * The CPS → AI CAM vocabulary maps (helix.aicam.segment-map / product-map in application.yml). Kept in
 * configuration, not code: a CPS segment or facility type with no mapping is sent as "not stated" or
 * omitted with a warning, never guessed.
 */
@Component
@ConfigurationProperties(prefix = "helix.aicam")
@Getter
@Setter
public class AiCamProperties {
    private Map<String, String> segmentMap = new LinkedHashMap<>();
    private Map<String, String> productMap = new LinkedHashMap<>();
    /** Theme A1: CPS industry / sub-industry / sector code -> AI CAM industry code (unmapped = sent empty). */
    private Map<String, String> industryMap = new LinkedHashMap<>();
    /** Theme A2: origination document class -> AI CAM document type the module case is tagged with. */
    private Map<String, String> doctypeMap = new LinkedHashMap<>();
}
