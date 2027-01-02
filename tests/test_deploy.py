"""Production server setup (issue #18): settings, compose file and SQL roles."""

import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest
import yaml
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, inspect

from assistant.backend import database as backend_database
from assistant.backend.config import Settings
from assistant.backend.jobs import LEASE
from assistant.backend.main import create_app

ROOT = Path(__file__).resolve().parents[1]
COMPOSE = ROOT / "deploy/docker-compose.prod.yml"


@pytest.mark.parametrize(
    ("value", "expected"),
    [("1", True), ("true", True), ("On", True), ("0", False), ("no", False), (" off ", False)],
)
def test_run_migrations_flag(monkeypatch, value, expected):
    monkeypatch.setenv("RUN_MIGRATIONS", value)
    assert Settings.from_env().run_migrations is expected


def test_run_migrations_rejects_unknown_values(monkeypatch):
    monkeypatch.setenv("RUN_MIGRATIONS", "maybe")
    with pytest.raises(ValueError, match="RUN_MIGRATIONS"):
        Settings.from_env()


def test_api_skips_migrations_when_told(tmp_path):
    url = f"sqlite:///{(tmp_path / 'empty.db').as_posix()}"
    with TestClient(create_app(Settings(database_url=url, run_migrations=False))):
        pass
    assert inspect(create_engine(url)).get_table_names() == []


def test_api_migrates_by_default(tmp_path):
    url = f"sqlite:///{(tmp_path / 'fresh.db').as_posix()}"
    with TestClient(create_app(Settings(database_url=url))):
        pass
    assert "alembic_version" in inspect(create_engine(url)).get_table_names()


def test_instances_starting_together_migrate_one_at_a_time(database_url, tmp_path):
    """Runs where PATHLY_TEST_DATABASE_URL is set, as in CI's PostgreSQL job (#637)."""
    if not database_url.startswith("postgresql"):
        pytest.skip("SQLite has no advisory locks")
    # Separate processes, as in a deploy: Alembic keeps its context in module globals. They log
    # to files: the one that holds the lock would wait for ever on a full pipe nobody reads.
    logs = [tmp_path / f"{number}.log" for number in range(3)]
    instances = []
    for log in logs:
        with log.open("w") as errors:
            instances.append(
                subprocess.Popen(
                    [sys.executable, "-m", "alembic", "upgrade", "head"],
                    cwd=ROOT,
                    env=os.environ | {"DATABASE_URL": database_url},
                    stderr=errors,
                )
            )
    for instance, log in zip(instances, logs, strict=True):
        assert instance.wait(timeout=300) == 0, log.read_text(errors="replace")


@pytest.fixture(scope="module")
def compose():
    return yaml.safe_load(COMPOSE.read_text(encoding="utf-8"))


def test_both_compose_files_pass_every_companion_setting():
    """A COMPANION_* variable missing from a compose file is silently unset in it (#288)."""
    config = (ROOT / "src/assistant/backend/config.py").read_text(encoding="utf-8")
    names = set(re.findall(r'"(COMPANION_\w+)"', config))
    assert len(names) == 11
    for path in (ROOT / "docker-compose.yml", COMPOSE):
        services = yaml.safe_load(path.read_text(encoding="utf-8"))["services"]
        for service in ("api", "worker"):
            assert names <= set(services[service]["environment"]), (path.name, service)


def test_vercel_daemon_runs_the_compose_worker(compose):
    daemon = json.loads((ROOT / "vercel.json").read_text(encoding="utf-8"))["daemons"]["worker"]
    assert daemon["command"] == compose["services"]["worker"]["command"]
    assert (ROOT / daemon["root"] / daemon["entrypoint"]).is_file()
    # A redeploy must not kill a job that is still within its lease.
    assert daemon["terminationGracePeriodSeconds"] >= LEASE.total_seconds()


def test_both_compose_files_pass_the_daily_quotas():
    """A cap the operator sets must reach the API and the worker (#637)."""
    names = {"LLM_DAILY_QUOTA", "PROVIDER_DAILY_QUOTA", "PROVIDER_LEARNER_DAILY_QUOTA"}
    for path in (ROOT / "docker-compose.yml", COMPOSE):
        services = yaml.safe_load(path.read_text(encoding="utf-8"))["services"]
        for service in ("api", "worker"):
            assert names <= set(services[service]["environment"]), (path.name, service)


def test_ci_tests_the_postgres_version_that_compose_runs():
    """One PostgreSQL major everywhere; an upgrade needs a dump and restore (#637)."""
    files = ("docker-compose.yml", "deploy/docker-compose.prod.yml", ".github/workflows/ci.yml")
    for path in files:
        text = (ROOT / path).read_text(encoding="utf-8")
        assert set(re.findall(r"image: postgres:(\d+)", text)) == {"17"}, path


