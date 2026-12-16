"""Sprint 10 hardening: production refuses the published development secrets."""
import pytest
from pydantic import ValidationError

from app.core.config import DEV_SECRETS, Settings

STRONG = {"JWT_SECRET": "j" * 48, "SIGNED_URL_SECRET": "s" * 48, "MINIO_SECRET_KEY": "m" * 24}


def test_development_keeps_working_with_dev_defaults():
    assert Settings(_env_file=None, ENVIRONMENT="development").JWT_SECRET == DEV_SECRETS["JWT_SECRET"]


@pytest.mark.parametrize("name", sorted(DEV_SECRETS))
def test_production_rejects_each_dev_secret(name):
    with pytest.raises(ValidationError, match=name):
        Settings(_env_file=None, ENVIRONMENT="production", **{**STRONG, name: DEV_SECRETS[name]})


def test_production_rejects_a_short_jwt_secret_and_accepts_strong_ones():
    with pytest.raises(ValidationError, match="shorter than 32"):
        Settings(_env_file=None, ENVIRONMENT="production", **{**STRONG, "JWT_SECRET": "short"})
    assert Settings(_env_file=None, ENVIRONMENT="production", **STRONG).ENVIRONMENT == "production"
