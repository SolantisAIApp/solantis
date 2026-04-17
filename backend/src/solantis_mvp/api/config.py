from pydantic import Field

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

    @property
    def cors_origins_list(self) -> list[str]:
        """Parse CORS origins from comma-separated string."""
        return [origin.strip() for origin in self.cors_origins.split(',')]


settings = ApiSettings()  # type: ignore[call-arg]
