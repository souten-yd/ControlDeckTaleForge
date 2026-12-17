"""Calls to other Add-ons go only through the Host delegation route (docs/01, decision 2026-12-18).

The Host route `POST /addon/v1/delegate/{addon}/{kind}/{contribution}` is being built in a
separate ControlDeck PR. Until it ships, HostDelegation refuses and tests use FakeSonicForge.
"""
from typing import Protocol


class DelegationUnavailable(Exception):
    pass


class Delegation(Protocol):
    def call(self, addon: str, kind: str, contribution: str, body: dict, *, job_id: str) -> dict: ...


class HostDelegation:
    def call(self, addon, kind, contribution, body, *, job_id):
        raise DelegationUnavailable("Host delegation route is not available yet")


class FakeSonicForge:
    """Records calls and answers generate.batch with one fake asset per item (clearly marked fake)."""

    def __init__(self):
        self.calls: list[tuple[str, str, str, dict]] = []

    def call(self, addon, kind, contribution, body, *, job_id):
        if addon != "sonic-forge":
            raise DelegationUnavailable("unknown add-on")
        self.calls.append((addon, kind, contribution, body))
        if contribution == "sonic.generate.batch":
            items = body.get("items", [])
            if not 1 <= len(items) <= 50:
                raise ValueError("batch must hold 1-50 items")
            return {"fake": True, "items": [{"status": "succeeded", "asset": f"fake-asset-{i}"}
                                            for i, _ in enumerate(items)]}
        raise DelegationUnavailable("contribution not faked")
