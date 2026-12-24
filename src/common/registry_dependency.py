"""Shared dependency field rules. Source descriptions never trigger filesystem access."""

from posixpath import normpath


def dependency_error(dep):
    kind = dep.get("kind")
    if kind not in ("asset", "config", "external", "runtime"):
        return "unsupported dependency kind"
    local = kind in ("asset", "config")
    required, forbidden = ("path", "source") if local else ("source", "path")
    value = dep.get(required)
    if forbidden in dep or not isinstance(value, str) or not value.strip():
        return f"{kind} requires {required} and forbids {forbidden}"
    if not local:
        # Normalize lexical aliases only. External holdings remain a declaration.
        path = normpath(value.strip().replace("\\", "/"))
        if path.lstrip("/").startswith(("data/", "config/", ".agents/", "scripts/")):
            return "local paths must be declared as asset or config dependencies"
    return None
