// Nimbus adaptive sharpen — a small contrast-adaptive sharpening pass (the idea of AMD FidelityFX CAS, MIT),
// written for Nimbus. Runs after scaling: sharpens soft edges more than already-crisp ones, never overshoots.
// Part of Nimbus (GPL-3.0).

//!HOOK SCALED
//!BIND HOOKED
//!DESC Nimbus adaptive sharpen

#define SHARPNESS 0.55   // 0 = gentle … 1 = strong

vec4 hook() {
    vec4 centre = HOOKED_tex(HOOKED_pos);
    vec3 c = centre.rgb;
    vec3 n = HOOKED_texOff(vec2( 0.0, -1.0)).rgb;
    vec3 s = HOOKED_texOff(vec2( 0.0,  1.0)).rgb;
    vec3 e = HOOKED_texOff(vec2( 1.0,  0.0)).rgb;
    vec3 w = HOOKED_texOff(vec2(-1.0,  0.0)).rgb;

    vec3 lo = min(c, min(min(n, s), min(e, w)));
    vec3 hi = max(c, max(max(n, s), max(e, w)));
    // How much room there is before clipping, relative to the local peak: flat or high-contrast areas get less.
    vec3 amount = sqrt(clamp(min(lo, 1.0 - hi) / max(hi, vec3(1e-5)), 0.0, 1.0));
    vec3 weight = amount * (-1.0 / mix(8.0, 5.0, SHARPNESS));
    vec3 outc = (c + (n + s + e + w) * weight) / (1.0 + 4.0 * weight);
    return vec4(clamp(outc, 0.0, 1.0), centre.a);
}
