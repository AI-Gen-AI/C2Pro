"""La marca de proyecto sintético contra PostgreSQL real (ADR-038, enmienda 2027-01-01).

Cubre lo que la decisión de producto exige: un proyecto marcado analiza sin autorización de cliente
registrada, uno no marcado sigue bloqueado, y la marca queda auditada (quién, cuándo, por qué) sin
que un miembro del proyecto pueda ponérsela a sí mismo. También que retirarla vuelve a cerrar la
puerta, que la tabla es append-only y que la declaración y un envío en curso no se cruzan.
"""

from __future__ import annotations

import json
import os
from hashlib import sha256
from uuid import uuid4

import httpx
import pytest
from sqlalchemy import text

from src.core.ai import document_egress as guard
from src.core.ai.document_egress_policy import EgressBlocked, EgressPath
from src.core.processing_authority import bound_authority
from src.documents.adapters.persistence.project_ai_consent_reader import (
    read_ai_consent_granted,
)
from src.projects.adapters.persistence.project_ai_authorization import (
    ProjectAiAuthorization,
    RevocationReason,
)
from src.projects.adapters.persistence.project_synthetic_declaration import (
    ProjectSyntheticDeclaration,
    ProjectSyntheticDeclarationBusy,
    ProjectSyntheticDeclarationDenied,
    ProjectSyntheticDeclarationNotApplicable,
    SyntheticDeclarationKind,
    read_project_synthetic_declared,
)
from tests.integration.analysis.test_n4_document_egress_pg import (
    _KEY,
    _MODEL,
    _prepare,
    _register_verified_customer_evidence,
    prepare_document_state,
)

pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.skipif(
        not os.environ.get("C2PRO_N4_SCRATCH_DSN"),
        reason="requires disposable migrated PostgreSQL (C2PRO_N4_SCRATCH_DSN)",
    ),
]

_ENDPOINT = "https://api.openai.com/v1/chat/completions"
_PATH = EgressPath.N4_DIRECT


def _attestation() -> str:
    return json.dumps(
        {
            _PATH.value: {
                "provider": "openai",
                "endpoint": _ENDPOINT,
                "models": [_MODEL],
                "credential_sha256": sha256(_KEY.encode()).hexdigest(),
                "agreement_ref": "DPA-SYNTHETIC",
                "no_training": True,
                "retention": {"mode": "zero", "max_hours": 0, "evidence_ref": "SETTINGS-SYNTHETIC"},
                "expires_at": "2099-12-31T00:00:00Z",
            }
        }
    )


async def _seed_user(tenant_session, tenant, role):
    user = uuid4()
    async with tenant_session(tenant) as session:
        await session.execute(
            text(
                "INSERT INTO public.users (id,tenant_id,email,role) "
                "VALUES (:user,:tenant,:email,CAST(:role AS userrole))"
            ),
            {"user": user, "tenant": tenant, "email": f"{user}@example.test", "role": role},
        )
    return user


async def _declare(tenant_session, *, tenant, project, actor, kind, reason="proyecto de prueba"):
    async with tenant_session(tenant) as session:
        await ProjectSyntheticDeclaration(session).record(
            tenant=tenant,
            project=project,
            actor=actor,
            kind=kind,
            reason=reason,
            operator_identity="ops:g2",
        )


async def _grant_customer_consent(tenant_session, *, tenant, project, actor):
    """A send basis that needs no mark: the customer authorization is registered and granted."""
    async with tenant_session(tenant) as session:
        reference = await _register_verified_customer_evidence(
            session, tenant=tenant, project=project
        )
        await session.execute(
            text(
                "INSERT INTO public.project_ai_admin_assignments (tenant_id,project_id,user_id) "
                "VALUES (:tenant,:project,:user)"
            ),
            {"tenant": tenant, "project": project, "user": actor},
        )
        await ProjectAiAuthorization(session).record(
            tenant=tenant,
            project=project,
            actor=actor,
            customer_authorization_ref=reference,
        )
    return reference


