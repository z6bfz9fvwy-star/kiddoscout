"""Minimal JSON-Schema subset validator + business-rule checks for the bundle.

Supported keywords: type, required, properties, additionalProperties:false, enum,
pattern, minimum/maximum, minLength, minItems, items, local ``$ref``.
Errors are returned as ``"<json path>: <message>"`` strings.
"""
from __future__ import annotations

import json
import os
import re
from typing import Any, Dict, List

SCHEMA_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "schema", "bundle.schema.json")

_TYPES = {
    "object": lambda v: isinstance(v, dict),
    "array": lambda v: isinstance(v, list),
    "string": lambda v: isinstance(v, str),
    "integer": lambda v: isinstance(v, int) and not isinstance(v, bool),
    "number": lambda v: isinstance(v, (int, float)) and not isinstance(v, bool),
    "boolean": lambda v: isinstance(v, bool),
    "null": lambda v: v is None,
}


def load_schema(path: str = SCHEMA_PATH) -> Dict[str, Any]:
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def _resolve(ref: str, root: Dict[str, Any]) -> Dict[str, Any]:
    if not ref.startswith("#/"):
        raise ValueError("only local $ref supported: " + ref)
    node: Any = root
    for part in ref[2:].split("/"):
        node = node[part]
    return node


def _validate(inst: Any, sch: Dict[str, Any], root: Dict[str, Any], path: str, errors: List[str]) -> None:
    if "$ref" in sch:
        _validate(inst, _resolve(sch["$ref"], root), root, path, errors)
        return
    t = sch.get("type")
    if t is not None:
        types = t if isinstance(t, list) else [t]
        if not any(_TYPES[x](inst) for x in types):
            errors.append(f"{path}: expected {t}, got {type(inst).__name__}")
            return
    if "enum" in sch and inst not in sch["enum"]:
        errors.append(f"{path}: {inst!r} not in {sch['enum']}")
    if isinstance(inst, str):
        if "minLength" in sch and len(inst) < sch["minLength"]:
            errors.append(f"{path}: shorter than {sch['minLength']}")
        if "pattern" in sch and not re.search(sch["pattern"], inst):
            errors.append(f"{path}: {inst!r} does not match {sch['pattern']}")
    if _TYPES["number"](inst):
        if "minimum" in sch and inst < sch["minimum"]:
            errors.append(f"{path}: {inst} < minimum {sch['minimum']}")
        if "maximum" in sch and inst > sch["maximum"]:
            errors.append(f"{path}: {inst} > maximum {sch['maximum']}")
    if isinstance(inst, list):
        if "minItems" in sch and len(inst) < sch["minItems"]:
            errors.append(f"{path}: fewer than {sch['minItems']} items")
        if "items" in sch:
            for i, item in enumerate(inst):
                _validate(item, sch["items"], root, f"{path}[{i}]", errors)
    if isinstance(inst, dict):
        props = sch.get("properties", {})
        for key in sch.get("required", []):
            if key not in inst:
                errors.append(f"{path}: missing required '{key}'")
        for key, val in inst.items():
            if key in props:
                _validate(val, props[key], root, f"{path}.{key}", errors)
            elif sch.get("additionalProperties") is False:
                errors.append(f"{path}: unexpected property '{key}'")


def validate(instance: Any, schema: Dict[str, Any] | None = None) -> List[str]:
    schema = schema or load_schema()
    errors: List[str] = []
    _validate(instance, schema, schema, "$", errors)
    return errors


def business_errors(bundle: Dict[str, Any]) -> List[str]:
    """Cross-field rules the schema cannot express."""
    errors: List[str] = []
    region = bundle.get("region") or {}
    city_ids, area_ids = set(), set()
    for area in region.get("areas", []):
        area_ids.add(area.get("id"))
        for c in area.get("cities", []):
            city_ids.add(c.get("id"))
    place_ids = set()
    seen = set()

    def check_price(p: Any, path: str) -> None:
        if isinstance(p, dict) and "minUSD" in p and "maxUSD" in p and p["minUSD"] > p["maxUSD"]:
            errors.append(f"{path}: minUSD > maxUSD")

    def check_ages(a: Any, path: str) -> None:
        if isinstance(a, dict) and "minMonths" in a and "maxMonths" in a and a["minMonths"] > a["maxMonths"]:
            errors.append(f"{path}: minMonths > maxMonths")

    for i, p in enumerate(bundle.get("places", [])):
        path = f"$.places[{i}]"
        pid = p.get("id")
        if pid in seen:
            errors.append(f"{path}.id: duplicate id {pid!r}")
        seen.add(pid)
        place_ids.add(pid)
        if p.get("cityId") not in city_ids:
            errors.append(f"{path}.cityId: unknown city {p.get('cityId')!r}")
        if p.get("areaId") not in area_ids:
            errors.append(f"{path}.areaId: unknown area {p.get('areaId')!r}")
        check_price(p.get("price"), f"{path}.price")
        check_ages(p.get("ages"), f"{path}.ages")
    for i, e in enumerate(bundle.get("events", [])):
        path = f"$.events[{i}]"
        eid = e.get("id")
        if eid in seen:
            errors.append(f"{path}.id: duplicate id {eid!r}")
        seen.add(eid)
        v = e.get("venue") or {}
        if "placeId" in v and v["placeId"] not in place_ids:
            errors.append(f"{path}.venue.placeId: unknown place {v['placeId']!r}")
        if "cityId" in v and v["cityId"] not in city_ids:
            errors.append(f"{path}.venue.cityId: unknown city {v['cityId']!r}")
        if "areaId" in v and v["areaId"] not in area_ids:
            errors.append(f"{path}.venue.areaId: unknown area {v['areaId']!r}")
        check_price(e.get("price"), f"{path}.price")
        check_ages(e.get("ages"), f"{path}.ages")
        if "end" in e and e["end"] < e["start"] and e["end"][:10] < e["start"][:10]:
            errors.append(f"{path}.end: before start")
    src_ids = set()
    for i, s in enumerate(bundle.get("sources", [])):
        if s.get("id") in src_ids:
            errors.append(f"$.sources[{i}].id: duplicate id {s.get('id')!r}")
        src_ids.add(s.get("id"))
    return errors


def check_bundle(bundle: Dict[str, Any], schema: Dict[str, Any] | None = None) -> List[str]:
    errors = validate(bundle, schema)
    if not errors:
        errors = business_errors(bundle)
    return errors
