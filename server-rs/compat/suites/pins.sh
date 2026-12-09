# Profile PINs, trusted devices and per-device limits (limits.py / src/limits.rs): the same HTTP tests on both servers
NIMBUS_PINS=1 python3 pins_test.py   # PINs are off by default (src/limits.rs pins_on); test the paused code anyway
