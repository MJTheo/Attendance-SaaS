import time

import pyotp
from supabase import Client

from app.repositories.users import UsersRepository


class OrgAlreadyProvisionedError(Exception):
    pass


class MissingEmailClaimError(Exception):
    pass


class InvalidAccessCodeError(Exception):
    pass


class TooManyAttemptsError(Exception):
    pass


# Wrong access codes across all callers in the last hour. A 6-digit code with
# 13 valid values can be guessed by brute force, and anyone can make a
# Supabase account, so the budget is global rather than per user: 20 wrong
# guesses an hour makes guessing hopeless, and costs real users nothing (a
# mistyped code or two). The price is that someone can use the budget up and
# pause signups for an hour; signup is rare and gated, so that is accepted.
# shortcut: per-process memory, so it resets on restart and isn't shared
# between instances; move it to the database if you run more than one.
MAX_WRONG_CODES_PER_HOUR = 20
_wrong_code_times: list[float] = []


class AuthService:
    """Provisions the org + admin profile row after Supabase Auth has already
    created the underlying auth identity. Always constructed with the
    service-role client — see get_service_role_client for why."""

    def __init__(self, service_client: Client, signup_totp_secret: str):
        self._client = service_client
        self._totp = pyotp.TOTP(signup_totp_secret)

    def signup_organization(
        self, user_id: str, email: str | None, org_name: str, admin_name: str, access_code: str
    ) -> dict:
        # valid_window=6 accepts a code up to ~3 minutes old (or new) on either
        # side of now (each step is 30s) — wide enough that a code can be
        # handed to someone else without both parties acting within 30s, while
        # still expiring on a short enough horizon to matter as a gate.
        now = time.monotonic()
        _wrong_code_times[:] = [t for t in _wrong_code_times if now - t < 3600]
        if len(_wrong_code_times) >= MAX_WRONG_CODES_PER_HOUR:
            raise TooManyAttemptsError()
        if not self._totp.verify(access_code, valid_window=6):
            _wrong_code_times.append(now)
            raise InvalidAccessCodeError()

        if not email:
            raise MissingEmailClaimError()

        if UsersRepository(self._client).get_profile(user_id) is not None:
            raise OrgAlreadyProvisionedError()

        response = self._client.rpc(
            "create_organization_with_admin",
            {
                "org_name": org_name,
                "admin_id": user_id,
                "admin_name": admin_name,
                "admin_email": email,
            },
        ).execute()
        return response.data[0]
