from legal_acceptance import LegalAcceptance
from typing import Literal
from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, UUID4, field_validator, model_validator
from onboarding_rules import HUMAN_NAME_MAX_LENGTH
from push_security import validate_push_endpoint


class CarConnection(BaseModel):
    model_config = ConfigDict(extra='forbid')
    shortcut_token: str
    acquisition_id: UUID4
    latitude: float | None = None
    longitude: float | None = None


class CarDisconnectRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')
    shortcut_token: str
    acquisition_id: UUID4
    latitude: float = Field(ge=-90, le=90, allow_inf_nan=False)
    longitude: float = Field(ge=-180, le=180, allow_inf_nan=False)


class CarPlaySetupResponse(BaseModel):
    connection_code: str
    connect_shortcut_url: str
    disconnect_shortcut_url: str


class CarPlaySetupStatusRequest(BaseModel):
    status: Literal["completed", "skipped"]


class CarPlayVehicleBindingRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')
    vehicle_ref: UUID


class CarStatusResponse(BaseModel):
    status: Literal["available", "occupied"]


def _validate_push_endpoint(value):
    return validate_push_endpoint(value)


class PushConfigResponse(BaseModel):
    enabled: bool
    public_vapid_key: str | None


class PushSubscriptionKeys(BaseModel):
    model_config = ConfigDict(extra="forbid")

    p256dh: str
    auth: str

    @field_validator("p256dh", "auth")
    @classmethod
    def validate_key(cls, value):
        if not 1 <= len(value) <= 1024:
            raise ValueError("push subscription key length is invalid")
        return value


class PushSubscriptionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    endpoint: str
    expiration_time: int | None = None
    keys: PushSubscriptionKeys

    @field_validator("endpoint")
    @classmethod
    def validate_endpoint(cls, value):
        return _validate_push_endpoint(value)

    @field_validator("expiration_time")
    @classmethod
    def validate_expiration_time(cls, value):
        if value is not None and not 0 <= value <= 253_402_300_799_999:
            raise ValueError("expiration_time is outside the supported range")
        return value


class PushSubscriptionRemoveRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    endpoint: str
    generation: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")

    @field_validator("endpoint")
    @classmethod
    def validate_endpoint(cls, value):
        return _validate_push_endpoint(value)


class ActiveCarUsageResponse(BaseModel):
    session_ref: UUID
    member_ref: UUID
    name: str
    started_at: str
    vehicle_name: str
    vehicle_ref: UUID


class CompletedCarUsageResponse(ActiveCarUsageResponse):
    name: str
    started_at: str
    ended_at: str


class CarHistoryResponse(BaseModel):
    has_more: bool
    next_cursor: UUID | None
    active_usage: ActiveCarUsageResponse | None
    active_usages: list[ActiveCarUsageResponse]
    recent_usage: list[CompletedCarUsageResponse]


class FamilyMemberResponse(BaseModel):
    member_ref: UUID
    name: str
    role: Literal["parent", "child"] | None
    is_family_admin: bool


class FamilyResponse(BaseModel):
    name: str
    home_address: str
    family_code: str
    can_edit_roles: bool
    members: list[FamilyMemberResponse]


class FamilyCodeRegenerateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")


class FamilyCodeResponse(BaseModel):
    family_code: str


class FamilyRoleUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    role: Literal["parent", "child"] | None


class FamilyAddressResolveRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    home_address: str = Field(max_length=200)


class FamilyAddressResolveResponse(BaseModel):
    latitude: float = Field(ge=-90, le=90, allow_inf_nan=False)
    longitude: float = Field(ge=-180, le=180, allow_inf_nan=False)
    normalized_address: str
    display_address: str
    resolution_token: str


class FamilyAddressUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    resolution_token: str


class FamilyAddressUpdateResponse(BaseModel):
    home_address: str


class ReservationResponse(BaseModel):
    owner_name: str
    start_time: str
    end_time: str
    is_mine: bool
    reservation_ref: UUID | None = None
    vehicle_ref: UUID | None = None
    vehicle_display_name: str | None = None
    member_ref: UUID
    vehicle_category: Literal['hatchback', 'sedan', 'crossover', 'minivan', 'suv'] | None = None


class ReservationIntervalRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    start_time: datetime
    end_time: datetime
    vehicle_ref: UUID | None = None


class ReservationUpdateRequest(ReservationIntervalRequest):
    original_start_time: str | None = None
    original_end_time: str | None = None
    reservation_ref: UUID | None = None

    @model_validator(mode='after')
    def require_locator(self):
        if self.reservation_ref is None and (self.original_start_time is None or self.original_end_time is None):
            raise ValueError('Reservation reference or complete original interval required')
        return self

    @field_validator("original_start_time", "original_end_time")
    @classmethod
    def validate_original_time(cls, value):
        if value is not None:
            datetime.fromisoformat(value)
        return value


class ReservationCancelRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    original_start_time: str | None = None
    original_end_time: str | None = None
    reservation_ref: UUID | None = None

    @model_validator(mode='after')
    def require_locator(self):
        if self.reservation_ref is None and (self.original_start_time is None or self.original_end_time is None):
            raise ValueError('Reservation reference or complete original interval required')
        return self

    @field_validator("original_start_time", "original_end_time")
    @classmethod
    def validate_original_time(cls, value):
        if value is not None:
            datetime.fromisoformat(value)
        return value


class CreateFamilyAddressRequest(BaseModel):
    home_address: str = Field(max_length=200)


class CreateFamilyRequest(LegalAcceptance):
    model_config = ConfigDict(extra="forbid")

    family_name: str = Field(max_length=HUMAN_NAME_MAX_LENGTH)
    address_resolution_token: str
    user_name: str = Field(max_length=HUMAN_NAME_MAX_LENGTH)


class JoinFamilyNameRequest(BaseModel):
    family_name: str = Field(max_length=HUMAN_NAME_MAX_LENGTH)


class JoinFamilyAddressRequest(BaseModel):
    home_address: str = Field(max_length=200)


class JoinFamilyAddressConfirmationRequest(BaseModel):
    confirmed: bool


class JoinFamilyCodeRequest(BaseModel):
    # The service performs the exact canonical check so malformed attempts still
    # participate in the existing three-attempt Join lock. This transport bound
    # rejects oversized input before service/database work.
    family_code: str = Field(max_length=6)


class JoinFamilyCompleteRequest(LegalAcceptance):
    user_name: str = Field(max_length=HUMAN_NAME_MAX_LENGTH)


class ChatRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    request_id: UUID
    message: str
    agent_protocol: str | None = None
    started_at: str | None = None
    recovery_protocol: str | None = None
    retry_failed_attempt: int | None = Field(default=None, ge=1, le=2, strict=True)

    @field_validator("agent_protocol")
    @classmethod
    def supported_agent_protocol(cls, value):
        if value not in (None, "agent-proposals-v1"):
            raise ValueError("Unsupported agent protocol")
        return value

    @field_validator("message")
    @classmethod
    def validate_message(cls, value):
        normalized = value.strip()
        if not 1 <= len(normalized) <= 4000:
            raise ValueError("message must contain between 1 and 4000 characters")
        return normalized
