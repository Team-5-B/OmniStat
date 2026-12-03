"""Validate required production secrets before starting the hosted app."""
import os
import sys
from urllib.parse import urlsplit


def production_settings_errors(env=None):
    env = env or os.environ
    errors = []
    secret = env.get("JWT_SECRET_KEY", "")
    if len(secret) < 32 or secret.startswith("replace-with-"):
        errors.append("JWT_SECRET_KEY must be a random secret of at least 32 characters")
    url = env.get("DATABASE_URL", "")
    parsed = urlsplit(url)
    if parsed.scheme not in ("postgres", "postgresql") or not parsed.hostname:
        errors.append("DATABASE_URL must be a valid managed PostgreSQL connection string")
    return errors


if __name__ == "__main__":
    problems = production_settings_errors()
    for problem in problems:
        print(f"CONFIG ERROR: {problem}", file=sys.stderr)
    if problems:
        sys.exit(1)
    print("Production environment validation passed")
