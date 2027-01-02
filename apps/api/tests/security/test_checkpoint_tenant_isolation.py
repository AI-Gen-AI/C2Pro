"""Tenant isolation on the LangGraph store and checkpointer (2027-01 advisories).

**GHSA-6hmw-9432-67qq** (also PYSEC-2026-3635) -- the Postgres and SQLite
stores serialise a namespace as its labels joined with ``.``, so
``("tenant", "bob")`` and ``("tenant.bob",)`` are the *same* stored namespace.
``put`` rejected labels containing ``.``; ``get``, ``search``, ``delete``,
``list_namespaces`` and ops handed straight to ``batch``/``abatch`` did not,
so a caller able to choose a label could read, overwrite or delete another
tenant's items. Fixed in ``langgraph-checkpoint-postgres`` 3.1.3 (every op is
validated) and ``langgraph-checkpoint`` 4.3.0 (the base store validates on
every method).

**GHSA-3fx2-cqw9-xr3c** -- LangGraph SDK v3 streaming interpolated
``thread_id``/``assistant_id`` into request paths without encoding them, so a
relative segment could redirect an authenticated GET. Fixed in ``langgraph``
1.2.14 and ``langgraph-sdk`` 0.4.6.

Three layers, none of them decorative:

* ``TestNamespaceValidationRejectsDottedLabels`` runs with no database and
  fails on the vulnerable versions: the store rejects a dotted label before it
  reaches any backend, for every method and for ops passed to ``batch``.
* ``TestStoreAndCheckpointIsolation`` runs against REAL PostgreSQL (a
  disposable database built from ``P0_SEC_ADMIN_DSN``) and proves the
  isolation end to end: a dotted label cannot read, search or delete another
  tenant's item, a ``batch`` put cannot overwrite it, and two checkpointer
  threads never see each other's state.
* ``TestPinnedFixedVersions`` keeps the pins that deliver the fix and the
  runtime's exact-version guard in agreement, so a silent downgrade fails
  here instead of in production.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit
from uuid import uuid4

import pytest
from langgraph.store.base import (
    BaseStore,
    GetOp,
    InvalidNamespaceError,
    ListNamespacesOp,
    MatchCondition,
    PutOp,
    SearchOp,
    validate_op_namespace,
)

pytestmark = pytest.mark.security

API_ROOT = Path(__file__).resolve().parents[2]
REPO_ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(API_ROOT / "scripts"))

from security_gate_common import is_loopback_dsn  # noqa: E402

_RAW_DSN = os.environ.get("P0_SEC_ADMIN_DSN")
DSN = _RAW_DSN if _RAW_DSN and is_loopback_dsn(_RAW_DSN) else None
requires_db = pytest.mark.skipif(
    not DSN,
    reason="set P0_SEC_ADMIN_DSN to a loopback admin DSN to run the store/checkpoint isolation gate",
)

# The vulnerable-to-fixed boundary this file depends on. Floors, not exact
# versions: a later patch release that keeps the fix must not fail the gate.
FIXED_FLOORS: dict[str, tuple[int, ...]] = {
    "langgraph": (1, 2, 14),  # GHSA-3fx2-cqw9-xr3c
    "langgraph-sdk": (0, 4, 6),  # GHSA-3fx2-cqw9-xr3c
    "langgraph-checkpoint": (4, 3, 0),  # GHSA-6hmw-9432-67qq
    "langgraph-checkpoint-postgres": (3, 1, 3),  # GHSA-6hmw-9432-67qq
}

# Direct dependencies this repo pins in apps/api/requirements.txt.
PINNED_IN_REQUIREMENTS = (
    "langgraph",
    "langgraph-checkpoint",
    "langgraph-checkpoint-postgres",
)


def _numeric(version: str) -> tuple[int, ...]:
    parts: list[int] = []
    for chunk in version.split("."):
        digits = "".join(ch for ch in chunk if ch.isdigit())
        if not digits:
            break
        parts.append(int(digits))
    return tuple(parts)


def _pins(path: Path) -> dict[str, str]:
    pins: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.split("#", 1)[0].strip()
        if "==" not in line:
            continue
        name, _, version = line.partition("==")
        pins[name.strip().lower()] = version.strip()
    return pins


# ═════════════════════════════════════════════════════ no-database layer


class _RecordingStore(BaseStore):
    """A BaseStore whose backend records instead of storing.

    Only ``batch``/``abatch`` are abstract, so this is the whole backend.
    Every public method must reject a dotted label BEFORE calling into it --
    that "before" is what the assertions below check, not just the raise.
    """

    def __init__(self) -> None:
        self.calls: list[list[object]] = []

    def batch(self, ops):  # type: ignore[no-untyped-def]
        self.calls.append(list(ops))
        return [None for _ in ops]

    async def abatch(self, ops):  # type: ignore[no-untyped-def]
        self.calls.append(list(ops))
        return [None for _ in ops]


class TestNamespaceValidationRejectsDottedLabels:
    """``("tenant.bob",)`` must never address the namespace ``("tenant", "bob")``."""

    def test_get_rejects_dotted_label_before_the_backend(self) -> None:
        store = _RecordingStore()
        with pytest.raises(InvalidNamespaceError):
            store.get(("tenant.bob",), "prefs")
        assert store.calls == [], "the dotted label reached the backend"

    def test_search_rejects_dotted_prefix(self) -> None:
        store = _RecordingStore()
        with pytest.raises(InvalidNamespaceError):
            store.search(("tenant.bob",))
        assert store.calls == []

    def test_delete_rejects_dotted_label(self) -> None:
        store = _RecordingStore()
        with pytest.raises(InvalidNamespaceError):
            store.delete(("tenant.bob",), "prefs")
        assert store.calls == []

    def test_list_namespaces_rejects_dotted_prefix_and_suffix(self) -> None:
        store = _RecordingStore()
        with pytest.raises(InvalidNamespaceError):
            store.list_namespaces(prefix=("tenant.bob",))
        with pytest.raises(InvalidNamespaceError):
            store.list_namespaces(suffix=("tenant.bob",))
        assert store.calls == []

    def test_put_rejects_dotted_label(self) -> None:
        store = _RecordingStore()
        with pytest.raises(InvalidNamespaceError):
            store.put(("tenant.bob",), "prefs", {"theme": "dark"})
        assert store.calls == []

    def test_batch_ops_are_validated_too(self) -> None:
        """``batch`` skipped every BaseStore method, including its PutOp."""
        for op in (
            GetOp(("tenant.bob",), "prefs"),
            PutOp(("tenant.bob",), "prefs", {"theme": "dark"}),
            SearchOp(("tenant.bob",)),
            ListNamespacesOp((MatchCondition("prefix", ("tenant.bob",)),)),
        ):
            with pytest.raises(InvalidNamespaceError):
                validate_op_namespace(op)

    def test_clean_labels_still_work(self) -> None:
        """No over-blocking: an ordinary two-label namespace passes."""
        store = _RecordingStore()
        assert store.get(("tenant", "bob"), "prefs") is None
        assert store.calls, "a clean namespace was rejected"


# ═══════════════════════════════════════════════ real-PostgreSQL layer


def _database_url(base_dsn: str, name: str) -> str:
    parts = urlsplit(base_dsn)
    return urlunsplit(parts._replace(path=f"/{name}"))


@pytest.fixture()
def scratch_dsn():
    """A disposable database, created and dropped around one test."""
    if not DSN:
        pytest.skip("P0_SEC_ADMIN_DSN not set")

    import psycopg

    admin = DSN.replace("postgresql+asyncpg://", "postgresql://")
    name = f"c2pro_tenant_iso_{uuid4().hex[:8]}"
    with psycopg.connect(admin, autocommit=True) as conn:
        conn.execute(f'CREATE DATABASE "{name}"')
    try:
        yield _database_url(admin, name)
    finally:
        with psycopg.connect(admin, autocommit=True) as conn:
            conn.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')


class TestStoreAndCheckpointIsolation:
    @requires_db
    @pytest.mark.asyncio
    async def test_dotted_label_cannot_read_search_or_delete_another_tenant(
        self, scratch_dsn
    ) -> None:
        from langgraph.store.postgres.aio import AsyncPostgresStore

        async with AsyncPostgresStore.from_conn_string(scratch_dsn) as store:
            await store.setup()
            await store.aput(("tenant", "bob"), "prefs", {"theme": "dark"})
            assert await store.aget(("tenant", "bob"), "prefs") is not None

            with pytest.raises(InvalidNamespaceError):
                await store.aget(("tenant.bob",), "prefs")
            with pytest.raises(InvalidNamespaceError):
                await store.asearch(("tenant.bob",))
            with pytest.raises(InvalidNamespaceError):
                await store.adelete(("tenant.bob",), "prefs")
            with pytest.raises(InvalidNamespaceError):
                await store.alist_namespaces(prefix=("tenant.bob",))

            # Nothing was read, overwritten or deleted through the dotted label.
            item = await store.aget(("tenant", "bob"), "prefs")
            assert item is not None
            assert item.value == {"theme": "dark"}

    @requires_db
    @pytest.mark.asyncio
    async def test_batch_put_cannot_overwrite_another_tenant(self, scratch_dsn) -> None:
        from langgraph.store.postgres.aio import AsyncPostgresStore

        async with AsyncPostgresStore.from_conn_string(scratch_dsn) as store:
            await store.setup()
            await store.aput(("tenant", "bob"), "prefs", {"theme": "dark"})

            with pytest.raises(InvalidNamespaceError):
                await store.abatch([PutOp(("tenant.bob",), "prefs", {"theme": "light"})])

            item = await store.aget(("tenant", "bob"), "prefs")
            assert item is not None
            assert item.value == {"theme": "dark"}, "batch bypassed the namespace check"

    @requires_db
    @pytest.mark.asyncio
    async def test_two_tenants_do_not_share_a_namespace(self, scratch_dsn) -> None:
        from langgraph.store.postgres.aio import AsyncPostgresStore

        async with AsyncPostgresStore.from_conn_string(scratch_dsn) as store:
            await store.setup()
            await store.aput(("tenant", "bob"), "prefs", {"tenant": "bob"})
            await store.aput(("tenant", "alice"), "prefs", {"tenant": "alice"})

            bob = await store.aget(("tenant", "bob"), "prefs")
            alice = await store.aget(("tenant", "alice"), "prefs")
            assert bob is not None and alice is not None
            assert bob.value == {"tenant": "bob"}
            assert alice.value == {"tenant": "alice"}

    @requires_db
    @pytest.mark.asyncio
    async def test_checkpoint_threads_do_not_leak_between_tenants(self, scratch_dsn) -> None:
        """The checkpoint table is keyed by thread_id + checkpoint_ns only.

        Tenant scoping is therefore the caller's thread identity: a second
        tenant's thread must resolve to no checkpoint at all, and the same
        thread under another ``checkpoint_ns`` is a different namespace.
        """
        from langgraph.checkpoint.base import empty_checkpoint
        from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver

        async with AsyncPostgresSaver.from_conn_string(scratch_dsn) as saver:
            await saver.setup()
            thread_a = f"tenant-a-{uuid4().hex}"
            thread_b = f"tenant-b-{uuid4().hex}"
            config_a = {"configurable": {"thread_id": thread_a, "checkpoint_ns": ""}}
            config_b = {"configurable": {"thread_id": thread_b, "checkpoint_ns": ""}}

            # Same write shape as test_p0b_checkpoint_tuple_restore_hotfix:
            # a non-primitive channel value is routed to checkpoint_blobs and
            # keyed by the version recorded in BOTH channel_versions and the
            # new_versions argument -- omitting either leaves the value empty
            # on reload, which would make this test pass for the wrong reason.
            checkpoint = empty_checkpoint()
            checkpoint["channel_values"] = {
                "__root__": {"tenant_id": "a", "secret": "tenant-a-only"}
            }
            checkpoint["channel_versions"] = {"__root__": "1"}
            await saver.aput(
                config_a,
                checkpoint,
                {"source": "loop", "step": 0, "parents": {}},
                {"__root__": "1"},
            )

            assert await saver.aget_tuple(config_a) is not None
            assert await saver.aget_tuple(config_b) is None, "tenant B resolved tenant A's thread"

            other_ns = {"configurable": {"thread_id": thread_a, "checkpoint_ns": "subgraph"}}
            assert await saver.aget_tuple(other_ns) is None, (
                "another namespace resolved the root thread"
            )


# ═══════════════════════════════════════════════════ pin / downgrade layer


class TestPinnedFixedVersions:
    def test_requirements_pin_the_fixed_versions(self) -> None:
        pins = _pins(API_ROOT / "requirements.txt")
        for package in PINNED_IN_REQUIREMENTS:
            assert package in pins, f"{package} is not pinned in requirements.txt"
            assert _numeric(pins[package]) >= FIXED_FLOORS[package], (
                f"requirements.txt pins {package}=={pins[package]}, below the fixed "
                f"{'.'.join(str(p) for p in FIXED_FLOORS[package])}"
            )

    def test_constraints_pin_the_fixed_versions(self) -> None:
        pins = _pins(API_ROOT / "constraints.txt")
        for package, floor in FIXED_FLOORS.items():
            assert package in pins, f"{package} is missing from constraints.txt"
            assert _numeric(pins[package]) >= floor, (
                f"constraints.txt pins {package}=={pins[package]}, below the fixed "
                f"{'.'.join(str(p) for p in floor)}"
            )

    def test_installed_packages_are_fixed(self) -> None:
        from importlib.metadata import version

        for package, floor in FIXED_FLOORS.items():
            installed = _numeric(version(package))
            assert installed >= floor, (
                f"installed {package} {version(package)} is below the fixed "
                f"{'.'.join(str(p) for p in floor)}"
            )

    def test_runtime_version_guard_matches_the_pinned_checkpointer(self) -> None:
        """The fail-closed exact-version guard must track requirements.txt.

        ``verify_checkpoint_package_supported`` raises on any difference from
        its constant, so a bump that updates requirements.txt and not the
        constant (or the reverse) fails closed at startup. This keeps the two
        in lockstep instead of discovering the drift in a deploy.
        """
        from src.analysis.adapters.graph import workflow

        pinned = _pins(API_ROOT / "requirements.txt")["langgraph-checkpoint-postgres"]
        assert pinned == workflow._CHECKPOINT_SUPPORTED_VERSION
