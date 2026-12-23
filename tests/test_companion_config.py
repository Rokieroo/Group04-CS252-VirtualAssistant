import pytest
from fastapi.testclient import TestClient

from assistant.backend.config import Settings
from assistant.backend.main import create_app


@pytest.fixture(autouse=True)
def disable_local_dotenv(monkeypatch):
    monkeypatch.setattr("assistant.backend.config.load_dotenv", lambda: None)


def test_backend_shares_database_url_but_not_course_llm_settings(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "sqlite:///course-app.db")
    monkeypatch.setenv("LLM_API_KEY", "course-provider-key")
    monkeypatch.setenv("LLM_MODEL", "course-model")
    for suffix in ("API_KEY", "MODEL", "BASE_URL", "TIMEOUT_SECONDS"):
        monkeypatch.delenv("COMPANION_LLM_" + suffix, raising=False)
    config = Settings.from_env()
    # One database (and one Alembic history) for the whole app.
    assert config.database_url == "sqlite:///course-app.db"
    assert config.llm_api_key == "" and config.llm_model == ""


def test_hosted_postgres_url_uses_psycopg_driver(monkeypatch):
    for given in ("postgres://u:p@host/db", "postgresql://u:p@host/db"):
        monkeypatch.setenv("DATABASE_URL", given)
        assert Settings.from_env().database_url == "postgresql+psycopg://u:p@host/db"
    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://u:p@host/db")
    assert Settings.from_env().database_url == "postgresql+psycopg://u:p@host/db"


def test_backend_reads_companion_provider_and_session_lifetime(monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("SESSION_MINUTES", raising=False)
    monkeypatch.setenv("COMPANION_LLM_API_KEY", "workspace-provider-key")
    monkeypatch.setenv("COMPANION_LLM_MODEL", "workspace-model")
    config = Settings.from_env()
    assert config.database_url == "sqlite:///./local.db"
    assert config.session_minutes == 60
    assert config.llm_api_key == "workspace-provider-key"
    assert config.llm_model == "workspace-model"


def test_preview_sites_are_allowed_by_pattern_and_only_as_a_whole_origin(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "sqlite://")
    monkeypatch.setenv("CORS_ORIGINS", "https://pathly.example")
    monkeypatch.delenv("CORS_ORIGIN_REGEX", raising=False)
    preview = "https://pathly-git-branch-team.vercel.app"

    def allowed(origin):
        # Not entered as a context manager: the preflight needs no database.
        preflight = TestClient(create_app(Settings.from_env())).options(
            "/api/v1/ai/chat",
            headers={"Origin": origin, "Access-Control-Request-Method": "POST"},
        )
        return preflight.headers.get("access-control-allow-origin") == origin

    assert allowed("https://pathly.example") and not allowed(preview)
    monkeypatch.setenv("CORS_ORIGIN_REGEX", r"https://pathly-[a-z0-9-]+-team\.vercel\.app")
    assert allowed("https://pathly.example") and allowed(preview)
    assert not allowed(preview + ".evil.example")
    assert not allowed("https://evil.example/" + preview)


BACKUP = {
    "COMPANION_LLM_BACKUP_BASE_URL": "https://backup.example/v1",
    "COMPANION_LLM_BACKUP_API_KEY": "backup-key",
    "COMPANION_LLM_BACKUP_MODEL": "backup-model",
}


def test_backup_chat_model_is_used_only_beside_a_main_one(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "sqlite://")
    for name, value in BACKUP.items():
        monkeypatch.setenv(name, value + "\n")  # a pasted value often ends in a line break
    monkeypatch.setenv("COMPANION_LLM_API_KEY", "")
    monkeypatch.setenv("COMPANION_LLM_MODEL", "")
    settings = Settings.from_env()
    assert "backup-key" not in repr(settings)
    assert create_app(settings).state.companion.provider is None

    monkeypatch.setenv("COMPANION_LLM_API_KEY", "main-key")
    monkeypatch.setenv("COMPANION_LLM_MODEL", "main-model")
    provider = create_app(Settings.from_env()).state.companion.provider
    main, backup = provider.providers
    assert (main.model, backup.model) == ("main-model", "backup-model")
    assert backup.url == "https://backup.example/v1/chat/completions"
    assert backup.api_key == "backup-key"

    for name, value in BACKUP.items():
        monkeypatch.setenv(name.replace("BACKUP", "BACKUP2"), value.replace("backup", "second"))
    provider = create_app(Settings.from_env()).state.companion.provider
    assert [item.model for item in provider.providers] == [
        "main-model",
        "backup-model",
        "second-model",
    ]


@pytest.mark.parametrize("slot", ["BACKUP", "BACKUP2"])
@pytest.mark.parametrize("missing", BACKUP)
def test_backup_chat_model_needs_all_three_settings(monkeypatch, missing, slot):
    for name, value in BACKUP.items():
        monkeypatch.setenv(name.replace("BACKUP", slot), "" if name == missing else value)
    with pytest.raises(ValueError, match=f"COMPANION_LLM_{slot}_"):
        Settings.from_env()