def test_production_image_installs_no_test_or_lint_tools():
    def names(file):
        lines = (ROOT / file).read_text(encoding="utf-8").splitlines()
        return {re.split(r"[^\w-]", line)[0] for line in lines if line[:1].isalpha()}

    tools = {"pytest", "ruff", "httpx2", "jsonschema"}
    assert names("requirements-dev.txt") == tools
    assert not tools & names("requirements.txt")
    installs = re.findall(r"-r (\S+)", (ROOT / "Dockerfile").read_text(encoding="utf-8"))
    assert installs == ["requirements.txt"]


def test_database_is_never_published(compose):
    for name in ("db", "migrate", "backup"):
        service = compose["services"][name]
        assert "ports" not in service, name
        assert service["networks"] == ["internal"], name
    assert compose["networks"]["internal"]["internal"] is True


def test_only_the_web_proxy_publishes_ports(compose):
    published = {name for name, s in compose["services"].items() if s.get("ports")}
    assert published == {"web"}


def test_secrets_are_required(compose):
    text = COMPOSE.read_text(encoding="utf-8")
    for secret in ("POSTGRES_SUPERUSER_PASSWORD", "PATHLY_OWNER_PASSWORD",
                   "PATHLY_APP_PASSWORD", "DOMAIN"):
        assert f"${{{secret}:?" in text, secret
    assert "study_pass" not in text


def test_runtime_logs_in_as_app_role_and_owner_only_migrates(compose):
    services = compose["services"]
    for name in ("api", "worker"):
        env = services[name]["environment"]
        assert env["DATABASE_URL"].startswith("postgresql+psycopg://pathly_app:"), name
        assert env["RUN_MIGRATIONS"] == "0", name
    assert services["migrate"]["environment"]["DATABASE_URL"].startswith(
        "postgresql+psycopg://pathly_owner:"
    )
    assert services["migrate"]["command"] == ["alembic", "upgrade", "head"]
    assert services["api"]["depends_on"]["migrate"]["condition"] == (
        "service_completed_successfully"
    )


def test_roles_sql_keeps_the_app_role_off_the_schema():
    sql = (ROOT / "db/postgres/roles.sql").read_text(encoding="utf-8")
    assert "REVOKE CREATE ON SCHEMA public FROM PUBLIC" in sql
    assert "GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO pathly_app" in sql
    assert "ALTER DEFAULT PRIVILEGES FOR ROLE pathly_owner" in sql
    assert "SUPERUSER" in sql and "NOSUPERUSER" in sql
    # Passwords come from psql variables, never from the file.
    assert "PASSWORD '" not in sql


def _compose_default_int(value: str) -> int:
    match = re.search(r":-(\d+)\}", str(value))
    assert match, f"Expected default integer in {value!r}"
    return int(match.group(1))


def test_db_pool_settings_parse_validate_and_pass_to_engine(monkeypatch):
    monkeypatch.setenv("DB_POOL_SIZE", "6")
    monkeypatch.setenv("DB_MAX_OVERFLOW", "4")
    monkeypatch.setenv("DB_POOL_TIMEOUT", "15")
    monkeypatch.setenv("DB_POOL_RECYCLE", "900")
    settings = Settings.from_env()
    assert (
        settings.db_pool_size,
        settings.db_max_overflow,
        settings.db_pool_timeout,
        settings.db_pool_recycle,
    ) == (6, 4, 15.0, 900)

    captured: dict = {}
    real_create_engine = backend_database.create_engine

    def fake_create_engine(url, **kwargs):
        captured["url"] = url
        captured["kwargs"] = kwargs
        return real_create_engine("sqlite:///:memory:")

    monkeypatch.setattr(backend_database, "create_engine", fake_create_engine)
    backend_database.Database(
        "postgresql+psycopg://user:pass@localhost:5432/pathly",
        pool_size=6,
        max_overflow=4,
        pool_timeout=15.0,
        pool_recycle=900,
    )
    assert captured["kwargs"] == {
        "pool_pre_ping": True,
        "pool_size": 6,
        "max_overflow": 4,
        "pool_timeout": 15.0,
        "pool_recycle": 900,
    }


@pytest.mark.parametrize(
    ("env_name", "bad_value"),
    [
        ("DB_POOL_SIZE", "0"),
        ("DB_MAX_OVERFLOW", "-1"),
        ("DB_POOL_TIMEOUT", "0"),
        ("DB_POOL_RECYCLE", "-1"),
    ],
)
def test_db_pool_settings_reject_invalid_values(monkeypatch, env_name, bad_value):
    monkeypatch.setenv(env_name, bad_value)
    with pytest.raises(ValueError, match=env_name):
        Settings.from_env()


