"""
Service configuration.

Fail-closed rule (the single most important line in this file):
the analyser refuses to start if AGENT_RDS_DSN_RO points at a superuser/admin role.
The read-only boundary is the DB role, not the SQL guard — so if the DSN is a
superuser, every downstream safety claim in the design is void. We check the role
name statically here and re-verify `SHOW is_superuser` / read-only at connection
time in app/db/readonly.py.
"""
from __future__ import annotations

from urllib.parse import urlparse

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

# Role names that must never be used for the analysis (read) connection.
_FORBIDDEN_RO_ROLES = {"postgres", "rdsadmin", "admin", "itarang_admin", "root"}


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # Databases
    agent_rds_dsn_ro: str = Field(..., alias="AGENT_RDS_DSN_RO")
    agent_ops_dsn: str = Field(..., alias="AGENT_OPS_DSN")
    iot_database_url: str | None = Field(default=None, alias="IOT_DATABASE_URL")

    # Kernel executor
    kernel_executor_url: str = Field(default="http://127.0.0.1:8099", alias="KERNEL_EXECUTOR_URL")

    # LLM
    openai_api_key: str = Field(..., alias="OPENAI_API_KEY")
    analyser_openai_model: str = Field(default="gpt-4o-mini", alias="ANALYSER_OPENAI_MODEL")

    # S3
    aws_s3_bucket: str = Field(..., alias="AWS_S3_BUCKET")
    aws_region: str = Field(default="ap-south-1", alias="AWS_REGION")
    s3_artifact_prefix: str = Field(default="analysis-runs", alias="S3_ARTIFACT_PREFIX")

    # Service auth
    analyser_service_token: str = Field(..., alias="ANALYSER_SERVICE_TOKEN")

    # Limits
    max_loops: int = Field(default=8, alias="MAX_LOOPS")
    max_rows_per_query: int = Field(default=50_000, alias="MAX_ROWS_PER_QUERY")
    max_cell_runtime_seconds: int = Field(default=120, alias="MAX_CELL_RUNTIME_SECONDS")

    def validate_readonly_dsn(self) -> None:
        """Static fail-closed check on the read DSN's role name."""
        parsed = urlparse(self.agent_rds_dsn_ro)
        user = (parsed.username or "").lower()
        if not user:
            raise RuntimeError("AGENT_RDS_DSN_RO has no username — refusing to start.")
        if user in _FORBIDDEN_RO_ROLES:
            raise RuntimeError(
                f"AGENT_RDS_DSN_RO uses role '{user}', which is a privileged/admin role. "
                "The analyser must connect with a dedicated read-only role "
                "(see sql/002_harden_readonly_role.sql). Refusing to start."
            )


_settings: Settings | None = None


def get_settings() -> Settings:
    global _settings
    if _settings is None:
        s = Settings()  # type: ignore[call-arg]
        s.validate_readonly_dsn()
        _settings = s
    return _settings
