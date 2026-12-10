package com.helix.origination.api;

import com.helix.origination.service.FinExtractService;
import com.helix.origination.service.FinExtractService.AdoptRequest;
import com.helix.origination.service.FinExtractService.AdoptResult;
import com.helix.origination.service.FinExtractService.RejectRequest;
import com.helix.origination.service.FinExtractService.RunView;
import org.springframework.http.MediaType;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestHeader;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;
import org.springframework.web.multipart.MultipartFile;

import java.util.List;
import java.util.Map;

/**
 * FinExtract — financial-statement extraction for a deal (module replacement, step 2).
 *
 * <p>Every write needs a named {@code X-Actor}; there is no default, because each of these acts is a
 * human's: sending a statement, adopting a batch, rejecting one.</p>
 */
@RestController
public class FinExtractController {

    private final FinExtractService finExtract;

    public FinExtractController(FinExtractService finExtract) {
        this.finExtract = finExtract;
    }

    /** Whether the module is reachable, and so which path is primary. */
    @GetMapping("/api/fin-extract/status")
    public Map<String, Object> status() {
        return finExtract.status();
    }

    @PostMapping(value = "/api/applications/{reference}/fin-extract", consumes = MediaType.MULTIPART_FORM_DATA_VALUE)
    public RunView start(@PathVariable String reference, @RequestParam("file") MultipartFile file,
                         @RequestHeader(value = "X-Actor", required = false) String actor) {
        return finExtract.start(reference, file, actor);
    }

    @GetMapping("/api/applications/{reference}/fin-extract")
    public List<RunView> list(@PathVariable String reference) {
        return finExtract.list(reference);
    }

    @GetMapping("/api/applications/{reference}/fin-extract/{id}")
    public RunView get(@PathVariable String reference, @PathVariable Long id,
                       @RequestHeader(value = "X-Actor", required = false) String actor) {
        return finExtract.get(reference, id, actor);
    }

    @PostMapping("/api/applications/{reference}/fin-extract/{id}/refresh")
    public RunView refresh(@PathVariable String reference, @PathVariable Long id,
                           @RequestHeader(value = "X-Actor", required = false) String actor) {
        return finExtract.refresh(reference, id, actor);
    }

    @PostMapping("/api/applications/{reference}/fin-extract/{id}/adopt")
    public AdoptResult adopt(@PathVariable String reference, @PathVariable Long id,
                             @RequestBody(required = false) AdoptRequest req,
                             @RequestHeader(value = "X-Actor", required = false) String actor) {
        return finExtract.adopt(reference, id, req, actor);
    }

    @PostMapping("/api/applications/{reference}/fin-extract/{id}/reject")
    public RunView reject(@PathVariable String reference, @PathVariable Long id,
                          @RequestBody(required = false) RejectRequest req,
                          @RequestHeader(value = "X-Actor", required = false) String actor) {
        return finExtract.reject(reference, id, req, actor);
    }

    /** The source page as the module rendered it, for the side-by-side view (1-based page). */
    @GetMapping(value = "/api/applications/{reference}/fin-extract/{id}/pages/{page}", produces = MediaType.IMAGE_PNG_VALUE)
    public ResponseEntity<byte[]> page(@PathVariable String reference, @PathVariable Long id, @PathVariable int page,
                                       @RequestHeader(value = "X-Actor", required = false) String actor) {
        return ResponseEntity.ok().contentType(MediaType.IMAGE_PNG)
                .body(finExtract.pageImage(reference, id, page, actor));
    }
}
