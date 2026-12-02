# Adding / editing titles, episode editor, uploads (titles.rs): the same requests to both servers, then the libraries are compared
python3 titles_diff.py
NIMBUS_ORACLE=replay python3 titles_diff.py   # against the recorded Python answers (compat/goldens)
