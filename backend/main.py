import os
import operational_checks
from product_summary import router as product_summary_router
from contextlib import asynccontextmanager
from uuid import UUID

from dotenv import load_dotenv
from fastapi import Depends, FastAPI, HTTPException, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.exceptions import RequestValidationError
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.responses import JSONResponse
from account_deletion_api import router as deletion_router, deletion_lifespan
from apple_credentials_api import router as apple_credentials_router
from vehicle_api import router as vehicle_router
from vehicle_reference_api import router as vehicle_reference_router
from device_api import router as device_router
from native_push_api import router as native_push_router
from contact_api import router as contact_router
from agent_api import router as agent_router
from chat_ads_api import router as chat_ads_router
from native_push_worker import native_lifespan
from deletion_gate import IdentityUnavailable

load_dotenv()

from models import (
    CarConnection,
    CarPlayVehicleBindingRequest,
    CarDisconnectRequest,
    CarPlaySetupResponse,
    CarPlaySetupStatusRequest,
    CarHistoryResponse,
    CarStatusResponse,
    ChatRequest,
    CreateFamilyAddressRequest,
    CreateFamilyRequest,
    FamilyMemberResponse,
    FamilyAddressResolveRequest,
    FamilyAddressResolveResponse,
    FamilyAddressUpdateRequest,
    FamilyAddressUpdateResponse,
    FamilyResponse,
    FamilyCodeRegenerateRequest,
    FamilyCodeResponse,
    FamilyRoleUpdateRequest,
    JoinFamilyAddressConfirmationRequest,
    JoinFamilyAddressRequest,
    JoinFamilyCodeRequest,
    JoinFamilyCompleteRequest,
    JoinFamilyNameRequest,
    PushConfigResponse,
    PushSubscriptionRemoveRequest,
    PushSubscriptionRequest,
    ReservationCancelRequest,
    ReservationIntervalRequest,
    ReservationResponse,
    ReservationUpdateRequest,
)
from database import (
    init_db,
)
from car_service import (
    CarStatusError,
    CarTransitionError,
    connect_user,
    disconnect_user,
    get_car_status,
)
from history_service import CarHistoryError, get_car_history
from chat_service import ChatError, get_chat_history, process_chat_message
from carplay_setup_service import (
    CarPlaySetupError,
    prepare_carplay_setup,
    update_carplay_setup_status,
)
from auth_service import get_authenticated_supabase_user, get_current_user
from family_creation_service import (
    FamilyCreationError,
    create_family_for_auth_user,
    resolve_create_family_address,
)
from family_service import (
    FamilyProfileError,
    get_family_for_current_user,
    regenerate_code_for_current_user,
    resolve_family_address_for_current_user,
    set_family_member_role,
    update_family_address_for_current_user,
)
from identity import AuthenticatedSupabaseUser, CurrentUser
from join_family_service import (
    JoinFamilyError,
    complete_join_family,
    confirm_join_family_address,
    start_join_family,
    submit_join_family_address,
    submit_join_family_code,
    submit_join_family_name,
)
from reservation_service import (
    ReservationCenterError,
    cancel_reservation_for_current_user,
    create_reservation_for_current_user,
    list_reservations,
    update_reservation_for_current_user,
)
from push_service import (
    PushServiceError,
    get_public_push_config,
    register_push_subscription,
    unregister_push_subscription,
)

def _environment_flag_is_true(name: str) -> bool:
    return os.getenv(name, "").strip().lower() == "true"


def _cors_allowed_origins() -> list[str]:
    origins = []
    for configured_origin in os.getenv("CORS_ALLOWED_ORIGINS", "").split(","):
        origin = configured_origin.strip()
        if not origin:
            continue
        if "*" in origin:
            raise RuntimeError("CORS_ALLOWED_ORIGINS must not contain wildcards")
        if origin not in origins:
            origins.append(origin)
    return origins


