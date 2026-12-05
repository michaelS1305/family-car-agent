"""Internal read/proposal and authenticated mobile decision contracts. Model inputs live in agent_inputs."""
from datetime import date, datetime
from typing import Literal
from uuid import UUID
from pydantic import BaseModel, ConfigDict, Field, model_validator

PROTOCOL = 'agent-proposals-v1'
ACTIONS = ('create_reservation', 'update_reservation', 'cancel_reservation',
           'create_maintenance', 'update_maintenance', 'complete_maintenance', 'delete_maintenance')

class Contract(BaseModel):
    model_config = ConfigDict(extra='forbid', frozen=True)

class Decision(Contract):
    request_id: UUID
    proposal_id: UUID
    revision: int = Field(strict=True, ge=1)
    decision: Literal['approve', 'cancel']
    protocol: Literal['agent-proposals-v1']
    started_at: str | None = None
    recovery_protocol: str | None = None

class Page(Contract):
    limit: int = Field(default=50, strict=True, ge=1, le=50)
    cursor: UUID | None = None

class Interval(Contract):
    start: datetime
    end: datetime

    @model_validator(mode='after')
    def ordered(self):
        if self.start.utcoffset() is None or self.end.utcoffset() is None or self.start >= self.end:
            raise ValueError('INVALID_INTERVAL')
        return self

class HistoryQuery(Page):
    vehicle_ref: UUID | None = None
    member_ref: UUID | None = None
    interval: Interval

class AnalyticsQuery(Contract):
    interval: Interval
    vehicle_ref: UUID | None = None
    member_ref: UUID | None = None
    group_by: Literal['vehicle', 'member'] = 'member'
    bucket: Literal['day', 'week', 'month'] | None = None

class AvailabilityQuery(Contract):
    interval: Interval
    vehicle_ref: UUID | None = None
    duration_minutes: int | None = Field(default=None, strict=True, gt=0)
    exclude_reservation_ref: UUID | None = None

class ReservationQuery(Page):
    vehicle_ref: UUID | None = None
    member_ref: UUID | None = None
    period: Literal['upcoming', 'history', 'range'] = 'upcoming'
    interval: Interval | None = None
    status: Literal['active', 'cancelled', 'all'] = 'active'

    @model_validator(mode='after')
    def ranged(self):
        if (self.period == 'range') != (self.interval is not None):
            raise ValueError('RANGE_REQUIRED')
        return self

class MaintenanceQuery(Page):
    vehicle_ref: UUID
    status: Literal['upcoming', 'overdue', 'completed', 'all'] = 'all'
    from_date: date | None = None
    to_date: date | None = None

    @model_validator(mode='after')
    def ordered(self):
        if self.from_date and self.to_date and self.from_date > self.to_date:
            raise ValueError('INVALID_INTERVAL')
        return self

class ProposalArguments(Contract):
    action: Literal['create_reservation', 'update_reservation', 'cancel_reservation',
                    'create_maintenance', 'update_maintenance', 'complete_maintenance', 'delete_maintenance']
    vehicle_ref: UUID | None = None
    reservation_ref: UUID | None = None
    maintenance_ref: UUID | None = None
    temporal_ref: UUID | None = None
    description: str | None = None

    @model_validator(mode='after')
    def action_fields(self):
        allowed = {
            'create_reservation': {'vehicle_ref', 'temporal_ref'},
            'update_reservation': {'reservation_ref', 'vehicle_ref', 'temporal_ref'},
            'cancel_reservation': {'reservation_ref'},
            'create_maintenance': {'vehicle_ref', 'temporal_ref', 'description'},
            'update_maintenance': {'vehicle_ref', 'maintenance_ref', 'temporal_ref', 'description'},
            'complete_maintenance': {'vehicle_ref', 'maintenance_ref'},
            'delete_maintenance': {'vehicle_ref', 'maintenance_ref'},
        }[self.action]
        # JSON-schema models may emit null for optional union members. Null is
        # absence, never permission to supply another action's non-null field.
        supplied = {key for key in self.model_fields_set - {'action'} if getattr(self,key) is not None}
        if not supplied <= allowed:
            raise ValueError('INVALID_ACTION_ARGUMENTS')
        required = allowed - ({'vehicle_ref'} if self.action == 'create_reservation' else set())
        if self.action == 'update_reservation':
            required = {'reservation_ref', 'temporal_ref'}
        if any(getattr(self, field) is None for field in required):
            raise ValueError('MISSING_ACTION_ARGUMENTS')
        if self.description is not None and not self.description.strip():
            raise ValueError('INVALID_DESCRIPTION')
        return self