def test_prod_compose_db_pool_fits_under_max_connections(compose):
    services = compose["services"]
    db_cmd = " ".join(services["db"]["command"])
    max_conns = _compose_default_int(
        re.search(r"max_connections=(\$\{[^}]+\})", db_cmd).group(1)
    )
    api_cmd = " ".join(services["api"]["command"])
    api_workers = _compose_default_int(
        re.search(r"--workers\s+(\$\{[^}]+\})", api_cmd).group(1)
    )
    api_env = services["api"]["environment"]
    worker_env = services["worker"]["environment"]
    api_pool = _compose_default_int(api_env["DB_POOL_SIZE"])
    api_overflow = _compose_default_int(api_env["DB_MAX_OVERFLOW"])
    worker_pool = _compose_default_int(worker_env["DB_POOL_SIZE"])
    worker_overflow = _compose_default_int(worker_env["DB_MAX_OVERFLOW"])

    # Leave headroom for backup, migrations, and PostgreSQL superuser_reserved_connections (3).
    total_default = api_workers * (api_pool + api_overflow) + (worker_pool + worker_overflow)
    assert total_default + 10 < max_conns
    # Even scaling to 8 workers with default pool bounds stays below max_connections.
    assert 8 * (api_pool + api_overflow) + (worker_pool + worker_overflow) + 5 < max_conns

    # Dev compose also passes pool bounds to api and worker.
    dev_services = yaml.safe_load((ROOT / "docker-compose.yml").read_text(encoding="utf-8"))[
        "services"
    ]
    pool_vars = {"DB_POOL_SIZE", "DB_MAX_OVERFLOW", "DB_POOL_TIMEOUT", "DB_POOL_RECYCLE"}
    for name in ("api", "worker"):
        assert pool_vars <= set(dev_services[name]["environment"]), name


def test_caddyfile_and_entrypoint_support_empty_acme_email():
    caddyfile = (ROOT / "deploy/Caddyfile").read_text(encoding="utf-8")
    active_lines = [
        line.strip()
        for line in caddyfile.splitlines()
        if line.strip() and not line.strip().startswith("#")
    ]
    assert not any(line.startswith("email ") for line in active_lines)
    assert active_lines[0] == "{$DOMAIN} {"

    entrypoint_bytes = (ROOT / "deploy/caddy-entrypoint.sh").read_bytes()
    assert b"\r\n" not in entrypoint_bytes
    entrypoint = entrypoint_bytes.decode("utf-8")
    assert "ACME_EMAIL" in entrypoint
    assert "email {$ACME_EMAIL}" in entrypoint
    assert "exec caddy run" in entrypoint

    web_dockerfile = (ROOT / "deploy/web.Dockerfile").read_text(encoding="utf-8")
    assert "caddy-entrypoint.sh" in web_dockerfile
    assert "ENTRYPOINT" in web_dockerfile


def test_backup_script_and_compose_healthcheck(compose):
    backup_bytes = (ROOT / "deploy/backup.sh").read_bytes()
    assert b"\r\n" not in backup_bytes
    script = backup_bytes.decode("utf-8")
    assert "touch /backups/.last_ok" in script
    assert "BACKUP_RETRY_SECONDS:-300" in script

    healthcheck = compose["services"]["backup"]["healthcheck"]
    cmd = " ".join(healthcheck["test"])
    assert "/backups/.last_ok" in cmd
    assert "BACKUP_INTERVAL_SECONDS" in cmd


def test_caddyfile_forwards_remote_host_for_auth_rate_limiting(compose):
    caddyfile = (ROOT / "deploy/Caddyfile").read_text(encoding="utf-8")
    assert "/api/v1/auth/login" in caddyfile
    assert "/api/v1/auth/register" in caddyfile
    assert "header_up X-Forwarded-For {remote_host}" in caddyfile
    active_lines = [
        line.strip()
        for line in caddyfile.splitlines()
        if line.strip() and not line.strip().startswith("#")
    ]
    assert not any("/docs" in line or "/openapi.json" in line for line in active_lines)
    assert compose["services"]["api"]["environment"]["TRUST_PROXY_HEADERS"] == "1"
    health_cmd = " ".join(compose["services"]["backup"]["healthcheck"]["test"])
    assert "date -r" not in health_cmd
    assert "find /backups -maxdepth 1 -name .last_ok -mmin" in health_cmd


def test_backup_healthcheck_uses_busybox_portable_command(compose):
    health_cmd = " ".join(compose["services"]["backup"]["healthcheck"]["test"])
    assert "date -r" not in health_cmd
    assert "stat -c" not in health_cmd
    assert "find" in health_cmd
    assert "-mmin" in health_cmd
    assert "/backups/.last_ok" in health_cmd
    assert "BACKUP_INTERVAL_SECONDS" in health_cmd
