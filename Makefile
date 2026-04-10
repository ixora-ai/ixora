.PHONY: lint typecheck fmt test tools up restart down validate

lint:
	uv run ruff check .

typecheck:
	uv run mypy . --config-file pyproject.toml

fmt:
	uv run ruff format .
	uv run ruff check --select I --fix .

test:
	uv run pytest tests/ -x -v

tools:
	uv run python parse_mcp_tools.py

up:
	docker compose up -d

restart:
	docker compose restart agentos-api

down:
	docker compose down

validate: lint typecheck test
