package com.helix.common.dms.integrity;

/**
 * The CA-certificate verification seam (E1). A chartered accountant's certificate in India carries a UDIN (Unique
 * Document Identification Number, ICAI): 18 characters — the two-digit year, the member's six-digit membership
 * number and ten system-generated characters. A provider answers whether the issuing body holds that UDIN for that
 * member. {@code helix.dms.udin.provider}: {@code none} (default — every UDIN is reported NOT_VERIFIED, because
 * nothing verified it) or {@code stub} (the contract stub below, for tests); a bank registers its own bean for the
 * real service.
 */
public interface CertificateVerifier {

    enum Outcome {
        /** The provider holds the UDIN for the membership number it encodes. */
        VERIFIED,
        /** The provider answered and does not hold this UDIN. */
        NOT_FOUND,
        /** Nothing verified it: no provider, or the provider could not be reached. */
        NOT_VERIFIED
    }

    /** @param provider NONE | STUB | the bank's provider name; @param label what answered, for a person */
    record Verification(Outcome outcome, String provider, String label, String detail) {
    }

    String provider();

    String label();

    /** Never throws: an unreachable provider is NOT_VERIFIED with the reason. */
    Verification verify(String udin, String membershipNumber);
}
