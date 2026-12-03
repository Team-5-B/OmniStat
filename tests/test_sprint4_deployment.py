"""Task 9.1: hosting configuration checks (Docker, env vars, startup check)."""
from pathlib import Path
import importlib.util
import re

ROOT = Path(__file__).resolve().parents[1]


def load_check():
    spec = importlib.util.spec_from_file_location("production_check", ROOT / "deploy/production_check.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


check = load_check()
GOOD_SECRET = "x" * 48


def test_valid_managed_postgres_settings_pass():
    for url in ("postgresql://u:p@db.example.com:5432/omnistat?sslmode=require",
                "postgres://u:p@10.0.0.5/omnistat"):
        assert check.production_settings_errors({"JWT_SECRET_KEY": GOOD_SECRET, "DATABASE_URL": url}) == []


def test_missing_short_or_placeholder_secret_rejected():
    url = "postgresql://u:p@db:5432/omnistat"
    for secret in (None, "", "short", "replace-with-a-secure-random-secret-of-32-or-more-characters"):
        env = {"DATABASE_URL": url}
        if secret is not None:
            env["JWT_SECRET_KEY"] = secret
        assert len(check.production_settings_errors(env)) == 1, secret


def test_missing_or_invalid_database_url_rejected():
    for url in (None, "", "sqlite:///omnistat.db", "postgresql:///no-host", "not a url"):
        env = {"JWT_SECRET_KEY": GOOD_SECRET}
        if url is not None:
            env["DATABASE_URL"] = url
        assert len(check.production_settings_errors(env)) == 1, url


def test_dockerfile_runs_check_as_non_root_with_healthcheck():
    docker = (ROOT / "Dockerfile").read_text()
    assert re.search(r"^FROM python:3\.\d+-slim", docker, re.M)
    assert re.search(r"^USER omnistat$", docker, re.M)
    assert "HEALTHCHECK" in docker and "/health" in docker
    cmd = docker[docker.index("CMD ["):]
    assert cmd.index("deploy/production_check.py") < cmd.index("uvicorn backend.main:app")
    assert "${PORT:-8000}" in cmd
    # Migrations are an explicit release step, never run on container start.
    assert "migrate_sprint4.py --apply" not in cmd


def test_env_example_documents_every_variable_the_app_reads():
    example = (ROOT / ".env.example").read_text()
    names = set(re.findall(r"^([A-Z_]+)=", example, re.M))
    read_by_app = set()
    for path in [*(ROOT / "backend").glob("*.py"), ROOT / "deploy/production_check.py"]:
        read_by_app |= set(re.findall(r"""(?:getenv|env\.get|environ\.get)\(\s*["']([A-Z_]+)["']""", path.read_text()))
    missing = read_by_app - names - {"DB_NAME"}  # DB_NAME is the local-only fallback, documented in a comment
    assert not missing, missing
    assert "DB_NAME" in example
    assert "replace-with-" in example  # placeholder only, never a real secret


def test_secrets_are_kept_out_of_the_image():
    ignore = (ROOT / ".dockerignore").read_text().split()
    assert ".env" in ignore and ".env.*" in ignore and "!.env.example" in ignore


def test_local_compose_binds_to_localhost_and_needs_secrets():
    compose = (ROOT / "compose.sprint4.yml").read_text()
    assert '"127.0.0.1:8000:8000"' in compose
    assert "${LOCAL_PG_PASSWORD:?" in compose and "${JWT_SECRET_KEY:?" in compose
    assert "5432:5432" not in compose  # database is not published to the host


def test_product_links_router_registered_before_static_mount():
    main = (ROOT / "backend/main.py").read_text()
    assert main.index("app.include_router(product_linking_router)") < main.index('app.mount("/",')
