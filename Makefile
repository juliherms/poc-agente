install:
	uv sync --all-extras

run:
	uv run uvicorn card_agent.principal:app --reload --port 8000

test:
	uv run pytest --cov=card_agent --cov-fail-under=80

lint:
	uv run ruff check . && uv run mypy src
