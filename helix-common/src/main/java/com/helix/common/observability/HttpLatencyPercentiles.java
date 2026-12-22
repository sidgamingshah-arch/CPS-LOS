package com.helix.common.observability;

import io.micrometer.core.instrument.Meter;
import io.micrometer.core.instrument.config.MeterFilter;
import io.micrometer.core.instrument.distribution.DistributionStatisticConfig;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;

/**
 * Theme L — {@code http.server.requests} carries a client-side median and 95th percentile per endpoint, so the API usage
 * view can state a latency beyond the mean and the decaying max. No histogram buckets are published (they would
 * multiply the scrape); the percentiles are this instance's own and are not added across instances.
 */
@Configuration
public class HttpLatencyPercentiles {

    @Bean
    public MeterFilter helixHttpServerPercentiles() {
        return new MeterFilter() {
            @Override
            public DistributionStatisticConfig configure(Meter.Id id, DistributionStatisticConfig config) {
                if ("http.server.requests".equals(id.getName())) {
                    return DistributionStatisticConfig.builder().percentiles(0.5, 0.95).build().merge(config);
                }
                return config;
            }
        };
    }
}
