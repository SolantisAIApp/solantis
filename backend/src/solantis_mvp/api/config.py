from pydantic import Field

from solantis_mvp.config import Env
from solantis_mvp.config import Settings as BaseSettings


class ApiSettings(BaseSettings):
    # CORS configuration
    cors_origins: str = Field(
        default='http://localhost:3000',
        alias='CORS_ORIGINS',
    )
    cors_origin_regex: str | None = Field(
        default=None,
        alias='CORS_ORIGIN_REGEX',
    )

    # ECS service names for autoscaling — only set in staging/prod
    ecs_cluster: str = Field(default='', alias='ECS_CLUSTER')
    ecs_graph_service: str = Field(default='', alias='ECS_GRAPH_SERVICE')
    ecs_notebook_service: str = Field(default='', alias='ECS_NOTEBOOK_SERVICE')

    # Origin gate + rate limits. None derives the value from app_env,
    # leaving local dev unrestricted unless RATE_LIMIT_ENABLED is set.
    rate_limit_enabled: bool | None = Field(
        default=None,
        alias='RATE_LIMIT_ENABLED',
    )

    # Per-second and per-minute request caps, all env-configurable.
    # 1/s brakes bursts no human produces; 10/min per IP sits above
    # 3/min per user so a shared network isn't throttled by one person.
    ip_requests_per_second: int = Field(
        default=1, alias='IP_REQUESTS_PER_SECOND'
    )
    ip_requests_per_minute: int = Field(
        default=10, alias='IP_REQUESTS_PER_MINUTE'
    )
    # 3/min leaves room to cancel a run and resubmit within the minute
    user_requests_per_minute: int = Field(
        default=3, alias='USER_REQUESTS_PER_MINUTE'
    )

    # Daily caps, env-configurable. These count accepted runs rather
    # than requests, so only work that costs money spends the budget;
    # request volume is already bounded by the per-minute caps above.
    # 10/user is ~$10 at the $1 per-run target, 30/IP lets a shared
    # office reach it, 15 global bounds worst-case daily spend.
    ip_runs_per_day: int = Field(default=30, alias='IP_RUNS_PER_DAY')
    user_runs_per_day: int = Field(default=10, alias='USER_RUNS_PER_DAY')
    global_runs_per_day: int = Field(default=15, alias='GLOBAL_RUNS_PER_DAY')

    @property
    def cors_origins_list(self) -> list[str]:
        """Parse CORS origins from comma-separated string."""
        return [origin.strip() for origin in self.cors_origins.split(',')]

    @property
    def limits_enforced(self) -> bool:
        """Enforce outside local unless explicitly overridden."""
        if self.rate_limit_enabled is not None:
            return self.rate_limit_enabled
        return self.app_env != Env.local

    @property
    def docs_enabled(self) -> bool:
        """Serve Swagger/ReDoc/OpenAPI only in local development."""
        return self.app_env == Env.local


settings = ApiSettings()  # type: ignore[call-arg]
