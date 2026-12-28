from fastapi import APIRouter, Depends, HTTPException, status
from supabase import Client

from app.config import get_settings
from app.core.security import CurrentUser, decode_current_user
from app.dependencies import get_service_role_client, get_user_client, require_profile
from app.repositories.organizations import OrganizationsRepository
from app.repositories.shifts import ShiftsRepository
from app.repositories.users import UsersRepository
from app.schemas.auth import Me, SignupRequest, UserProfile
from app.services.auth_service import (
    AuthService,
    InvalidAccessCodeError,
    MissingEmailClaimError,
    OrgAlreadyProvisionedError,
    TooManyAttemptsError,
)
from app.services.shifts_service import resolve_shift

router = APIRouter(prefix="/auth", tags=["auth"])


@router.post("/signup", response_model=UserProfile, status_code=status.HTTP_201_CREATED)
def signup(payload: SignupRequest, current_user: CurrentUser = Depends(decode_current_user)):
    """Provisions a new org + first admin for an already-authenticated Supabase
    identity. The frontend must call supabase.auth.signUp() first to create
    the auth identity and obtain the access token sent here."""
    settings = get_settings()
    service_client = get_service_role_client()
    auth_service = AuthService(service_client, settings.signup_totp_secret)
    try:
        auth_service.signup_organization(
            user_id=current_user.id,
            email=current_user.email,
            org_name=payload.org_name,
            admin_name=payload.admin_name,
            access_code=payload.access_code,
        )
    except InvalidAccessCodeError as exc:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Invalid access code") from exc
    except TooManyAttemptsError as exc:
        raise HTTPException(
            status.HTTP_429_TOO_MANY_REQUESTS, "Too many wrong access codes recently — try again later"
        ) from exc
    except MissingEmailClaimError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Token has no email claim") from exc
    except OrgAlreadyProvisionedError as exc:
        raise HTTPException(
            status.HTTP_409_CONFLICT, "This account is already part of an organization"
        ) from exc

    profile = UsersRepository(service_client).get_profile(current_user.id)
    return profile


@router.get("/me", response_model=Me)
def get_me(profile: dict = Depends(require_profile), user_client: Client = Depends(get_user_client)):
    org = OrganizationsRepository(user_client).get(profile["org_id"])
    return {
        **profile,
        "org_name": org["name"],
        "org_plan": org["plan"],
        "org_timezone": org["timezone"],
        "org_working_days": org["working_days"],
        "shift": resolve_shift(ShiftsRepository(user_client).get_assignment(profile["id"])),
    }
