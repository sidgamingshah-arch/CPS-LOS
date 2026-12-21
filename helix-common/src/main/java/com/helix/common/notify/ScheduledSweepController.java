package com.helix.common.notify;

import com.helix.common.web.ApiException;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestHeader;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * Theme J: the scheduled sweeps this service registers, their last run on this instance, and a run-now that takes the
 * same cluster lock as the timer. {@code holdMs} is a test arm (keeps the lock briefly so a concurrent second call can
 * be shown to skip), refused unless {@code helix.notify.test-enqueue-enabled=true}.
 */
@RestController
@RequestMapping("/api/sweeps")
public class ScheduledSweepController {

    private final List<ScheduledSweep> sweeps;
    private final ScheduledSweepRunner runner;
    private final boolean testArms;
    private final org.springframework.beans.factory.ObjectProvider<com.helix.common.rbac.ActorDirectory> directory;

    public ScheduledSweepController(List<ScheduledSweep> sweeps, ScheduledSweepRunner runner,
                                    @Value("${helix.notify.test-enqueue-enabled:false}") boolean testArms,
                                    org.springframework.beans.factory.ObjectProvider<com.helix.common.rbac.ActorDirectory> directory) {
        this.directory = directory;
        this.sweeps = sweeps;
        this.runner = runner;
        this.testArms = testArms;
    }

    @GetMapping
    public Map<String, Object> status() {
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("registered", sweeps.stream().map(ScheduledSweep::name).sorted().toList());
        out.put("thisInstance", runner.status());
        return out;
    }

    @PostMapping("/{name}/run-now")
    public Map<String, Object> runNow(@PathVariable String name,
                                      @RequestParam(required = false) Long holdMs,
                                      @RequestHeader(value = "X-Actor", required = false) String actor) {
        String who = OperatorGate.requirePerson(directory, actor, "run a scheduled sweep now");
        ScheduledSweep s = sweeps.stream().filter(x -> x.name().equals(name)).findFirst()
                .orElseThrow(() -> ApiException.notFound("No scheduled sweep '" + name + "' in this service"));
        long hold = ScheduledSweepRunner.holdMs(holdMs, testArms);
        Map<String, Object> out = runner.run(s.name(), "RUN_NOW", hold, () -> s.runOnce(who));
        out.put("requestedBy", who);
        return out;
    }
}