@asynccontextmanager
async def app_lifespan(app):
    if os.getenv("FCA_DEV_ROLE_CHECK") and os.getenv("FCA_ENVIRONMENT") == "development":
        from database import pool
        operational_checks.verify_dev_pool(pool)
    async with deletion_lifespan(app), native_lifespan(app):
        yield


app = FastAPI(lifespan=app_lifespan)
app.include_router(operational_checks.router)
app.include_router(product_summary_router)
app.include_router(deletion_router)
app.include_router(apple_credentials_router)
app.include_router(vehicle_router)
app.include_router(vehicle_reference_router)
app.include_router(device_router)
app.include_router(native_push_router)
app.include_router(contact_router)
app.include_router(agent_router)
app.include_router(chat_ads_router)
from ai_consent_api import router as ai_consent_router
app.include_router(ai_consent_router)
if os.getenv("FCA_BILLING_API_ENABLED") == "1":
    from billing_api import PrivateBilling, router as billing_router
    app.include_router(billing_router)
    app.add_middleware(PrivateBilling)
if os.getenv("FCA_BILLING_WEBHOOKS_ENABLED") == "1":
    from revenuecat_webhook import router as revenuecat_webhook_router
    app.include_router(revenuecat_webhook_router)
from account_deletion_api import DeletionProtocolMiddleware
app.add_middleware(DeletionProtocolMiddleware)


@app.exception_handler(IdentityUnavailable)
async def identity_unavailable(request, exc):
    return JSONResponse(status_code=403, content={'detail': {
        'code': 'ACCOUNT_UNAVAILABLE',
        'message': 'החשבון אינו זמין או נמצא בתהליך מחיקה.',
    }})


@app.exception_handler(RequestValidationError)
async def safe_disconnect_validation_error(request, exc):
    if request.url.path.startswith('/api/native-push/'):
        return JSONResponse(status_code=422, content={'detail': {'code': 'INVALID_NATIVE_PUSH_REQUEST'}})
    if request.url.path in ("/car/connect", "/car/disconnect"):
        # Never serialize non-finite inputs or echo the credential/body.
        return JSONResponse(status_code=422, content={
            "detail": "Invalid disconnect request" if request.url.path == "/car/disconnect" else "Invalid connect request"
        })
    return await request_validation_exception_handler(request, exc)

app.add_middleware(
    CORSMiddleware,
    allow_origins=_cors_allowed_origins(),
    allow_credentials=False,
    allow_methods=["GET", "POST", "PATCH"],
    allow_headers=["Authorization", "Content-Type"],
    expose_headers=["Retry-After"],
)

if _environment_flag_is_true("RUN_DB_INIT"):
    init_db()


@app.get("/")
def home():
    return {"message": "Family Car Agent is running"}


@app.get("/api/me", status_code=200)
def get_me(current_user: CurrentUser = Depends(get_current_user)):
    return {
        "user_id": current_user.user_id,
        "name": current_user.name,
        "family_id": current_user.family_id,
        "carplay_setup_status": current_user.carplay_setup_status,
    }


def _raise_family_profile_error(error):
    headers = None
    detail = {"code": error.code, "message": error.message}
    if getattr(error, "retry_after_seconds", None) is not None:
        headers = {"Retry-After": str(error.retry_after_seconds)}
        detail["retry_after_seconds"] = error.retry_after_seconds
    raise HTTPException(
        status_code=error.status_code,
        detail=detail,
        headers=headers,
    ) from error


@app.get("/api/family", response_model=FamilyResponse, status_code=200)
def get_family(current_user: CurrentUser = Depends(get_current_user)):
    try:
        return get_family_for_current_user(current_user)
    except FamilyProfileError as error:
        _raise_family_profile_error(error)


