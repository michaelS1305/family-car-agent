"""Authenticated optional ads endpoints; never invokes an ad network."""
from uuid import UUID
from fastapi import APIRouter, Depends, Response
from pydantic import AwareDatetime, BaseModel, ConfigDict
from auth_service import get_current_user
import chat_ads

router=APIRouter(prefix='/api/chat/ads',tags=['chat'])


class Claim(BaseModel):
    model_config=ConfigDict(extra='forbid')
    session_started_at: AwareDatetime


@router.get('/policy')
def policy(response: Response,user=Depends(get_current_user)):
    from database import pool
    response.headers['Cache-Control']='no-store'
    return chat_ads.policy_status(pool,user)


@router.post('/opportunities/{request_id}/claim')
def claim(request_id: UUID,body: Claim,response: Response,user=Depends(get_current_user)):
    from database import pool
    response.headers['Cache-Control']='no-store'
    return chat_ads.claim(pool,user,request_id,body.session_started_at)
