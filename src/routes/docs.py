import secrets

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.openapi.docs import get_redoc_html, get_swagger_ui_html
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.security import HTTPBasic, HTTPBasicCredentials

from config import BaseAppSettings, get_settings

basic_scheme = HTTPBasic()

OPENAPI_URL = "/openapi.json"
DOCS_TITLE = "Online Cinema API"


def check_docs_credentials(
    credentials: Annotated[HTTPBasicCredentials, Depends(basic_scheme)],
    settings: Annotated[BaseAppSettings, Depends(get_settings)],
) -> None:
    is_username_correct = secrets.compare_digest(
        credentials.username.encode(), settings.DOCS_USERNAME.encode()
    )
    is_password_correct = secrets.compare_digest(
        credentials.password.encode(), settings.DOCS_PASSWORD.encode()
    )

    if not (is_username_correct and is_password_correct):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid username or password.",
            headers={"WWW-Authenticate": "Basic"},
        )


router = APIRouter(
    include_in_schema=False,
    dependencies=[Depends(check_docs_credentials)],
)


@router.get("/docs")
async def swagger_ui() -> HTMLResponse:
    return get_swagger_ui_html(
        openapi_url=OPENAPI_URL,
        title=f"{DOCS_TITLE} - Swagger UI",
    )


@router.get("/redoc")
async def redoc() -> HTMLResponse:
    return get_redoc_html(
        openapi_url=OPENAPI_URL,
        title=f"{DOCS_TITLE} - ReDoc",
    )


@router.get("/openapi.json")
async def openapi_schema(request: Request) -> JSONResponse:
    return JSONResponse(request.app.openapi())
