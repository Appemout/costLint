"""Project settings from the `[tool.costlint]` table in pyproject.toml.

    [tool.costlint]
    exclude = ["examples", "scripts/*.py"]   # paths not to scan
    ignore = ["CL005"]                       # rules to turn off
    enable = ["CL001"]                       # experimental rules to turn on (off by default)
    baseline = ".costlint-baseline.json"     # report only findings not in this file
    llm-calls = ["think", "client.respond"]  # your own / new SDKs' LLM calls
    flagship-models = ["gpt-7-titan"]        # expensive models CL004 should know about
    output-limit-args = ["output_budget"]    # argument names that set an output limit
    strict = true                            # low-confidence rules (CL001) also fail checks

CostLint uses the nearest pyproject.toml (from the current directory upwards) that has a
`[tool.costlint]` table, or the file given with `--config`.
"""

import fnmatch
import sys
from dataclasses import dataclass, field
from pathlib import Path

if sys.version_info >= (3, 11):
    import tomllib
else:  # pragma: no cover - exercised on Python 3.10 only
    import tomli as tomllib

RULE_IDS = ("CL001", "CL002", "CL003", "CL004", "CL005")
# Experimental rules: not run unless turned on with `enable` / --enable. CL001 was wrong in
# all 17 of its findings in blind rounds 4 to 10 and has been rebuilt; it stays off until a
# fresh blind round confirms the rebuild.
DEFAULT_OFF_RULES = frozenset({"CL001"})
KNOWN_KEYS = {
    "exclude", "ignore", "enable", "baseline", "llm-calls", "flagship-models", "output-limit-args",
    "strict",
}


class ConfigError(ValueError):
    """Invalid [tool.costlint] settings."""


@dataclass
class Config:
    root: Path = field(default_factory=Path.cwd)
    exclude: list[str] = field(default_factory=list)
    ignore: set[str] = field(default_factory=set)
    enable: set[str] = field(default_factory=set)  # experimental rules turned on
    baseline: Path | None = None  # resolved against the config's directory
    llm_calls: list[str] = field(default_factory=list)
    flagship_models: list[str] = field(default_factory=list)
    output_limit_args: list[str] = field(default_factory=list)
    strict: bool = False
    source: Path | None = None  # the pyproject.toml the settings came from

    def is_off(self, rule_id: str) -> bool:
        """True for an experimental rule that hasn't been turned on with `enable`."""
        return rule_id in DEFAULT_OFF_RULES and rule_id not in self.enable

    def is_excluded(self, path: str | Path) -> bool:
        """True if the path matches an `exclude` pattern.

        Patterns are matched against the path relative to the config's directory, using
        forward slashes. A pattern without a slash ("examples", "*_demo.py") matches any
        single path component; a pattern with one ("scripts/*.py", "src/legacy") matches
        the start of the path. Paths outside the config's directory are never excluded.
        """
        if not self.exclude:
            return False
        try:
            rel = Path(path).resolve().relative_to(self.root.resolve())
        except ValueError:
            return False
        parts = rel.parts
        prefixes = ["/".join(parts[: i + 1]) for i in range(len(parts))]
        for raw in self.exclude:
            pattern = raw.strip().strip("/")
            if not pattern:
                continue
            if "/" in pattern:
                if any(fnmatch.fnmatchcase(p, pattern) for p in prefixes):
                    return True
            elif any(fnmatch.fnmatchcase(part, pattern) for part in parts):
                return True
        return False


def scan_options(config: "Config"):
    """The scanner options a config asks for."""
    from .scanner import ScanOptions

    return ScanOptions(
        llm_calls=config.llm_calls,
        flagship_models=config.flagship_models,
        output_limit_args=config.output_limit_args,
    )


def find_pyproject(start: Path | None = None) -> Path | None:
    """The nearest pyproject.toml with a [tool.costlint] table, from start upwards."""
    directory = (start or Path.cwd()).resolve()
    for folder in (directory, *directory.parents):
        candidate = folder / "pyproject.toml"
        if candidate.is_file():
            try:
                data = _read(candidate)
            except ConfigError:
                return candidate  # report the broken file rather than skipping it
            if "costlint" in data.get("tool", {}):
                return candidate
    return None


def load_config(path: str | Path | None = None, start: Path | None = None) -> Config:
    """Settings from `path`, or from the nearest pyproject.toml; defaults if there is none."""
    source = Path(path) if path else find_pyproject(start)
    if source is None:
        return Config(root=(start or Path.cwd()).resolve())
    if not source.is_file():
        raise ConfigError(f"config file not found: {source}")
    table = _read(source).get("tool", {}).get("costlint", {})
    if not isinstance(table, dict):
        raise ConfigError(f"{source}: [tool.costlint] must be a table")

    unknown = set(table) - KNOWN_KEYS
    if unknown:
        raise ConfigError(
            f"{source}: unknown [tool.costlint] setting(s): {', '.join(sorted(unknown))} "
            f"(known: {', '.join(sorted(KNOWN_KEYS))})"
        )
    exclude = _string_list(table, "exclude", source)
    ignore = {r.upper() for r in _string_list(table, "ignore", source)}
    bad = ignore - set(RULE_IDS)
    if bad:
        raise ConfigError(f"{source}: unknown rule(s) in ignore: {', '.join(sorted(bad))}")
    enable = {r.upper() for r in _string_list(table, "enable", source)}
    bad = enable - set(RULE_IDS)
    if bad:
        raise ConfigError(f"{source}: unknown rule(s) in enable: {', '.join(sorted(bad))}")
    baseline = table.get("baseline")
    if baseline is not None and (not isinstance(baseline, str) or not baseline.strip()):
        raise ConfigError(f"{source}: [tool.costlint] baseline must be a file path")
    root = source.resolve().parent
    return Config(
        root=root, exclude=exclude, ignore=ignore, enable=enable, source=source,
        baseline=root / baseline if baseline else None,
        llm_calls=_string_list(table, "llm-calls", source),
        flagship_models=_string_list(table, "flagship-models", source),
        output_limit_args=_string_list(table, "output-limit-args", source),
        strict=_bool(table, "strict", source),
    )


def parse_rule_list(value: str) -> set[str]:
    """`CL003,cl005` -> {"CL003", "CL005"}; raises ConfigError for unknown rules."""
    rules = {r.strip().upper() for r in value.split(",") if r.strip()}
    bad = rules - set(RULE_IDS)
    if bad:
        raise ConfigError(f"unknown rule(s): {', '.join(sorted(bad))} (known: {', '.join(RULE_IDS)})")
    return rules


def _read(path: Path) -> dict:
    try:
        with open(path, "rb") as f:
            return tomllib.load(f)
    except (OSError, tomllib.TOMLDecodeError) as e:
        raise ConfigError(f"can't read {path}: {e}") from e


def _bool(table: dict, key: str, source: Path) -> bool:
    value = table.get(key, False)
    if not isinstance(value, bool):
        raise ConfigError(f"{source}: [tool.costlint] {key} must be true or false")
    return value


def _string_list(table: dict, key: str, source: Path) -> list[str]:
    value = table.get(key, [])
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        raise ConfigError(f"{source}: [tool.costlint] {key} must be a list of strings")
    return value
