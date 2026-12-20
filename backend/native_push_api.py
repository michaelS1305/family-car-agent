"""Separate Native Push surface. Never return secret input or provider errors."""
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Response, Query
from pydantic import BaseModel, ConfigDict, Field, UUID4

from auth_service import get_current_user, get_authenticated_supabase_user
import billing_notifications
from identity import CurrentUser
from native_push_outbox import enabled, wakeup
from native_push_security import Config, ConfigurationError, InstallationUnavailable, for_platform, for_installation
from vehicle_api import vehicle_pool, _call
import native_push_diagnostics as diagnostics
import native_push_registration as registration
import native_push_refresh as refresh
import native_push_revocation as revocation

router = APIRouter(prefix='/api/native-push', tags=['native-push'])


class Begin(BaseModel):
    model_config = ConfigDict(extra='forbid', hide_input_in_errors=True)
    installation_ref: UUID4
    request_id: UUID4
    platform: Literal['android','ios']
    token: str = Field(min_length=20,max_length=4096,pattern=r'^[A-Za-z0-9_:\-.]+$',repr=False)


class Confirm(BaseModel):
    model_config = ConfigDict(extra='forbid', hide_input_in_errors=True)
    challenge_ref: UUID4
    nonce: str = Field(min_length=43,max_length=43,pattern=r'^[A-Za-z0-9_-]+$',repr=False)


class Revoke(BaseModel):
    model_config = ConfigDict(extra='forbid')
    expected_generation: int = Field(strict=True,ge=1,lt=9223372036854775807)


class CancellationAuthority(BaseModel):
    model_config = ConfigDict(extra='forbid', hide_input_in_errors=True)
    secret: str = Field(min_length=64, max_length=64, pattern=r'^[0-9a-f]{64}$', repr=False)



def configuration():
    try:
        if not enabled():
            raise ConfigurationError()
        return Config.load()
    except ConfigurationError:
        raise HTTPException(503,detail={'code':'NATIVE_PUSH_UNAVAILABLE'}) from None


def run(pool, operation):
    def execute():
        try:
            with diagnostics.committed(), pool.connection() as conn:
                conn.execute("SET LOCAL lock_timeout='1s'")
                conn.execute("SET LOCAL statement_timeout='3s'")
                result = operation(conn)
        except refresh.RefreshError as error:
            raise HTTPException(error.status, detail={'code': error.code}) from None
        except ConfigurationError:
            raise HTTPException(503,detail={'code':'NATIVE_PUSH_UNAVAILABLE'}) from None
        # Real commit has completed; failed guesses must commit their attempt count.
        if result.get('code') == 'CHALLENGE_PENDING':
            wakeup.set()
        return result
    return _call(execute)


def owned_operation(conn, user, config, installation_ref, operation, *, inbox=False):
    try:
        selected = for_installation(conn, user, config, installation_ref)
    except InstallationUnavailable:
        # Explicit denial, not a base/Dev credential fallback. Preserve the existing
        # Android unavailable response and do not invoke the requested operation.
        if inbox:
            raise refresh.RefreshError('NATIVE_PUSH_ACCESS_DENIED') from None
        registration.scope(conn, user)
        return registration.response('REGISTRATION_UNAVAILABLE')
    return operation(selected)


def _installation_owner(identity=Depends(get_authenticated_supabase_user)):
    # Only installation management may outlive membership. The vehicle inbox
    # still requires get_current_user and its existing family-scoped checks.
    from auth_service import lookup_internal_user
    row = lookup_internal_user(identity.auth_user_id)
    if not row:
        raise HTTPException(403, detail={'code':'NATIVE_PUSH_ACCESS_DENIED'})
    return CurrentUser(row[0],row[1],row[2],auth_user_id=identity.auth_user_id)


_owner = _installation_owner if billing_notifications.enabled() else get_current_user


@router.post('/registrations',status_code=202)
def begin(body: Begin, response: Response, user: CurrentUser=Depends(_owner),
          config=Depends(configuration), pool=Depends(vehicle_pool)):
    response.headers['Cache-Control']='no-store'
    return run(pool,lambda conn:registration.begin(conn,user,for_platform(config,body.platform),**body.model_dump()))


@router.post('/installations/{installation_ref}/confirm')
def confirm(installation_ref: UUID, body: Confirm, response: Response, user: CurrentUser=Depends(_owner),
            config=Depends(configuration), pool=Depends(vehicle_pool)):
    response.headers['Cache-Control']='no-store'
    return run(pool,lambda conn:owned_operation(conn,user,config,installation_ref,
        lambda selected:registration.confirm(conn,user,selected,installation_ref=installation_ref,**body.model_dump())))


@router.post('/installations/{installation_ref}/revoke')
def revoke(installation_ref: UUID, body: Revoke, response: Response,user: CurrentUser=Depends(_owner),
           config=Depends(configuration),pool=Depends(vehicle_pool)):
    response.headers['Cache-Control']='no-store'
    return run(pool,lambda conn:owned_operation(conn,user,config,installation_ref,
        lambda selected:registration.revoke(conn,user,selected,installation_ref,body.expected_generation)))


@router.get('/installations/{installation_ref}/account-events')
def account_events(installation_ref: UUID, response: Response,
                   expected_generation: int = Query(ge=1, lt=9223372036854775807),
                   identity=Depends(get_authenticated_supabase_user),
                   config=Depends(configuration), pool=Depends(vehicle_pool)):
    response.headers['Cache-Control'] = 'no-store'
    return run(pool,lambda conn:billing_notifications.inbox(
        conn,identity,config,installation_ref,expected_generation))


@router.get('/installations/{installation_ref}/events')
def events(installation_ref: UUID, response: Response,
           expected_generation: int = Query(ge=1, lt=9223372036854775807),
           limit: int = Query(default=20, ge=1, le=50), cursor: UUID | None = None,
           user: CurrentUser = Depends(get_current_user), config=Depends(configuration), pool=Depends(vehicle_pool)):
    response.headers['Cache-Control'] = 'no-store'
    return run(pool,lambda conn:owned_operation(conn,user,config,installation_ref,
        lambda selected:refresh.events(conn,user,selected,installation_ref,expected_generation,limit,cursor),inbox=True))

@router.post('/ios/installations/{installation_ref}/prepare')
def prepare_ios(installation_ref: UUID4, body: CancellationAuthority, response: Response,
                user: CurrentUser=Depends(_owner),
                config=Depends(configuration), pool=Depends(vehicle_pool)):
    response.headers['Cache-Control']='no-store'
    return run(pool,lambda conn:revocation.prepare(conn,user,for_platform(config,"ios"),installation_ref,body.secret))


@router.post('/ios/installations/{installation_ref}/cancel')
def cancel_ios(installation_ref: UUID4, body: CancellationAuthority, response: Response,
               config=Depends(configuration), pool=Depends(vehicle_pool)):
    # Capability-authenticated cancellation only; no data or activation authority.
    response.headers['Cache-Control']='no-store'
    return run(pool,lambda conn:revocation.cancel(conn,for_platform(config,"ios"),installation_ref,body.secret))
