.PHONY: install test stack seed seed-check showcase structure e2e frontend frontend-dev compose-up lint-compose

install:            ## venv + backend deps (+ dev extras)
	python3 -m venv .venv && .venv/bin/pip install -e ".[dev]"

test:               ## full backend test suite
	.venv/bin/pytest

stack:              ## run all 10 services locally (SQLite, offline model, dev mode)
	.venv/bin/python scripts/run_stack.py --dev

seed-check:         ## validate the shipped config the way the API will, offline
	.venv/bin/python scripts/check_seed.py

seed:               ## fill any gaps in the shipped config (the service installs it itself)
	.venv/bin/python scripts/seed_cbuae_format.py

showcase:           ## one transaction with its CAM already drafted, to look at
	.venv/bin/python scripts/seed_showcase.py

structure:          ## what a live model's drafts say each section's contract could pin
	.venv/bin/python scripts/analyse_structure.py

e2e:                ## full BRD §9 acceptance walkthrough (starts its own stack)
	.venv/bin/python scripts/e2e_demo.py

frontend:           ## install + production build of the SPA
	cd frontend && npm install && npm run build

frontend-dev:       ## Vite dev server on :5173 (proxies /api -> :8080)
	cd frontend && npm run dev

compose-up:         ## containerised stack: PostgreSQL + 9 services
	docker compose up --build

lint-compose:       ## validate compose file
	docker compose config -q
