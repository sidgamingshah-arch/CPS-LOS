package com.helix.config.api;

import com.helix.config.service.UserAdminService;
import org.springframework.http.CacheControl;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestHeader;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * U4 lane d: user administration ({@code /api/users}) — the people, the joiner / mover / leaver changes and a
 * leaver's readiness. Reads need {@code access-report-read}; a proposal {@code user-admin-propose}; an approval or a
 * rejection {@code user-admin-approve} held by a person other than the proposer. Every write needs X-Actor (no
 * default). Every answer is {@code Cache-Control: no-store}: an approval's answer carries a joiner's one-time initial
 * credential. See {@link UserAdminService}.
 */
@RestController
@RequestMapping("/api/users")
public class UserAdminController {

    private final UserAdminService users;

    public UserAdminController(UserAdminService users) {
        this.users = users;
    }

    private static <T> ResponseEntity<T> noStore(T body) {
        return ResponseEntity.ok().cacheControl(CacheControl.noStore()).body(body);
    }

    @GetMapping
    public ResponseEntity<Map<String, Object>> people(@RequestHeader(value = "X-Actor", required = false) String actor) {
        return noStore(users.people(actor));
    }

    @GetMapping("/vocabulary")
    public ResponseEntity<Map<String, Object>> vocabulary(@RequestHeader(value = "X-Actor", required = false) String actor) {
        return noStore(users.vocabulary(actor));
    }

    @GetMapping("/changes")
    public ResponseEntity<List<Map<String, Object>>> changes(@RequestHeader(value = "X-Actor", required = false) String actor,
                                                             @RequestParam(value = "status", required = false) String status) {
        return noStore(users.changes(actor, status));
    }

    @GetMapping("/changes/{ref}")
    public ResponseEntity<Map<String, Object>> change(@PathVariable String ref,
                                                      @RequestHeader(value = "X-Actor", required = false) String actor) {
        return noStore(users.change(actor, ref));
    }

    @PostMapping("/changes")
    public ResponseEntity<Map<String, Object>> propose(@RequestHeader(value = "X-Actor", required = false) String actor,
                                                       @RequestBody(required = false) Map<String, Object> body) {
        return noStore(users.propose(actor, body));
    }

    @PostMapping("/changes/{ref}/approve")
    public ResponseEntity<Map<String, Object>> approve(@PathVariable String ref,
                                                       @RequestHeader(value = "X-Actor", required = false) String actor,
                                                       @RequestBody(required = false) Map<String, Object> body) {
        UserAdminService.Approval a = users.approve(ref, actor, body);
        Map<String, Object> out = new LinkedHashMap<>(a.change());
        if (a.credential() != null) out.put("credential", a.credential());
        return noStore(out);
    }

    @PostMapping("/changes/{ref}/reject")
    public ResponseEntity<Map<String, Object>> reject(@PathVariable String ref,
                                                      @RequestHeader(value = "X-Actor", required = false) String actor,
                                                      @RequestBody(required = false) Map<String, Object> body) {
        return noStore(users.reject(ref, actor, body));
    }

    @PostMapping("/changes/{ref}/withdraw")
    public ResponseEntity<Map<String, Object>> withdraw(@PathVariable String ref,
                                                        @RequestHeader(value = "X-Actor", required = false) String actor,
                                                        @RequestBody(required = false) Map<String, Object> body) {
        return noStore(users.withdraw(ref, actor, body));
    }

    @GetMapping("/{actorKey}/leaver-readiness")
    public ResponseEntity<Map<String, Object>> leaverReadiness(@PathVariable String actorKey,
                                                               @RequestHeader(value = "X-Actor", required = false) String actor) {
        return noStore(users.leaverReadiness(actor, actorKey));
    }
}
