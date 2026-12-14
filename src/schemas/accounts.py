from pydantic import (
    BaseModel,
    EmailStr,
    field_validator,
    Field,
    AliasPath,
    model_validator
)

from database import accounts_validators, UserGroupEnum


class EmailValidateSchema(BaseModel):
    email: EmailStr

    @field_validator("email")
    @classmethod
    def validate_email(cls, value: str) -> str:
        return value.lower()


class BaseEmailPasswordSchema(EmailValidateSchema):
    password: str

    @field_validator("password")
    @classmethod
    def validate_password(cls, value: str) -> str:
        return accounts_validators.validate_password_strength(value)


class UserRegistrationRequestSchema(BaseEmailPasswordSchema):
    pass


class UserRegistrationResponseSchema(BaseModel):
    id: int
    email: EmailStr

    model_config = {"from_attributes": True}


class UserActivationRequestSchema(EmailValidateSchema):
    token: str


class ResendActivationRequest(EmailValidateSchema):
    pass


class MessageResponseSchema(BaseModel):
    message: str


class UserLoginRequestSchema(EmailValidateSchema):
    password: str


class UserLoginResponseSchema(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str = "bearer"


class PasswordResetRequestSchema(EmailValidateSchema):
    pass


class PasswordResetCompleteRequestSchema(BaseEmailPasswordSchema):
    token: str


class TokenRefreshRequestSchema(BaseModel):
    refresh_token: str


class TokenRefreshResponseSchema(BaseModel):
    access_token: str
    token_type: str = "bearer"


class CurrentUserResponseSchema(UserRegistrationResponseSchema):
    group: UserGroupEnum = Field(validation_alias=AliasPath("group", "name"))


class ChangePasswordRequest(BaseModel):
    old_password: str
    new_password: str
    new_password_confirm: str

    @field_validator("new_password")
    @classmethod
    def validate_password(cls, value: str) -> str:
        return accounts_validators.validate_password_strength(value)

    @model_validator(mode="after")
    def check_passwords(self) -> "ChangePasswordRequest":
        if self.new_password != self.new_password_confirm:
            raise ValueError(
                "New password and its confirmation do not match."
            )

        if self.new_password == self.old_password:
            raise ValueError(
                "New password must not match the old one."
            )

        return self


class UserGroupSchema(BaseModel):
    group: UserGroupEnum
