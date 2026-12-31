"""Project metadata and constants shared across the package."""

__version__ = "0.1.0"

APP_NAME = "local-agent"
APP_TAGLINE = "Free, open-source, local-first AI coding agent"

#: Hard caps that apply to every model call. These are not configurable
#: downwards, so a model prompt cannot ask for an unlimited response.
MAX_MODEL_TOKENS = 16384
MAX_RESPONSE_CHARS = 120_000
DEFAULT_TIMEOUT_SECONDS = 120.0

#: Default model shipped with the project. It must be pulled explicitly.
DEFAULT_MODEL = "qwen2.5:3b"

#: Model recommended by the project README and documentation.
RECOMMENDED_MODEL = "qwen2.5:7b"

#: Ollama default endpoint. Override with OLLAMA_HOST or config.
DEFAULT_OLLAMA_HOST = "http://127.0.0.1:11434"

#: Tests are skipped when Ollama is not reachable.
OLLAMA_HEALTH_TIMEOUT = 3.0
