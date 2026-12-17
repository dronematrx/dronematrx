"""OpenAPI 3.1 (what FastAPI generates) -> OpenAPI 3.0.3 (what we publish).

Only the differences that occur in our schema are handled. ``leftovers`` lists any
3.1 construct that remains, and a test keeps that list empty."""
from __future__ import annotations

import copy
from typing import Any

_LITERAL = ("example", "default", "enum", "required")


def _schema(node: Any) -> Any:
    if isinstance(node, list):
        return [_schema(x) for x in node]
    if not isinstance(node, dict):
        return node
    n = {k: v if k in _LITERAL else {p: _schema(s) for p, s in v.items()} if k == "properties" else _schema(v) for k, v in node.items()}
    for comb in ("anyOf", "oneOf"):
        if comb in n and {"type": "null"} in n[comb]:
            rest = [s for s in n.pop(comb) if s != {"type": "null"}]
            n = {**(({"allOf": rest} if "$ref" in rest[0] else rest[0]) if len(rest) == 1 else {comb: rest}), **n, "nullable": True}
    if "const" in n:
        n["enum"] = [n.pop("const")]
    if isinstance(n.get("examples"), list):
        examples = n.pop("examples")
        n.setdefault("example", examples[0])
    for lim, bound in (("exclusiveMinimum", "minimum"), ("exclusiveMaximum", "maximum")):
        if lim in n and not isinstance(n[lim], bool):
            n[bound], n[lim] = n[lim], True
    if "$ref" in n and len(n) > 1:  # siblings of $ref are ignored in 3.0
        n["allOf"] = [{"$ref": n.pop("$ref")}]
    if "default" in n and n["default"] is None:
        del n["default"]
    return n


def convert(doc: dict) -> dict:
    d = copy.deepcopy(doc)
    d["openapi"] = "3.0.3"
    d["components"]["schemas"] = {k: _schema(v) for k, v in d["components"]["schemas"].items()}
    for path in d["paths"].values():
        for op in path.values():
            for prm in op.get("parameters", []):
                prm["schema"] = _schema(prm["schema"])
            for part in [op.get("requestBody", {}), *op.get("responses", {}).values()]:
                for media in part.get("content", {}).values():
                    if "schema" in media:
                        media["schema"] = _schema(media["schema"])
    return d


def leftovers(node: Any, path: str = "") -> list[str]:
    out: list[str] = []
    if isinstance(node, dict):
        if not path.endswith("/properties"):
            out += [f"{path}/{k}" for k in ("const", "prefixItems", "$defs", "patternProperties", "contentMediaType", "examples") if k in node]
            if node.get("type") == "null" or isinstance(node.get("type"), list):
                out.append(f"{path}/type")
        for k, v in node.items():
            out += leftovers(v, f"{path}/{k}")
    elif isinstance(node, list):
        for i, v in enumerate(node):
            out += leftovers(v, f"{path}/{i}")
    return out