@app.post("/api/family/code/regenerate", response_model=FamilyCodeResponse)
def regenerate_current_family_code(
    request: FamilyCodeRegenerateRequest,
    current_user: CurrentUser = Depends(get_current_user),
):
    try:
        return regenerate_code_for_current_user(current_user)
    except FamilyProfileError as error:
        _raise_family_profile_error(error)


@app.patch(
    "/api/family/members/{member_ref}/role",
    response_model=FamilyMemberResponse,
    status_code=200,
)
def set_family_role(
    member_ref: UUID,
    request: FamilyRoleUpdateRequest,
    current_user: CurrentUser = Depends(get_current_user),
):
    try:
        return set_family_member_role(current_user, member_ref, request.role)
    except FamilyProfileError as error:
        _raise_family_profile_error(error)


@app.post(
    "/api/family/address/resolve",
    response_model=FamilyAddressResolveResponse,
    status_code=200,
)
def resolve_current_family_address(
    request: FamilyAddressResolveRequest,
    current_user: CurrentUser = Depends(get_current_user),
):
    try:
        return resolve_family_address_for_current_user(current_user, request.home_address)
    except FamilyProfileError as error:
        _raise_family_profile_error(error)


@app.patch(
    "/api/family/address",
    response_model=FamilyAddressUpdateResponse,
    status_code=200,
)
def update_current_family_address(
    request: FamilyAddressUpdateRequest,
    current_user: CurrentUser = Depends(get_current_user),
):
    try:
        return update_family_address_for_current_user(current_user, request.resolution_token)
    except FamilyProfileError as error:
        _raise_family_profile_error(error)


def _raise_reservation_center_error(error):
    raise HTTPException(
        status_code=error.status_code,
        detail={"code": error.code, "message": error.message,
                **({'vehicles': error.vehicles} if error.vehicles is not None else {})},
    ) from error


def _raise_push_error(error):
    raise HTTPException(
        status_code=error.status_code,
        detail={"code": error.code, "message": error.message},
    ) from error


def _raise_car_transition_error(error):
    raise HTTPException(
        status_code=error.status_code,
        detail={"code": error.code, "message": error.message},
        headers={"Retry-After": str(error.retry_after_seconds)},
    ) from error


@app.get("/api/push/config", response_model=PushConfigResponse, status_code=200)
def push_config(current_user: CurrentUser = Depends(get_current_user)):
    try:
        return get_public_push_config(current_user)
    except PushServiceError as error:
        _raise_push_error(error)


@app.post("/api/push/subscriptions", status_code=200)
def register_push(
    request: PushSubscriptionRequest,
    current_user: CurrentUser = Depends(get_current_user),
):
    try:
        return register_push_subscription(current_user, request)
    except PushServiceError as error:
        _raise_push_error(error)


@app.post("/api/push/subscriptions/remove", status_code=200)
def unregister_push(
    request: PushSubscriptionRemoveRequest,
    current_user: CurrentUser = Depends(get_current_user),
):
    try:
        return unregister_push_subscription(current_user, request.endpoint, request.generation)
    except PushServiceError as error:
        _raise_push_error(error)


@app.get("/api/reservations", response_model=list[ReservationResponse], status_code=200)
def get_reservations(
    time: str | None = None,
    scope: str = "all",
    current_user: CurrentUser = Depends(get_current_user),
    range_start: str | None = None,
    range_end: str | None = None,
    vehicle_ref: str | None = None,
    member_ref: str | None = None,
):
    try:
        return list_reservations(current_user, time, scope, range_start=range_start,
                                 range_end=range_end, vehicle_ref=vehicle_ref, member_ref=member_ref)
    except ReservationCenterError as error:
        _raise_reservation_center_error(error)


@app.post("/api/reservations", response_model=ReservationResponse, status_code=201)
def create_reservation_route(
    request: ReservationIntervalRequest,
    current_user: CurrentUser = Depends(get_current_user),
):
    try:
        return create_reservation_for_current_user(
            current_user,
            request.start_time,
            request.end_time,
            **({'vehicle_ref': request.vehicle_ref} if 'vehicle_ref' in request.model_fields_set else {}),
        )
    except ReservationCenterError as error:
        _raise_reservation_center_error(error)


