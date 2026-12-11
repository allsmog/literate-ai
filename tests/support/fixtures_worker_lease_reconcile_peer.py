"""Multi-worker local child-process provider peer for lease reconciliation controls."""

from __future__ import annotations

import hashlib
import json
import sys
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path


def identity(value: object) -> str:
    content = json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    ).encode()
    return "sha256:" + hashlib.sha256(content).hexdigest()


def _mode_for(root: Path, worker_id: str) -> str:
    per_worker = root / "modes" / f"{worker_id}.txt"
    if per_worker.exists():
        return per_worker.read_text(encoding="utf-8").strip()
    fallback = root / "mode"
    if fallback.exists():
        return fallback.read_text(encoding="utf-8").strip()
    return "ok"


def _record_release(root: Path, worker_id: str, req_identity: str) -> None:
    marker = root / "released.json"
    data = json.loads(marker.read_text(encoding="utf-8")) if marker.exists() else {}
    keys = data.setdefault(worker_id, [])
    if req_identity not in keys:
        keys.append(req_identity)
        marker.write_text(json.dumps(data, sort_keys=True), encoding="utf-8")


def main() -> None:
    if sys.argv[-1] in ("--help", "help"):
        print("reconcile fixture help")
        return
    root = Path(sys.argv[1])
    op_kind = sys.argv[-1]
    request = json.load(sys.stdin)
    worker_id = request["worker_id"]
    mode = _mode_for(root, worker_id)
    with (root / "calls").open("a", encoding="utf-8") as log:
        log.write(json.dumps([op_kind, request]) + "\n")

    allocations = root / "allocations"
    allocations.mkdir(parents=True, exist_ok=True)
    alloc_path = allocations / f"{worker_id}.json"

    if op_kind == "allocate":
        worker = json.loads((root / "worker.json").read_text(encoding="utf-8"))
        worker.update(
            worker_id=worker_id,
            requirements=request["requirements"],
            target_profile=request["target_profile"],
        )
        response = {
            "schema": "urn:literate-ai:schema:v1:worker-provision-response",
            "request_identity": identity(request),
            "worker": worker,
            "lease_id": f"lease-{worker_id}",
        }
        alloc_path.write_text(json.dumps(response), encoding="utf-8")
        if mode == "lost-allocation":
            sys.exit(9)
        print(json.dumps(response))
        return

    assert op_kind == "manage"
    if mode == "timeout":
        time.sleep(10)
    if mode == "error":
        sys.exit(1)

    req_identity = identity(request)
    allocation = (
        json.loads(alloc_path.read_text(encoding="utf-8"))
        if alloc_path.exists()
        else None
    )
    if allocation is not None:
        assert allocation["request_identity"] == request["provision_request_identity"]

    if request["operation"] == "release":
        if mode == "pending":
            response = {
                "schema": "urn:literate-ai:schema:v1:worker-lease-response",
                "request_identity": req_identity,
                "status": "pending",
                "provision_response": None,
                "expires_at": None,
            }
            print(json.dumps(response))
            return
        _record_release(root, worker_id, req_identity)
        if mode == "lost-release":
            sys.exit(9)
        response = {
            "schema": "urn:literate-ai:schema:v1:worker-lease-response",
            "request_identity": req_identity,
            "status": "released",
            "provision_response": None,
            "expires_at": None,
        }
        print(json.dumps(response))
        return

    if mode in ("absent", "pending", "already-released"):
        status = "released" if mode == "already-released" else mode
        response = {
            "schema": "urn:literate-ai:schema:v1:worker-lease-response",
            "request_identity": req_identity,
            "status": status,
            "provision_response": None,
            "expires_at": None,
        }
        print(json.dumps(response))
        return

    assert allocation is not None
    delta = (
        timedelta(seconds=1)
        if mode == "short"
        else timedelta(hours=-1)
        if mode == "expired"
        else timedelta(hours=1)
    )
    response = {
        "schema": "urn:literate-ai:schema:v1:worker-lease-response",
        "request_identity": req_identity,
        "status": "ready",
        "provision_response": allocation,
        "expires_at": (datetime.now(UTC) + delta).isoformat().replace("+00:00", "Z"),
    }
    print(json.dumps(response))


if __name__ == "__main__":
    main()
