"""Optional settings. Process environment takes precedence over the project .env."""

import os
import re
from pathlib import Path
from tempfile import NamedTemporaryFile

from dotenv import dotenv_values
from pydantic import BaseModel, ConfigDict, Field, SecretStr

from cleaner.profiling import DEFAULT_PLACEHOLDERS

_ENV_PATH = Path(__file__).resolve().parents[1] / ".env"
_ENV_KEY_RE = re.compile(r"^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=")
_VALID_KEY_RE = re.compile(r"^[A-Z][A-Z0-9_]{0,63}$")


class Settings(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", hide_input_in_errors=True)

    api_key: SecretStr = SecretStr("")
    model: str = Field(default="", repr=False, max_length=256)
    provider: str = "NVIDIA"
    base_url: str = Field(default="", repr=False, max_length=512)
    timeout: int = Field(default=15, ge=2, le=90)
    retries: int = Field(default=1, ge=0, le=2)
    placeholders: tuple[str, ...] = DEFAULT_PLACEHOLDERS

    @property
    def configured(self) -> bool:
        return bool(
            (self.api_key.get_secret_value() or self.provider in {"OLLAMA", "LM_STUDIO"})
            and self.model
            and (
                not self.api_key.get_secret_value()
                or self.api_key.get_secret_value() not in self.model
            )
        )


def _read_dotenv() -> dict[str, str | None]:
    try:
        return (
            dotenv_values(_ENV_PATH, interpolate=False, encoding="utf-8-sig")
            if _ENV_PATH.is_file()
            else {}
        )
    except (OSError, UnicodeError):
        # An unreadable optional file must not prevent local work.
        return {}


def _format_env_value(value: str) -> str:
    if any(ch in value for ch in ("\n", "\r", "\x00")):
        raise ValueError("Environment values cannot contain control characters.")
    if value and re.fullmatch(r"[A-Za-z0-9_./:@+-]+", value):
        return value
    escaped = value.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'


def update_env(updates: dict[str, str | None]) -> None:
    """Update or remove only the specified keys in the project .env file."""
    for key in updates:
        if not _VALID_KEY_RE.fullmatch(key):
            raise ValueError("Invalid environment key name.")
    existing_lines: list[str] = []
    if _ENV_PATH.is_file():
        existing_lines = _ENV_PATH.read_text(encoding="utf-8-sig").splitlines(keepends=False)
    remaining = dict(updates)
    output: list[str] = []
    for line in existing_lines:
        match = _ENV_KEY_RE.match(line)
        if match and match.group(1) in updates:
            name = match.group(1)
            val = remaining.pop(name, None)
            if val is not None:
                output.append(f"{name}={_format_env_value(val)}")
            continue
        output.append(line)
    for name, val in remaining.items():
        if val is not None:
            output.append(f"{name}={_format_env_value(val)}")
    text = "\n".join(output) + ("\n" if output else "")
    with NamedTemporaryFile(
        "w", encoding="utf-8", newline="\n", dir=_ENV_PATH.parent, prefix=".env.", delete=False
    ) as tmp:
        tmp.write(text)
        tmp_path = Path(tmp.name)
    try:
        os.replace(tmp_path, _ENV_PATH)
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise
    for name, val in updates.items():
        if val is None:
            os.environ.pop(name, None)
        else:
            os.environ[name] = val


def env_provider_keys(provider: str) -> set[str]:
    """Return keys currently saved in .env for the given provider."""
    values = _read_dotenv()
    prefix = provider + "_"
    found = {
        k for k in (prefix + "API_KEY", prefix + "MODEL", prefix + "BASE_URL") if values.get(k)
    }
    if values.get("AI_PROVIDER") == provider:
        found.add("AI_PROVIDER")
    return found


def read_saved_provider() -> str:
    """Return the explicitly persisted default provider name, or empty string."""
    values = _read_dotenv()
    if os.environ.get("AI_PROVIDER"):
        return os.environ["AI_PROVIDER"].strip().upper()
    return (values.get("AI_PROVIDER") or "").strip().upper()


def read_settings(provider: str = "NVIDIA") -> Settings:
    values = _read_dotenv()

    def setting(name: str) -> str:
        return os.environ.get(name, values.get(name) or "").strip()

    markers = DEFAULT_PLACEHOLDERS
    if "MISSING_PLACEHOLDERS" in os.environ or "MISSING_PLACEHOLDERS" in values:
        markers = tuple(setting("MISSING_PLACEHOLDERS").split(","))
    try:
        return Settings(
            provider=provider,
            api_key=SecretStr(setting(provider + "_API_KEY")),
            model=setting(provider + "_MODEL"),
            base_url=setting(provider + "_BASE_URL"),
            timeout=int(setting("AI_TIMEOUT") or "15"),
            retries=int(setting("AI_RETRIES") or "1"),
            placeholders=markers,
        )
    except ValueError:
        return Settings(provider=provider, placeholders=markers)