@app.patch("/api/reservations", response_model=ReservationResponse, status_code=200)
def update_reservation_route(
    request: ReservationUpdateRequest,
    current_user: CurrentUser = Depends(get_current_user),
):
    try:
        return update_reservation_for_current_user(
            current_user,
            request.original_start_time,
            request.original_end_time,
            request.start_time,
            request.end_time,
            **({'reservation_ref': request.reservation_ref} if request.reservation_ref is not None else {}),
            **({'vehicle_ref': request.vehicle_ref} if 'vehicle_ref' in request.model_fields_set else {}),
        )
    except ReservationCenterError as error:
        _raise_reservation_center_error(error)


@app.post("/api/reservations/cancel", status_code=200)
def cancel_reservation_route(
    request: ReservationCancelRequest,
    current_user: CurrentUser = Depends(get_current_user),
):
    try:
        return cancel_reservation_for_current_user(
            current_user,
            request.original_start_time,
            request.original_end_time,
            **({'reservation_ref': request.reservation_ref} if request.reservation_ref is not None else {}),
        )
    except ReservationCenterError as error:
        _raise_reservation_center_error(error)


def _raise_chat_error(error):
    headers = None
    if error.retry_after_seconds is not None:
        headers = {"Retry-After": str(error.retry_after_seconds)}
    raise HTTPException(
        status_code=error.status_code,
        detail=error.detail(),
        headers=headers,
    ) from error


@app.post("/api/chat", status_code=200)
def chat(
    request: ChatRequest,
    current_user: CurrentUser = Depends(get_current_user),
):
    try:
        return process_chat_message(
            request.request_id,
            request.message,
            current_user,
            **({"agent_protocol": request.agent_protocol} if request.agent_protocol else {}),
            **({"started_at":request.started_at,"recovery_protocol":request.recovery_protocol} if request.recovery_protocol or request.started_at else {}),
            **({"retry_failed_attempt":request.retry_failed_attempt} if request.retry_failed_attempt is not None else {}),
        )
    except ChatError as error:
        _raise_chat_error(error)


@app.get("/api/chat/history", status_code=200)
def chat_history(
    limit: int = 30,
    current_user: CurrentUser = Depends(get_current_user),
):
    return {"messages": get_chat_history(current_user, limit)}


@app.get("/api/car/status", response_model=CarStatusResponse, status_code=200)
def car_status(
    response: Response,
    current_user: CurrentUser = Depends(get_current_user),
):
    response.headers["Cache-Control"] = "no-store"
    try:
        status = get_car_status(current_user)
    except CarStatusError as error:
        raise HTTPException(
            status_code=error.status_code,
            detail={"code": error.code, "message": error.message},
        ) from error
    return {"status": status}


@app.patch('/api/carplay/vehicle')
def bind_carplay_vehicle(request: CarPlayVehicleBindingRequest, current_user: CurrentUser = Depends(get_current_user)):
    from database import set_carplay_vehicle_binding
    from vehicle_identity import VehicleIdentityError
    try:
        return set_carplay_vehicle_binding(current_user, request.vehicle_ref)
    except VehicleIdentityError as error:
        raise HTTPException(error.status_code, detail={'code': error.code, 'message': error.message}) from error


@app.get("/api/car/history", response_model=CarHistoryResponse, status_code=200)
def car_history(
    response: Response,
    current_user: CurrentUser = Depends(get_current_user),
    limit: int = 50,
    cursor: UUID | None = None,
    vehicle_ref: UUID | None = None,
    member_ref: UUID | None = None,
    from_datetime: str | None = None,
    to_datetime: str | None = None,
):
    response.headers["Cache-Control"] = "no-store"
    try:
        return get_car_history(current_user, limit=limit, cursor=cursor, vehicle_ref=vehicle_ref,
                               member_ref=member_ref, from_datetime=from_datetime, to_datetime=to_datetime)
    except CarHistoryError as error:
        raise HTTPException(
            status_code=error.status_code,
            detail={"code": error.code, "message": error.message},
        ) from error


