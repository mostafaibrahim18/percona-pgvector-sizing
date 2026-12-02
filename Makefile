# Optional shortcuts. Every target just runs the matching script.
.PHONY: prereqs cluster operator db setup venv load grid analyze teardown

prereqs:  ; ./scripts/00-prereqs.sh
cluster:  ; ./scripts/01-create-cluster.sh
operator: ; ./scripts/02-install-operator.sh
db:       ; ./scripts/03-deploy-db.sh

setup: prereqs cluster operator db

venv:
	python3 -m venv .venv
	.venv/bin/pip install -r lab/requirements.txt

load:     ; .venv/bin/python lab/load_embeddings.py
grid:     ; ./scripts/05-run-grid.sh

analyze:
	.venv/bin/python lab/analyze.py
	.venv/bin/python lab/analyze.py --csv results/raw/grid-items.csv

teardown: ; ./scripts/99-teardown.sh
