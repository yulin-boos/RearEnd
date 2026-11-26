from typing import Annotated
from fastapi import APIRouter, Depends, Path, Request, Response
from pydantic import BaseModel, ConfigDict, Field, field_validator

from API.dependencies import authenticated_user
from Users.schemas import UserProfile
from Agent.advisories import PlantingLocation

router = APIRouter(prefix='/api/v1/agent', tags=['智农帮'])
SessionId = Annotated[str, Path(pattern=r'^[0-9a-f]{32}$')]


class AgentInput(BaseModel):
    model_config = ConfigDict(extra='forbid')
    message: str = Field(min_length=1, max_length=2000)
    location: PlantingLocation | None = None

    @field_validator('message')
    @classmethod
    def strip_message(cls, value):
        value = value.strip()
        if not value: raise ValueError('问题不能为空')
        return value


@router.post('/sessions', status_code=201)
async def create(request: Request, response: Response, user: Annotated[UserProfile, Depends(authenticated_user)]):
    response.headers['Cache-Control'] = 'no-store'
    return await request.app.state.agent.create(user.id)


@router.get('/sessions/{session_id}')
async def history(request: Request, response: Response, session_id: SessionId,
                  user: Annotated[UserProfile, Depends(authenticated_user)]):
    response.headers['Cache-Control'] = 'no-store'
    return await request.app.state.agent.history(session_id, user.id)


@router.post('/sessions/{session_id}/messages')
async def reply(request: Request, response: Response, session_id: SessionId, body: AgentInput,
                user: Annotated[UserProfile, Depends(authenticated_user)]):
    response.headers['Cache-Control'] = 'no-store'
    return await request.app.state.agent.reply(session_id, body.message, user.id, body.location)