@app.post(
    "/api/carplay/setup",
    response_model=CarPlaySetupResponse,
    status_code=200,
)
def setup_carplay(
    response: Response,
    current_user: CurrentUser = Depends(get_current_user),
):
    response.headers["Cache-Control"] = "no-store"
    try:
        setup = prepare_carplay_setup(current_user)
    except CarPlaySetupError as error:
        raise HTTPException(
            status_code=error.status_code,
            detail={"code": error.code, "message": error.message},
        ) from error

    return {
        "connection_code": setup.connection_code,
        "connect_shortcut_url": setup.connect_shortcut_url,
        "disconnect_shortcut_url": setup.disconnect_shortcut_url,
    }


@app.post("/api/carplay/setup/status", status_code=200)
def set_carplay_status(
    request: CarPlaySetupStatusRequest,
    current_user: CurrentUser = Depends(get_current_user),
):
    try:
        setup_status = update_carplay_setup_status(current_user, request.status)
    except CarPlaySetupError as error:
        raise HTTPException(
            status_code=error.status_code,
            detail={"code": error.code, "message": error.message},
        ) from error
    return {"carplay_setup_status": setup_status}


def _raise_family_creation_error(error):
    headers = None
    detail = {"code": error.code, "message": error.message}
    if getattr(error, "retry_after_seconds", None) is not None:
        headers = {"Retry-After": str(error.retry_after_seconds)}
        detail["retry_after_seconds"] = error.retry_after_seconds
    raise HTTPException(
        status_code=error.status_code,
        detail=detail,
        headers=headers,
    ) from error


def _raise_family_creation_server_error(error):
    raise HTTPException(
        status_code=500,
        detail={
            "code": "SERVER_ERROR",
            "message": "לא הצלחנו להשלים את הפעולה כרגע. נסו שוב בעוד רגע.",
        },
    ) from error


def _raise_join_family_error(error):
    headers = None
    if getattr(error, "retry_after_seconds", None) is not None:
        headers = {"Retry-After": str(error.retry_after_seconds)}
    raise HTTPException(
        status_code=error.status_code,
        detail=error.detail(),
        headers=headers,
    ) from error


def _raise_join_family_server_error(error):
    raise HTTPException(
        status_code=500,
        detail={
            "code": "SERVER_ERROR",
            "message": "לא הצלחנו להשלים את הפעולה כרגע. נסו שוב בעוד רגע.",
        },
    ) from error


@app.post("/api/onboarding/create-family/address", status_code=200)
def resolve_family_address(
    request: CreateFamilyAddressRequest,
    authenticated_user: AuthenticatedSupabaseUser = Depends(
        get_authenticated_supabase_user
    ),
):
    try:
        resolved = resolve_create_family_address(
            authenticated_user.auth_user_id,
            request.home_address,
        )
    except FamilyCreationError as error:
        _raise_family_creation_error(error)
    except Exception as error:
        _raise_family_creation_server_error(error)

    return {
        "normalized_address": resolved.normalized_address,
        "display_address": resolved.display_address,
        "resolution_token": resolved.resolution_token,
        "latitude": resolved.latitude,
        "longitude": resolved.longitude,
    }


@app.post("/api/onboarding/create-family", status_code=201)
def create_family(
    request: CreateFamilyRequest,
    authenticated_user: AuthenticatedSupabaseUser = Depends(
        get_authenticated_supabase_user
    ),
):
    try:
        return create_family_for_auth_user(
            auth_user_id=authenticated_user.auth_user_id,
            family_name=request.family_name,
            address_resolution_token=request.address_resolution_token,
            user_name=request.user_name,
            legal_acceptance={key: getattr(request, key) for key in ("legal_accepted", "terms_version", "privacy_version")},
        )
    except FamilyCreationError as error:
        _raise_family_creation_error(error)
    except Exception as error:
        _raise_family_creation_server_error(error)


