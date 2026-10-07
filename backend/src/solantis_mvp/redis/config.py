"""Connection settings for a Redis client."""

from pydantic import BaseModel


class RedisSettings(BaseModel):
    redis_url: str  # will be read from env
    redis_client_name: str = 'lg-app'
    max_connections: int = 25
    ttl_seconds: int  # TTL in seconds
    decode_responses: bool = True
    refresh_on_read: bool = False  # don't extend the lifespan when read
