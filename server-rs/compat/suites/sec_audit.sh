# Pre-1.0 security audit: traversal, SSRF, CSRF, headers, anonymous access, brute force, oversized requests, file modes
export NIMBUS_PINS=1   # profile PINs are off by default (src/limits.rs pins_on); keep auditing the paused code
python3 sec_audit_test.py
