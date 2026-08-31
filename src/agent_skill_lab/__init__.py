"""Agent Skill Lab - reproducible A/B testing for Agent Skills."""

from importlib.metadata import PackageNotFoundError, version

try:
    # Single source of truth is pyproject.toml; never let a hardcoded string
    # here drift from the published version (it recorded 0.1.0 into run
    # metadata for three releases before this was fixed).
    __version__ = version("agent-skill-lab")
except PackageNotFoundError:
    __version__ = "0.0.0+local"
