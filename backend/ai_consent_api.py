from typing import Literal
from uuid import UUID
from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, ConfigDict, Field
from auth_service import get_authenticated_supabase_user
from deletion_gate import IdentityUnavailable
import ai_consent

router=APIRouter(prefix='/api/chat/ai-consent',tags=['chat'])

class ConsentDecision(BaseModel):
    model_config=ConfigDict(extra='forbid')
    state: Literal['granted','declined','revoked']
    notice_version: Literal['openai-1']
    expected_revision: int=Field(strict=True,ge=0)
    operation_id: UUID

def invoke(response,user,body=None):
    from database import pool
    response.headers['Cache-Control']='no-store'
    try:
        return ai_consent.read(pool,user.auth_user_id) if body is None else ai_consent.change(pool,user.auth_user_id,body)
    except (IdentityUnavailable,ai_consent.ConsentRequired):
        raise HTTPException(403,detail={'code':'AI_CONSENT_IDENTITY_UNAVAILABLE'},headers={'Cache-Control':'no-store'}) from None
    except ValueError as error:
        raise HTTPException(409,detail={'code':str(error)},headers={'Cache-Control':'no-store'}) from None
    except Exception:
        # Includes a dispatch holding the consent fence: never report withdrawal success.
        raise HTTPException(503,detail={'code':'AI_CONSENT_UNAVAILABLE'},headers={'Retry-After':'2','Cache-Control':'no-store'}) from None

@router.get('')
def get_consent(response:Response,user=Depends(get_authenticated_supabase_user)):
    return invoke(response,user)

@router.post('')
def set_consent(body:ConsentDecision,response:Response,user=Depends(get_authenticated_supabase_user)):
    return invoke(response,user,body)
