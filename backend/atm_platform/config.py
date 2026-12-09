from datetime import date

from pydantic_settings import BaseSettings, SettingsConfigDict

class Settings(BaseSettings):
    """Platform settings. Every field can be set with an ATM_* environment
    variable (e.g. ATM_DATABASE_URL) or in a .env file."""

    model_config = SettingsConfigDict(env_prefix="ATM_", env_file=".env", extra="ignore")

    # Amounts are stored in minor units (cents) of this currency.
    currency: str = "KES"
    # Used for display, alert messages and the simulator's local demand patterns.
    timezone: str = "Africa/Nairobi"

    database_url: str = "sqlite:///./atm_platform.db"
    cors_origins: list[str] = ["http://localhost:5173"]

    # Operator sessions end after this long idle, and after this long at most.
    session_idle_minutes: int = 60
    session_max_hours: int = 12
    # Send the session cookie only over HTTPS. Browsers treat http://localhost
    # as secure, so this can stay on in development; turn it off only for
    # plain-HTTP test setups on other hosts.
    cookie_secure: bool = True
    # Lock an account for a while after this many failed sign-ins in a row.
    login_max_failures: int = 5
    login_lockout_minutes: int = 15

    # An ATM is considered offline after this long without any event.
    offline_after_seconds: int = 300
    # Raise a low-cash alert below this fraction of cassette capacity.
    low_cash_ratio: float = 0.2
    # Raise a cash-out alert when the predicted cash-out is within this many hours.
    cashout_warning_hours: float = 24.0
    # How much withdrawal history the forecaster uses.
    forecast_history_days: int = 56
    # Public holiday rules for demand forecasting: "KE" for Kenya, or "" for none.
    holiday_country: str = "KE"
    # Extra gazetted holidays (e.g. Idd-ul-Fitr), as a JSON list of dates:
    # ATM_EXTRA_HOLIDAYS='["2026-03-20"]'
    extra_holidays: list[date] = []
    # Month-end salary window, inclusive, wrapping into the next month.
    payday_start_day: int = 25
    payday_end_day: int = 2
    # Below this much cash an ATM can't serve most withdrawals; those periods
    # are left out of forecast training. Default KES 5,000.
    out_of_cash_below_cents: int = 500_000
    # Fitted demand models are reused for this long; cash projections always
    # use the latest cash on hand. 0 refits on every request.
    forecast_refit_minutes: int = 15
    # Days between cash replenishments, used for the recommended load.
    replenishment_cycle_days: int = 7
    # Recommended loads are rounded up to this amount (cents). Default KES 10,000.
    load_rounding_cents: int = 1_000_000
    # How often the alert engine runs. 0 disables the background loop.
    alert_check_interval_seconds: int = 30
    # Reject events stamped further than this into the future (clock skew).
    max_clock_skew_seconds: int = 300