@app.post("/api/onboarding/join-family/start", status_code=200)
def start_join(
    authenticated_user: AuthenticatedSupabaseUser = Depends(
        get_authenticated_supabase_user
    ),
):
    try:
        return start_join_family(authenticated_user.auth_user_id)
    except JoinFamilyError as error:
        _raise_join_family_error(error)
    except Exception as error:
        _raise_join_family_server_error(error)


@app.post("/api/onboarding/join-family/family-name", status_code=200)
def join_family_name(
    request: JoinFamilyNameRequest,
    authenticated_user: AuthenticatedSupabaseUser = Depends(
        get_authenticated_supabase_user
    ),
):
    try:
        return submit_join_family_name(
            authenticated_user.auth_user_id,
            request.family_name,
        )
    except JoinFamilyError as error:
        _raise_join_family_error(error)
    except Exception as error:
        _raise_join_family_server_error(error)


@app.post("/api/onboarding/join-family/address", status_code=200)
def join_family_address(
    request: JoinFamilyAddressRequest,
    authenticated_user: AuthenticatedSupabaseUser = Depends(
        get_authenticated_supabase_user
    ),
):
    try:
        return submit_join_family_address(
            authenticated_user.auth_user_id,
            request.home_address,
        )
    except JoinFamilyError as error:
        _raise_join_family_error(error)
    except Exception as error:
        _raise_join_family_server_error(error)


@app.post("/api/onboarding/join-family/address-confirmation", status_code=200)
def join_family_address_confirmation(
    request: JoinFamilyAddressConfirmationRequest,
    authenticated_user: AuthenticatedSupabaseUser = Depends(
        get_authenticated_supabase_user
    ),
):
    try:
        return confirm_join_family_address(
            authenticated_user.auth_user_id,
            request.confirmed,
        )
    except JoinFamilyError as error:
        _raise_join_family_error(error)
    except Exception as error:
        _raise_join_family_server_error(error)


@app.post("/api/onboarding/join-family/code", status_code=200)
def join_family_code(
    request: JoinFamilyCodeRequest,
    authenticated_user: AuthenticatedSupabaseUser = Depends(
        get_authenticated_supabase_user
    ),
):
    try:
        return submit_join_family_code(
            authenticated_user.auth_user_id,
            request.family_code,
        )
    except JoinFamilyError as error:
        _raise_join_family_error(error)
    except Exception as error:
        _raise_join_family_server_error(error)


@app.post("/api/onboarding/join-family/complete", status_code=201)
def complete_join(
    request: JoinFamilyCompleteRequest,
    authenticated_user: AuthenticatedSupabaseUser = Depends(
        get_authenticated_supabase_user
    ),
):
    try:
        return complete_join_family(
            authenticated_user.auth_user_id,
            request.user_name,
            legal_acceptance={key: getattr(request, key) for key in ("legal_accepted", "terms_version", "privacy_version")},
        )
    except JoinFamilyError as error:
        _raise_join_family_error(error)
    except Exception as error:
        _raise_join_family_server_error(error)


@app.post("/car/connect")
def connect_car(connection: CarConnection):
    try:
        return connect_user(connection.shortcut_token, connection.acquisition_id)
    except CarTransitionError as error:
        _raise_car_transition_error(error)


@app.post("/car/disconnect")
def disconnect_car(connection: CarDisconnectRequest):
    try:
        return disconnect_user(
            connection.shortcut_token,
            connection.latitude,
            connection.longitude,
            acquisition_id=connection.acquisition_id,
        )
    except CarTransitionError as error:
        _raise_car_transition_error(error)
