# Profile hand-off (6-digit codes, approve / deny / wrong guesses), device views and roaming export / import - incl. a bundle made by the other server - on both servers
export NIMBUS_PINS=1   # diffed against Python, which still asks for PINs
python3 handoff_diff.py
# and against the recorded Python answers (compat/goldens), the way it runs once Python is gone
NIMBUS_ORACLE=replay python3 handoff_diff.py
