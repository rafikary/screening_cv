from typing import Self

import pytest

import app.core.supabase as supabase_module
from app.core.database import create_database_engine, normalize_database_url
from app.core.settings import Settings
from app.core.supabase import SupabaseStorageAdapter
from app.modules.health.service import aggregate_status


def test_database_url_is_normalized_for_asyncpg() -> None:
    assert normalize_database_url("postgres://user:pass@localhost/db") == (
        "postgresql+asyncpg://user:pass@localhost/db"
    )
    assert normalize_database_url("postgresql+asyncpg://user:pass@localhost/db") == (
        "postgresql+asyncpg://user:pass@localhost/db"
    )


@pytest.mark.asyncio
async def test_database_engine_uses_asyncpg_without_connecting() -> None:
    engine = create_database_engine(
        Settings(database_url="postgresql://user:pass@localhost/db")
    )
    assert engine is not None
    assert engine.url.drivername == "postgresql+asyncpg"
    await engine.dispose()


def test_settings_parse_cors_origins() -> None:
    settings = Settings(cors_origins="http://localhost:5173, http://127.0.0.1:5173")
    assert settings.cors_origin_list == [
        "http://localhost:5173",
        "http://127.0.0.1:5173",
    ]


def test_settings_migrate_legacy_generative_overrides() -> None:
    settings = Settings(
        _env_file=None,
        candidate_profile_model="gemini-2.5-flash",
        candidate_profile_prompt_version="candidate-profile-v1",
        screening_evaluator_provider="google",
        screening_evaluator_model="gemini-2.5-flash",
        screening_prompt_version="evidence-evaluator-v1",
    )

    assert settings.candidate_profile_model == "deepseek-v4-flash"
    assert settings.candidate_profile_prompt_version == "candidate-profile-openai-v3"
    assert settings.screening_evaluator_provider == "agno"
    assert settings.screening_evaluator_model == "deepseek-v4-flash"
    assert settings.screening_prompt_version == "agno-screening-agents-v5"


@pytest.mark.asyncio
async def test_storage_health_is_explicit_when_unconfigured() -> None:
    storage = SupabaseStorageAdapter(
        Settings(supabase_url=None, supabase_service_role_key=None)
    )
    assert await storage.health() == {"status": "not_configured", "configured": False}


@pytest.mark.asyncio
async def test_configured_storage_health_requires_private_buckets(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class FakeResponse:
        def raise_for_status(self) -> None:
            return None

        def json(self) -> list[dict[str, object]]:
            return [
                {"name": "candidate-cvs", "public": False},
                {"name": "vacancy-documents", "public": False},
                {"name": "processing-artifacts", "public": False},
            ]

    class FakeClient:
        async def __aenter__(self) -> Self:
            return self

        async def __aexit__(self, *_args: object) -> None:
            return None

        async def get(self, _url: str, *, headers: dict[str, str]) -> FakeResponse:
            assert headers["Authorization"].startswith("Bearer server-only")
            assert headers["apikey"] == "server-only"
            return FakeResponse()

    monkeypatch.setattr(
        supabase_module.httpx, "AsyncClient", lambda **_kwargs: FakeClient()
    )
    storage = SupabaseStorageAdapter(
        Settings(
            supabase_url="https://project.supabase.co",
            supabase_service_role_key="server-only",
        )
    )

    assert await storage.health() == {"status": "ok", "configured": True}


@pytest.mark.asyncio
async def test_storage_delete_uses_current_remove_contract(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: dict[str, object] = {}

    class FakeResponse:
        def raise_for_status(self) -> None:
            return None

    class FakeClient:
        async def __aenter__(self) -> Self:
            return self

        async def __aexit__(self, *_args: object) -> None:
            return None

        async def request(
            self,
            method: str,
            url: str,
            *,
            headers: dict[str, str],
            json: dict[str, object],
        ) -> FakeResponse:
            calls.update(method=method, url=url, headers=headers, json=json)
            return FakeResponse()

    monkeypatch.setattr(
        supabase_module.httpx, "AsyncClient", lambda **_kwargs: FakeClient()
    )
    storage = SupabaseStorageAdapter(
        Settings(
            _env_file=None,
            supabase_url="https://project.supabase.co",
            supabase_service_role_key="server-only",
        )
    )

    await storage.delete("candidate-cvs", "/diagnostics/storage-probe.txt")

    assert calls["url"] == (
        "https://project.supabase.co/storage/v1/object/candidate-cvs"
    )
    assert calls["method"] == "DELETE"
    assert calls["json"] == {"prefixes": ["diagnostics/storage-probe.txt"]}
    assert calls["headers"] == {
        "apikey": "server-only",
        "Authorization": "Bearer server-only",
        "Content-Type": "application/json",
    }


def test_required_storage_buckets_must_exist_and_be_private() -> None:
    settings = Settings(
        supabase_url="https://project.supabase.co",
        supabase_service_role_key="server-only",
    )
    storage = SupabaseStorageAdapter(settings)
    private_buckets = [
        {"name": "candidate-cvs", "public": False},
        {"name": "vacancy-documents", "public": False},
        {"name": "processing-artifacts", "public": False},
    ]
    assert storage._required_buckets_are_private(private_buckets)
    assert not storage._required_buckets_are_private(
        [*private_buckets[:2], {"name": "processing-artifacts", "public": True}]
    )


def test_health_aggregation_degrades_when_dependency_is_unconfigured() -> None:
    assert aggregate_status("ok", "not_configured") == "degraded"
    assert aggregate_status("ok", "ok") == "ok"
    assert aggregate_status("error", "ok") == "error"
