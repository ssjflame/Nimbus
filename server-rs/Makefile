# server-rs helpers
.PHONY: parity parity-check
parity:        ## rewrite the route-by-route table in COMPAT.md and print the percentage
	python3 compat/parity.py --write
parity-check:  ## fail when COMPAT.md's table is out of date
	python3 compat/parity.py --check
