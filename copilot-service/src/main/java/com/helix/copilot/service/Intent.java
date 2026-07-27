package com.helix.copilot.service;

/** The topics the copilot can answer, plus the guardrail outcomes. */
public enum Intent {
    // ---- single-subject (need a deal reference) ----
    SUMMARY,
    RATING,
    CAPITAL,
    PRICING,
    SPREAD,
    COVENANTS,
    DECISION,
    KYC,
    SCREENING,
    UBO,
    // ---- dual-mode (deal-scoped or book-wide) ----
    ECL,
    EWS,
    CONCENTRATION,
    PORTFOLIO,
    // ---- book-wide / cross-cutting analytics ----
    PORTFOLIO_EXPOSURE,     // total / by-dimension exposure (composition)
    CONCENTRATION_DIM,      // multi-dimensional concentration (sector / geography / …)
    COVENANT_BREACH_LIST,   // book-wide covenant breaches / overdue tests
    EWS_WATCHLIST,          // book-wide early-warning watchlist
    RAROC_VARIANCE,         // RAROC actual-vs-projected variance + in-pipeline below-hurdle
    OVERRIDE_STATS,         // book-wide rating-override governance stats (override rate by segment)
    MIS_TAT,                // turnaround / SLA / pipeline ageing
    QUEUES,                 // pending work: decisioning / MER / CAD / CAP / FI / concessions
    PEER_COMPARE,           // peer-cohort benchmark for a subject deal
    LIMITS,                 // country / department / FI / override limits
    EXPORTS,                // downstream canonical export batches (ERM / Finance-GL / CPR / CRILC)
    // ---- knowledge / help ----
    DEFINITIONAL,           // glossary of wholesale-credit terms (HELP)
    EXPLAIN,                // how the copilot / Helix governance works, or "explain this deal"
    // ---- guardrail outcomes ----
    ACTION_BLOCKED,   // a credit-consequential action — refused, routed to the gated workflow
    UNKNOWN
}
