from __future__ import annotations

import copy
import json
import os

TESTS = os.path.dirname(os.path.abspath(__file__))
FIXTURES = os.path.join(TESTS, "fixtures")
PIPELINE = os.path.dirname(TESTS)
DATA = os.path.join(PIPELINE, "data")


def fixture_path(name: str) -> str:
    return os.path.join(FIXTURES, name)


def read_fixture(name: str) -> bytes:
    with open(fixture_path(name), "rb") as f:
        return f.read()


def sample_bundle() -> dict:
    with open(fixture_path("sample-bundle.json"), encoding="utf-8") as f:
        return copy.deepcopy(json.load(f))
