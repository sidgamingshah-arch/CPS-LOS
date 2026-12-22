package com.helix.common.security;

import java.util.Map;

/**
 * Theme N — the ACTIVE branding (product name, tagline, palette, stored logo) the sign-in screen needs BEFORE anyone
 * has a token. Implemented by config-service (the BRANDING master); {@link SecurityController#mode()} adds it to its
 * existing open, pre-login answer, so no path is opened for it. Only the validated, public presentation fields are
 * returned; null when no branding is active, and then the answer is exactly what it was before branding existed.
 */
public interface BrandingSource {

    Map<String, Object> activeBranding();
}
