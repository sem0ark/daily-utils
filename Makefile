FRONTEND_DIR := frontend
BACKEND_DIR := backend
API_PROCESSORS ?= ocr pdf-to-png-archive encode-pdf audioreader audioreader-tts
# Audioreader: kokoro needs the `tts` uv group; mlx and hybrid ingest run the OCR model (`mlx` group).
TTS_PROVIDER ?= kokoro
INGEST_MODE ?= hybrid
SMOKE_TTS ?= fake
API_UV_GROUP :=
ifneq (,$(findstring ocr,$(API_PROCESSORS)))
API_UV_GROUP := --group mlx
endif
ifneq (,$(findstring audioreader,$(API_PROCESSORS)))
ifneq (,$(filter mlx hybrid,$(INGEST_MODE)))
API_UV_GROUP := --group mlx
endif
ifeq ($(TTS_PROVIDER),kokoro)
API_UV_GROUP += --group tts
endif
endif
# Loads .env (if present) into the recipe shell without echoing it.
LOAD_ENV = set -a; [ -f .env ] && . ./.env; set +a;
UV_RUN = uv run --project $(BACKEND_DIR) $(API_UV_GROUP)

.PHONY: preflight llm-check full-dev eval smoke front-install front-dev frontend-dev front-build front-format api-format format test api-dev api-install

front-install:
	cd $(FRONTEND_DIR) && pnpm install --frozen-lockfile

front-dev:
	cd $(FRONTEND_DIR) && pnpm run dev

frontend-dev: front-dev

front-build:
	cd $(FRONTEND_DIR) && pnpm run build

front-format:
	cd $(FRONTEND_DIR) && pnpm run lint

api-format:
	cd $(BACKEND_DIR) && \
		uv run --with ruff ruff check --fix .; \
		uv run --with ruff ruff check --select I --fix .; \
		uv run --with ruff ruff format .

format: front-format api-format

test:
	cd $(FRONTEND_DIR) && pnpm run test-ci
	cd $(BACKEND_DIR) && PYTHONPATH=.. uv run --group dev pytest

api-install:
	cd $(BACKEND_DIR) && uv sync

# Config and dependency check for the audioreader. Missing LLM config only warns. LIVE=1 also calls the LLM models endpoint.
preflight:
	@$(LOAD_ENV) PYTHONPATH=. TTS_PROVIDER=$(TTS_PROVIDER) INGEST_MODE=$(INGEST_MODE) $(UV_RUN) python scripts/preflight.py $(if $(LIVE),--live,) $(if $(REQUIRE_LLM),--require-llm,)

# Strict LLM check: fails unless .env is complete and the model answers.
llm-check:
	@$(MAKE) --no-print-directory preflight LIVE=1 REQUIRE_LLM=1

api-dev: preflight
	@$(LOAD_ENV) cd $(BACKEND_DIR) && \
		PYTHONPATH=.. TTS_PROVIDER=$(TTS_PROVIDER) INGEST_MODE=$(INGEST_MODE) \
		uv run $(API_UV_GROUP) python -m backend.main $(API_PROCESSORS)

# API and frontend together (Ctrl-C stops both).
full-dev:
	$(MAKE) -j2 api-dev front-dev

# Audioreader formula-speaker eval against the LLM (needs .env). Extra flags: make eval EVAL_ARGS="--split holdout".
eval: llm-check
	@$(LOAD_ENV) PYTHONPATH=. uv run --project $(BACKEND_DIR) python -m backend.audioreader.eval $(EVAL_ARGS)

# Audioreader end-to-end smoke (starts its own API on port 8891). `make smoke SMOKE_TTS=kokoro` for the real model.
smoke:
	TTS_PROVIDER=$(SMOKE_TTS) PYTHONPATH=. uv run --project $(BACKEND_DIR) $(if $(filter kokoro,$(SMOKE_TTS)),--group tts,) python scripts/smoke.py