async def test_marked_project_dispatches_without_customer_authorization_and_the_mark_is_audited(
    monkeypatch,
):
    authority, project, engine = await _prepare()
    admin = None
    member = None
    calls = []
    try:
        state, tenant_session = await prepare_document_state(monkeypatch, authority, project, engine)
        monkeypatch.delenv(guard.CORPUS, raising=False)
        monkeypatch.setenv(guard.ATTESTATIONS, _attestation())

        async def intercepted(request):
            calls.append(request)
            return httpx.Response(200, json={"test": "no network"})

        async with httpx.AsyncClient(
            transport=httpx.MockTransport(intercepted), trust_env=False
        ) as client:

            async def dispatch():
                with bound_authority(authority):
                    async with guard.bind_document_egress(state, _PATH):
                        async with guard.document_wire_guard(
                            endpoint=_ENDPOINT, model=_MODEL, credential=_KEY, store=False
                        ):
                            return await client.post(
                                _ENDPOINT, json={"input": state["anonymized_text"]}
                            )

            # 1. Sin marca y sin autorización de cliente registrada, no sale nada.
            with pytest.raises(EgressBlocked):
                await dispatch()
            assert not calls

            # 2. Un miembro del proyecto no puede eximirse a sí mismo.
            member = await _seed_user(tenant_session, authority.tenant_id, "viewer")
            with pytest.raises(ProjectSyntheticDeclarationDenied):
                await _declare(
                    tenant_session,
                    tenant=authority.tenant_id,
                    project=project,
                    actor=member,
                    kind=SyntheticDeclarationKind.DECLARE,
                )

            # 3. Un administrador del tenant la marca, y la marca queda auditada.
            admin = await _seed_user(tenant_session, authority.tenant_id, "admin")
            await _declare(
                tenant_session,
                tenant=authority.tenant_id,
                project=project,
                actor=admin,
                kind=SyntheticDeclarationKind.DECLARE,
                reason="proyecto de prueba E2E con datos sintéticos",
            )
            async with tenant_session(authority.tenant_id) as session:
                row = (
                    await session.execute(
                        text(
                            """
                            SELECT kind, actor_id, operator_identity, reason,
                                   declaration_sequence, declared_at
                            FROM public.project_synthetic_data_declarations
                            WHERE tenant_id=:tenant AND project_id=:project
                            """
                        ),
                        {"tenant": authority.tenant_id, "project": project},
                    )
                ).one()
            assert row.kind == "declare"
            assert row.actor_id == admin
            assert row.operator_identity == "ops:g2"
            assert row.reason == "proyecto de prueba E2E con datos sintéticos"
            assert row.declaration_sequence == 1 and row.declared_at is not None

            # 4. El proyecto marcado envía sin ninguna autorización de cliente registrada.
            assert (await dispatch()).is_success
            assert len(calls) == 1

            # 5. La marca no sustituye la atestación del destino.
            monkeypatch.delenv(guard.ATTESTATIONS, raising=False)
            with pytest.raises(EgressBlocked):
                await dispatch()
            monkeypatch.setenv(guard.ATTESTATIONS, _attestation())
            assert len(calls) == 1

            # 6. Retirar la marca vuelve a cerrar la puerta, y queda auditado.
            await _declare(
                tenant_session,
                tenant=authority.tenant_id,
                project=project,
                actor=admin,
                kind=SyntheticDeclarationKind.WITHDRAW,
                reason="pasa a piloto con cliente",
            )
            with pytest.raises(EgressBlocked):
                await dispatch()
            assert len(calls) == 1
            async with tenant_session(authority.tenant_id) as session:
                sequences = (
                    await session.execute(
                        text(
                            "SELECT kind, declaration_sequence "
                            "FROM public.project_synthetic_data_declarations "
                            "WHERE tenant_id=:tenant AND project_id=:project "
                            "ORDER BY declaration_sequence"
                        ),
                        {"tenant": authority.tenant_id, "project": project},
                    )
                ).all()
            assert [(row.kind, row.declaration_sequence) for row in sequences] == [
                ("declare", 1),
                ("withdraw", 2),
            ]
    finally:
        await engine.dispose()


async def test_the_declaration_table_is_append_only(monkeypatch):
    authority, project, engine = await _prepare()
    try:
        _, tenant_session = await prepare_document_state(monkeypatch, authority, project, engine)
        admin = await _seed_user(tenant_session, authority.tenant_id, "admin")
        await _declare(
            tenant_session,
            tenant=authority.tenant_id,
            project=project,
            actor=admin,
            kind=SyntheticDeclarationKind.DECLARE,
        )
        for statement in (
            "UPDATE public.project_synthetic_data_declarations SET kind='withdraw' "
            "WHERE tenant_id=:tenant AND project_id=:project",
            "DELETE FROM public.project_synthetic_data_declarations "
            "WHERE tenant_id=:tenant AND project_id=:project",
        ):
            # Cada verbo en su propia transacción: el trigger la aborta al rechazarlo.
            with pytest.raises(Exception) as refused:
                async with tenant_session(authority.tenant_id) as session:
                    await session.execute(
                        text(statement),
                        {"tenant": authority.tenant_id, "project": project},
                    )
            assert "PROJECT_SYNTHETIC_DECLARATION_APPEND_ONLY" in str(refused.value)
    finally:
        await engine.dispose()


