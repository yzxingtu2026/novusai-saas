#!/usr/bin/env python3
"""Build an offline image transfer plan from independently verified observations."""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any


_DIGEST_RE = re.compile(r"^sha256:[0-9a-f]{64}$")
_ROLE_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}")
_HOST = r"[a-z0-9]+(?:-+[a-z0-9]+)*"
_REPO = r"[a-z0-9]+(?:(?:[._]|__|-+)[a-z0-9]+)*"
_IMAGE_REF_RE = re.compile(
    rf"{_HOST}(?:\.{_HOST})*(?::[0-9]{{1,5}})?(?:/{_REPO})+@sha256:[0-9a-f]{{64}}"
)


class PlanInputError(ValueError):
    """Input cannot safely produce a plan; messages intentionally omit values."""


def _object(value: Any) -> bool:
    return isinstance(value, dict)


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise PlanInputError
    return obj


def _digest(value: Any) -> bool:
    return isinstance(value, str) and _DIGEST_RE.fullmatch(value) is not None


def _size(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def _validate_layers(value: Any) -> list[dict[str, Any]]:
    if not isinstance(value, list):
        raise PlanInputError
    result: list[dict[str, Any]] = []
    for layer in value:
        if not _object(layer) or not _digest(layer.get("digest")) or not _size(layer.get("size")):
            raise PlanInputError
        result.append({"digest": layer["digest"], "size": layer["size"]})
    return result


def build_plan(data: Any) -> dict[str, Any]:
    """Return the minimal offline plan or raise PlanInputError for unsafe input."""
    if not _object(data) or not isinstance(data.get("targets"), list):
        raise PlanInputError
    targets = data["targets"]
    observations = data.get("observations")
    if not targets or not _object(observations):
        raise PlanInputError

    roles: set[str] = set()
    target_by_role: dict[str, dict[str, Any]] = {}
    images: dict[str, dict[str, Any]] = {}
    sizes_by_digest: dict[str, int] = {}
    for target in targets:
        if not _object(target):
            raise PlanInputError
        role, ref, config = target.get("role"), target.get("ref"), target.get("config")
        if not isinstance(role, str) or not _ROLE_RE.fullmatch(role) or role in roles:
            raise PlanInputError
        if not isinstance(ref, str) or not _IMAGE_REF_RE.fullmatch(ref) or not _digest(config):
            raise PlanInputError
        layers = _validate_layers(target.get("layers"))
        roles.add(role)
        target_by_role[role] = {"ref": ref, "config": config, "layers": layers}
        if images.setdefault(ref, target_by_role[role]) != target_by_role[role]:
            raise PlanInputError
        for layer in layers:
            previous = sizes_by_digest.setdefault(layer["digest"], layer["size"])
            if previous != layer["size"]:
                raise PlanInputError

    if set(observations) != roles:
        raise PlanInputError
    ready_roles: list[str] = []
    missing_roles: list[str] = []
    statuses: dict[str, str] = {}
    for role, target in target_by_role.items():
        observation = observations[role]
        if not _object(observation):
            raise PlanInputError
        status = observation.get("status")
        if statuses.setdefault(target["ref"], status) != status:
            raise PlanInputError
        if status == "missing":
            if set(observation) != {"status"}:
                raise PlanInputError
            missing_roles.append(role)
        elif status == "present":
            if not isinstance(observation.get("ref"), str) or not _IMAGE_REF_RE.fullmatch(observation["ref"]):
                raise PlanInputError
            if not _digest(observation.get("config")):
                raise PlanInputError
            layers = _validate_layers(observation.get("layers"))
            if (observation["ref"] != target["ref"] or observation["config"] != target["config"]
                    or layers != target["layers"]):
                raise PlanInputError
            ready_roles.append(role)
        else:
            raise PlanInputError

    verified = data.get("verified_blobs", [])
    if not isinstance(verified, list):
        raise PlanInputError
    verified_digests: set[str] = set()
    for blob in verified:
        if not _object(blob) or not _digest(blob.get("digest")) or not _size(blob.get("size")):
            raise PlanInputError
        digest, size = blob["digest"], blob["size"]
        if digest in verified_digests:
            raise PlanInputError
        verified_digests.add(digest)
        previous = sizes_by_digest.setdefault(digest, size)
        if previous != size:
            raise PlanInputError

    transfer_by_digest: dict[str, dict[str, Any]] = {}
    for role in missing_roles:
        for layer in target_by_role[role]["layers"]:
            digest = layer["digest"]
            if digest not in verified_digests:
                transfer_by_digest.setdefault(digest, layer)
    transfer_layers = list(transfer_by_digest.values())
    return {
        "ready_roles": ready_roles,
        "missing_roles": missing_roles,
        "transfer_layers": transfer_layers,
        "transfer_bytes": sum(layer["size"] for layer in transfer_layers),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", required=True, type=Path, help="JSON input file")
    args = parser.parse_args(argv)
    try:
        with args.input.open("r", encoding="utf-8") as stream:
            data = json.load(stream, object_pairs_hook=_unique_object)
        plan = build_plan(data)
        output = json.dumps(plan, separators=(",", ":"))
    except (OSError, ValueError, RecursionError):
        print("无法生成镜像计划：输入不可用或观测未通过校验。", file=sys.stderr)
        return 2
    print(output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
