# Object-level permissions: own profiles/devices/requests/hand-offs/PINs only; nobody below changes someone above
export NIMBUS_PINS=1   # profile PINs are off by default (src/limits.rs pins_on); keep testing the paused code
python3 objauth_test.py
