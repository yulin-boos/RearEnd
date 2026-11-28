from typing import Annotated
from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, ConfigDict, Field

from API.dependencies import authenticated_user, get_user_store
from Users.schemas import LoginResponse, UserProfile

router = APIRouter(tags=["短信登录"])
CurrentUser = Annotated[UserProfile, Depends(authenticated_user)]


class SmsInput(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)


class PhoneInput(SmsInput):
    phone: str = Field(pattern=r"^1[3-9][0-9]{9}$")


class CodeInput(SmsInput):
    challenge_id: str = Field(pattern=r"^[a-f0-9]{32}$")
    code: str = Field(pattern=r"^[0-9]{6}$", repr=False)


class BindingInput(CodeInput):
    password: str = Field(min_length=8, max_length=128, repr=False)


class SmsSent(BaseModel):
    challenge_id: str
    resend_after: int
    expires_in: int


class PhoneStatus(BaseModel):
    masked_phone: str


def masked(phone):
    return PhoneStatus(masked_phone=phone[:3] + "****" + phone[-4:] if phone else "")


@router.post("/api/v1/auth/sms/send", response_model=SmsSent)
def send_login_code(body: PhoneInput, request: Request):
    sms = request.app.state.sms
    sms.provider.require_ready()
    owner = get_user_store(request).phone_owner(body.phone)
    return sms.send(body.phone, "login", owner, request.client.host if request.client else "unknown")


@router.post("/api/v1/auth/sms/login", response_model=LoginResponse)
def sms_login(body: CodeInput, request: Request):
    owner, phone = request.app.state.sms.verify(body.challenge_id, body.code, "login")
    return get_user_store(request).login_by_phone(owner, phone)


@router.get("/api/v1/users/me/login-phone", response_model=PhoneStatus)
def binding_status(request: Request, user: CurrentUser):
    return masked(get_user_store(request).login_phone(user.id))


@router.post("/api/v1/users/me/login-phone/send", response_model=SmsSent)
def send_binding_code(body: PhoneInput, request: Request, user: CurrentUser):
    return request.app.state.sms.send(body.phone, "bind", user.id, request.client.host if request.client else "unknown")


@router.put("/api/v1/users/me/login-phone", response_model=PhoneStatus)
def bind_login_phone(body: BindingInput, request: Request, user: CurrentUser):
    _, phone = request.app.state.sms.verify(body.challenge_id, body.code, "bind", user.id)
    get_user_store(request).bind_phone(user.id, phone, body.password)
    return masked(phone)