async def test_a_declaration_waits_for_an_in_flight_dispatch_of_the_same_project(monkeypatch):
    """La declaración toma el mismo bloqueo que la puerta: no puede colarse en mitad de un envío.

    El envío se autoriza por la vía normal (autorización de cliente registrada y concedida), así que
    el contexto llega al intento de declaración y lo que se demuestra es el interlock, no un bloqueo
    previo por falta de permiso.
    """
    authority, project, engine = await _prepare()
    try:
        state, tenant_session = await prepare_document_state(monkeypatch, authority, project, engine)
        monkeypatch.delenv(guard.CORPUS, raising=False)
        monkeypatch.setenv(guard.ATTESTATIONS, _attestation())
        admin = await _seed_user(tenant_session, authority.tenant_id, "admin")
        await _grant_customer_consent(
            tenant_session, tenant=authority.tenant_id, project=project, actor=admin
        )

        async with httpx.AsyncClient(
            transport=httpx.MockTransport(
                lambda request: httpx.Response(200, json={"test": "no network"})
            ),
            trust_env=False,
        ) as client:
            with bound_authority(authority):
                async with guard.bind_document_egress(state, _PATH):
                    async with guard.document_wire_guard(
                        endpoint=_ENDPOINT, model=_MODEL, credential=_KEY, store=False
                    ):
                        # Marcar el proyecto mientras el envío tiene el proyecto bloqueado en
                        # compartido: el trigger pide bloqueo exclusivo NOWAIT y no puede esperar.
                        with pytest.raises(ProjectSyntheticDeclarationBusy):
                            await _declare(
                                tenant_session,
                                tenant=authority.tenant_id,
                                project=project,
                                actor=admin,
                                kind=SyntheticDeclarationKind.DECLARE,
                            )
                        assert (
                            await client.post(_ENDPOINT, json={"input": state["anonymized_text"]})
                        ).is_success
        # Fuera del envío la declaración ya no choca con el interlock, pero el proyecto tiene
        # autorización de cliente: se rechaza por historial, no por bloqueo. Eso separa las dos
        # causas y confirma que dentro la frenaba el interlock.
        with pytest.raises(ProjectSyntheticDeclarationNotApplicable):
            await _declare(
                tenant_session,
                tenant=authority.tenant_id,
                project=project,
                actor=admin,
                kind=SyntheticDeclarationKind.DECLARE,
            )
        async with tenant_session(authority.tenant_id) as session:
            assert await session.scalar(
                text(
                    "SELECT count(*) FROM public.project_synthetic_data_declarations "
                    "WHERE tenant_id=:tenant AND project_id=:project"
                ),
                {"tenant": authority.tenant_id, "project": project},
            ) == 0
    finally:
        await engine.dispose()


async def test_a_mark_never_exempts_a_project_with_customer_authorization_history(monkeypatch):
    """La marca solo exime sin historial de cliente: una revocación posterior prevalece.

    El proyecto se marca primero (no hay historial y el envío sale), después el cliente autoriza y
    revoca. Con la revocación registrada la puerta vuelve a cerrarse aunque la marca siga puesta, la
    lectura de reintento deja de conceder, y una segunda declaración se rechaza en la base.
    """
    authority, project, engine = await _prepare()
    calls = []
    try:
        state, tenant_session = await prepare_document_state(monkeypatch, authority, project, engine)
        monkeypatch.delenv(guard.CORPUS, raising=False)
        monkeypatch.setenv(guard.ATTESTATIONS, _attestation())
        admin = await _seed_user(tenant_session, authority.tenant_id, "admin")

        async def intercepted(request):
            calls.append(request)
            return httpx.Response(200, json={"test": "no network"})

        async with httpx.AsyncClient(
            transport=httpx.MockTransport(intercepted), trust_env=False
        ) as client:

            async def dispatch():
                with bound_authority(authority):
                    async with guard.bind_document_egress(state, _PATH):
                        async with guard.document_wire_guard(
                            endpoint=_ENDPOINT, model=_MODEL, credential=_KEY, store=False
                        ):
                            return await client.post(
                                _ENDPOINT, json={"input": state["anonymized_text"]}
                            )

            # 1. Sin historial de cliente, la marca basta.
            await _declare(
                tenant_session,
                tenant=authority.tenant_id,
                project=project,
                actor=admin,
                kind=SyntheticDeclarationKind.DECLARE,
            )
            assert (await dispatch()).is_success
            assert len(calls) == 1

            # 2. El cliente autoriza después de la marca: sigue saliendo, ahora con base de cliente.
            await _grant_customer_consent(
                tenant_session, tenant=authority.tenant_id, project=project, actor=admin
            )
            assert (await dispatch()).is_success
            assert len(calls) == 2

            # 3. La revocación posterior prevalece sobre la marca: la puerta se cierra.
            async with tenant_session(authority.tenant_id) as session:
                await ProjectAiAuthorization(session).record(
                    tenant=authority.tenant_id,
                    project=project,
                    actor=admin,
                    revoked_for=RevocationReason.CUSTOMER_WITHDREW,
                )
            with pytest.raises(EgressBlocked):
                await dispatch()
            assert len(calls) == 2
            async with tenant_session(authority.tenant_id) as session:
                assert await read_ai_consent_granted(session, authority.tenant_id, project) is False

            # 4. La marca sigue puesta, pero ya no exime; declararla otra vez se rechaza.
            async with tenant_session(authority.tenant_id) as session:
                assert (
                    await read_project_synthetic_declared(session, authority.tenant_id, project)
                    is True
                )
            with pytest.raises(ProjectSyntheticDeclarationNotApplicable):
                await _declare(
                    tenant_session,
                    tenant=authority.tenant_id,
                    project=project,
                    actor=admin,
                    kind=SyntheticDeclarationKind.DECLARE,
                )
            with pytest.raises(EgressBlocked):
                await dispatch()
            assert len(calls) == 2
    finally:
        await engine.dispose()
