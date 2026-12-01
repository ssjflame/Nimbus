# Sync: the Python server's HTTP test, then the same random traffic sent to both servers
python3 sync_http.py
for seed in 2 1 3 4 5; do
  python3 sync_diff.py $seed 400 | tail -n 12 | cut -c1-6000
done
