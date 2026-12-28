from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    # Reserved for future direct-Postgres needs (e.g. migration tooling); the
    # app itself talks to Supabase over its REST/PostgREST API, not this URL.
    # Optional so deployments without it still start; an existing .env that
    # sets it is still accepted.
    database_url: str | None = None

    supabase_url: str
    supabase_secret_key: str
    supabase_publishable_key: str

    environment: str = "development"
    api_port: int = 8000
    cors_origins: str = "http://localhost:5173"
    # Used to build the redirect link in staff-invite emails. Must also be
    # added to the Supabase project's Auth > URL Configuration allow-list,
    # or Supabase silently ignores it and falls back to the Site URL.
    frontend_url: str = "http://localhost:5173"
    # Standard crontab syntax, including its day-of-week numbering (Sunday =
    # 0, so "1" = Monday) — see app.jobs.schedule.crontab_trigger.
    report_schedule_cron: str = "0 6 * * 1"
    # Runs shortly after midnight UTC to finalize the day that just ended:
    # flags still-open attendance records missed_clockout, auto-creates
    # absent records for no-shows. See app.jobs.closeout.
    daily_closeout_cron: str = "10 0 * * *"
    # TOTP seed (base32) required to create a new organization via /auth/signup.
    # The valid code rotates every 30s, same mechanism as an authenticator app
    # — nothing static for the frontend to leak. Generate with
    # `python -c "import pyotp; print(pyotp.random_base32())"`.
    signup_totp_secret: str

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8")

    @property
    def cors_origin_list(self) -> list[str]:
        return [origin.strip() for origin in self.cors_origins.split(",") if origin.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()
