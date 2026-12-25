package com.helix.decision.api;

import com.helix.decision.service.OpportunityUnitBookService;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RequestHeader;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

import java.util.Map;

/**
 * Week U3, lane b: the read-only next-best-action UNIT book (F4) — the ACTIVE obligors homed in the reader's org unit
 * or below it, scored as their RM's book scores them. A holder of {@code opportunity-own-unit} (shipped with no role).
 * Records nothing: every act stays on {@link OpportunityController}.
 */
@RestController
@RequestMapping("/api/opportunities")
public class OpportunityUnitBookController {

    private final OpportunityUnitBookService unitBooks;

    public OpportunityUnitBookController(OpportunityUnitBookService unitBooks) {
        this.unitBooks = unitBooks;
    }

    @GetMapping("/unit-book")
    public Map<String, Object> unitBook(@RequestHeader(value = "X-Actor", required = false) String actor) {
        return unitBooks.unitBook(actor);
    }
}
