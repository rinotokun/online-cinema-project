from datetime import datetime, timedelta, timezone
from typing import Optional

import jwt

from jwt import ExpiredSignatureError, PyJWTError

from exceptions import TokenExpiredError, InvalidTokenError
from security.interfaces import JWTAuthManagerInterface
from security.utils import generate_secure_token


class JWTAuthManager(JWTAuthManagerInterface):

    _ACCESS_KEY_TIMEDELTA_MINUTES = 5
    _REFRESH_KEY_TIMEDELTA_MINUTES = 60 * 24 * 7

    def __init__(
        self, secret_key_access: str, secret_key_refresh: str, algorithm: str
    ) -> None:
        self._secret_key_access = secret_key_access
        self._secret_key_refresh = secret_key_refresh
        self._algorithm = algorithm

    def _create_token(
        self, data: dict, secret_key: str, expires_delta: timedelta
    ) -> str:
        to_encode = data.copy()
        expire = datetime.now(timezone.utc) + expires_delta
        jti = generate_secure_token()
        to_encode.update({"exp": expire, "jti": jti})
        return jwt.encode(to_encode, secret_key, algorithm=self._algorithm)

    def create_access_token(
        self, data: dict, expires_delta: Optional[timedelta] = None
    ) -> str:
        return self._create_token(
            data,
            self._secret_key_access,
            expires_delta
            or timedelta(minutes=self._ACCESS_KEY_TIMEDELTA_MINUTES),
        )

    def create_refresh_token(
        self, data: dict, expires_delta: Optional[timedelta] = None
    ) -> str:
        return self._create_token(
            data,
            self._secret_key_refresh,
            expires_delta
            or timedelta(minutes=self._REFRESH_KEY_TIMEDELTA_MINUTES),
        )

    def decode_access_token(self, token: str) -> dict:
        try:
            return jwt.decode(
                token, self._secret_key_access, algorithms=[self._algorithm]
            )
        except ExpiredSignatureError as error:
            raise TokenExpiredError from error
        except PyJWTError as error:
            raise InvalidTokenError from error

    def decode_refresh_token(self, token: str) -> dict:
        try:
            return jwt.decode(
                token, self._secret_key_refresh, algorithms=[self._algorithm]
            )
        except ExpiredSignatureError as error:
            raise TokenExpiredError from error
        except PyJWTError as error:
            raise InvalidTokenError from error

    def verify_refresh_token_or_raise(self, token: str) -> None:
        self.decode_refresh_token(token)

    def verify_access_token_or_raise(self, token: str) -> None:
        self.decode_access_token(token)
