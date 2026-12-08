"""YAML configuration: schema, loading and validation.

Everything a source may do is declared here, so ``validate-config`` can reject a
bad file before any request is made.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Annotated, Any, Literal
from urllib.parse import urlsplit

import yaml
from pydantic import (
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    ValidationError,
    field_validator,
    model_validator,
)

from yolab_web_watch import __version__, zh

PROJECT_URL = "https://github.com/Yakitori197/yolab-web-watch"
MIN_INTERVAL_S = 60

_DURATION_RE = re.compile(r"^\s*(\d+)\s*([smhd]?)\s*$")
_UNITS = {"": 1, "s": 1, "m": 60, "h": 3600, "d": 86400}
_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
_ENV_RE = re.compile(r"^[A-Z][A-Z0-9_]{0,63}$")


class ConfigError(Exception):
    """The configuration file is missing, unreadable or invalid."""


def parse_duration(value: Any) -> int:
    """Turn ``90``, ``"90s"``, ``"30m"``, ``"1h"`` or ``"1d"`` into seconds."""
    if isinstance(value, bool):
        raise ValueError("時間長度必須是秒數，或像 '30m' 這樣的文字")
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        match = _DURATION_RE.match(value)
        if match:
            return int(match.group(1)) * _UNITS[match.group(2)]
    raise ValueError(f"無效的時間長度 {value!r}；請寫成 90、'30m'、'1h' 或 '1d'")


Duration = Annotated[int, BeforeValidator(parse_duration)]


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class FieldSpec(_Model):
    selector: str = Field(min_length=1)
    attr: str | None = None
    type: Literal["str", "int", "decimal", "bool"] = "str"
    required: bool = False
    label: str | None = None


class HostLimits(_Model):
    rate_per_s: float = Field(default=0.5, gt=0, le=5)
    max_concurrency: int = Field(default=2, ge=1, le=8)


class Defaults(_Model):
    respect_robots: bool = True
    timeout_s: float = Field(default=15, gt=0, le=120)
    retries: int = Field(default=3, ge=0, le=10)
    backoff_base_s: float = Field(default=1.0, ge=0, le=60)
    max_retry_after_s: float = Field(default=120, ge=0, le=3600)
    max_pages: int = Field(default=5, ge=1, le=50)
    max_bytes: int = Field(default=5_000_000, ge=10_000, le=50_000_000)
    per_host: HostLimits = HostLimits()


class UserAgentSpec(_Model):
    product: str = Field(default="yolab-web-watch", pattern=r"^[A-Za-z0-9._-]{1,40}$")
    contact_url: str = PROJECT_URL

    @field_validator("contact_url")
    @classmethod
    def _contact_is_url(cls, value: str) -> str:
        # A URL to the project, never an e-mail address or a person's name:
        # the User-Agent must identify the tool, not the operator.
        parts = urlsplit(value)
        if parts.scheme not in ("http", "https") or not parts.netloc or "@" in value:
            raise ValueError("contact_url 必須是 http(s) 網址，不能含帳號或 e-mail")
        return value

    def header(self) -> str:
        return f"{self.product}/{__version__} (+{self.contact_url})"


class NetworkSpec(_Model):
    # Loopback only (127.0.0.0/8, ::1). Private, link-local and other internal
    # ranges cannot be opened from a config file at all.
    allow_loopback: bool = False


class StorageSpec(_Model):
    path: str = ".yww/state.db"
    keep_snapshots: int = Field(default=30, ge=2, le=10_000)


class DiscordSpec(_Model):
    enabled: bool = False
    webhook_env: str = "YWW_DISCORD_WEBHOOK"

    @field_validator("webhook_env")
    @classmethod
    def _check_env(cls, value: str) -> str:
        return _env_name(value)


class LineSpec(_Model):
    enabled: bool = False
    token_env: str = "YWW_LINE_TOKEN"  # noqa: S105 - a variable name, not a secret
    to_env: str = "YWW_LINE_TO"

    @field_validator("token_env", "to_env")
    @classmethod
    def _check_env(cls, value: str) -> str:
        return _env_name(value)


class NotifySpec(_Model):
    on_first_run: bool = False
    max_items: int = Field(default=20, ge=1, le=200)
    discord: DiscordSpec = DiscordSpec()
    line: LineSpec = LineSpec()


def _env_name(value: str) -> str:
    if not _ENV_RE.match(value):
        raise ValueError("請填環境變數的「名稱」（例如 YWW_LINE_TOKEN），不要把憑證本身寫進設定檔")
    return value


class SourceSpec(_Model):
    name: str
    url: str
    interval: Duration = 3600
    items: str = Field(min_length=1)
    key: list[str] = Field(min_length=1)
    fields: dict[str, FieldSpec] = Field(min_length=1)
    title_field: str | None = None
    next_page: str | None = None
    max_pages: int | None = Field(default=None, ge=1, le=50)
    encoding: str = "auto"
    ignore_fields: list[str] = []
    allow_empty: bool = False
    respect_robots: bool | None = None
    notify: bool = True

    @field_validator("name")
    @classmethod
    def _name(cls, value: str) -> str:
        if not _NAME_RE.match(value):
            raise ValueError("名稱只能用 a-z、0-9、'-'、'_'，1 到 64 字，且以英數字開頭")
        return value

    @field_validator("url")
    @classmethod
    def _url(cls, value: str) -> str:
        parts = urlsplit(value)
        if parts.scheme not in ("http", "https"):
            raise ValueError("只支援 http:// 與 https:// 網址")
        if not parts.hostname:
            raise ValueError("網址缺少主機名稱")
        if parts.username or parts.password:
            raise ValueError("網址不能包含帳號密碼")
        return value

    @field_validator("interval")
    @classmethod
    def _interval(cls, value: int) -> int:
        if value < MIN_INTERVAL_S:
            raise ValueError(f"排程間隔至少要 {MIN_INTERVAL_S} 秒")
        return value

    @field_validator("encoding")
    @classmethod
    def _encoding(cls, value: str) -> str:
        if value == "auto":
            return value
        import codecs

        try:
            codecs.lookup(value)
        except LookupError as exc:
            raise ValueError(f"不認得的編碼 {value!r}") from exc
        return value

    @model_validator(mode="after")
    def _references(self) -> SourceSpec:
        names = set(self.fields)
        for label, wanted in (
            ("key", self.key),
            ("ignore_fields", self.ignore_fields),
            ("title_field", [self.title_field] if self.title_field else []),
        ):
            unknown = [f for f in wanted if f not in names]
            if unknown:
                raise ValueError(f"{label} 指向未定義的欄位：{'、'.join(unknown)}")
        overlap = set(self.key) & set(self.ignore_fields)
        if overlap:
            raise ValueError(f"主鍵欄位不能列入 ignore_fields：{'、'.join(sorted(overlap))}")
        return self


class Config(_Model):
    version: Literal[1] = 1
    user_agent: UserAgentSpec = UserAgentSpec()
    defaults: Defaults = Defaults()
    hosts: dict[str, HostLimits] = {}
    network: NetworkSpec = NetworkSpec()
    storage: StorageSpec = StorageSpec()
    notify: NotifySpec = NotifySpec()
    sources: list[SourceSpec] = Field(min_length=1)

    @model_validator(mode="after")
    def _unique_names(self) -> Config:
        seen: set[str] = set()
        for source in self.sources:
            if source.name in seen:
                raise ValueError(f"來源名稱重複：{source.name}")
            seen.add(source.name)
        return self

    def limits_for(self, host: str) -> HostLimits:
        return self.hosts.get(host.lower(), self.defaults.per_host)

    def respects_robots(self, source: SourceSpec) -> bool:
        if source.respect_robots is not None:
            return source.respect_robots
        return self.defaults.respect_robots

    def max_pages(self, source: SourceSpec) -> int:
        return source.max_pages or self.defaults.max_pages

    def source(self, name: str) -> SourceSpec:
        for source in self.sources:
            if source.name == name:
                return source
        raise ConfigError(f"設定檔中沒有名為 {name} 的來源")


class LoadedConfig(BaseModel):
    model_config = ConfigDict(frozen=True)

    config: Config
    path: Path

    @property
    def db_path(self) -> Path:
        db = Path(self.config.storage.path)
        return db if db.is_absolute() else self.path.parent / db


def load_config(path: str | Path) -> LoadedConfig:
    """Read and validate a YAML config. Relative paths resolve next to the file."""
    file = Path(path)
    try:
        # Always UTF-8: Windows' default (cp950) would mangle Chinese labels.
        text = file.read_text(encoding="utf-8")
    except FileNotFoundError as exc:
        raise ConfigError(f"找不到設定檔：{file}") from exc
    except UnicodeDecodeError as exc:
        raise ConfigError(f"無法讀取設定檔 {file}：檔案必須是 UTF-8 編碼") from exc
    except OSError as exc:
        raise ConfigError(f"無法讀取設定檔 {file}：{exc.strerror or exc}") from exc
    try:
        raw = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        mark = getattr(exc, "problem_mark", None)
        where = f"（第 {mark.line + 1} 行第 {mark.column + 1} 欄附近）" if mark else ""
        raise ConfigError(f"{file} 的 YAML 格式錯誤{where}") from exc
    if not isinstance(raw, dict):
        raise ConfigError(f"{file}：最外層必須是對應表（key: value）")
    try:
        config = Config.model_validate(raw)
    except ValidationError as exc:
        raise ConfigError(_format_errors(file, exc)) from None
    return LoadedConfig(config=config, path=file.resolve())


def _format_errors(file: Path, exc: ValidationError) -> str:
    lines = [f"{file}：發現 {exc.error_count()} 個問題"]
    for err in exc.errors():
        where = ".".join(str(p) for p in err["loc"]) or "（最外層）"
        lines.append(f"  - {where}：{zh.pydantic_message(err)}")
    return "\n".join(lines)


def config_warnings(loaded: LoadedConfig) -> list[str]:
    """Non-fatal issues worth showing the operator."""
    cfg = loaded.config
    warnings: list[str] = []
    if not cfg.defaults.respect_robots:
        warnings.append("defaults.respect_robots 為 false：所有來源都會忽略 robots.txt")
    for source in cfg.sources:
        if source.respect_robots is False:
            warnings.append(f"來源 {source.name} 設定忽略 robots.txt")
    if cfg.network.allow_loopback:
        warnings.append("network.allow_loopback 為 true：只應用於示範與測試")
    return warnings
