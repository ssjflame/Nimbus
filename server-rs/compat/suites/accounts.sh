# Accounts, roles, devices, invites, pairing (the Python server's own HTTP tests, run against the Rust binary)
# pip: opencv-python-headless numpy
# retry: 1     (the OpenCV read-back of the pairing QR is flaky now and then)
python3 acct_tests.py
