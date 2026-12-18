from collections.abc import Callable

import pytest

from httpx import AsyncClient

from config import get_settings
from database import UserModel


DOCS_PATHS = ["/docs", "/redoc", "/openapi.json"]
PROTECTED_OPERATION = ("/api/v1/favorites/movies/{movie_id}/", "post")
PUBLIC_OPERATION = ("/api/v1/cinema/movies/", "get")


@pytest.fixture
def docs_auth() -> tuple[str, str]:
    settings = get_settings()
    return settings.DOCS_USERNAME, settings.DOCS_PASSWORD


async def get_openapi(
    client: AsyncClient, docs_auth: tuple[str, str]
) -> dict:
    response = await client.get("/openapi.json", auth=docs_auth)
    assert response.status_code == 200, "Expected 200 for the schema."
    return response.json()


@pytest.mark.parametrize("path", DOCS_PATHS)
async def test_docs_without_credentials_rejected(
    client: AsyncClient, path: str
) -> None:
    response = await client.get(path)

    assert (
        response.status_code == 401
    ), f"Expected 401 for {path} without credentials."
    assert response.headers["WWW-Authenticate"] == "Basic", (
        "The 401 response must ask the browser for Basic credentials."
    )


@pytest.mark.parametrize("path", DOCS_PATHS)
@pytest.mark.parametrize(
    "build_auth",
    [
        pytest.param(
            lambda auth, user, password: (auth[0], "wrong_password"),
            id="wrong_password",
        ),
        pytest.param(
            lambda auth, user, password: ("wrong_user", auth[1]),
            id="wrong_username",
        ),
        pytest.param(
            lambda auth, user, password: (user.email, password),
            id="api_user_credentials",
        ),
    ],
)
async def test_docs_wrong_credentials_rejected(
    client: AsyncClient,
    docs_auth: tuple[str, str],
    active_user: UserModel,
    user_password: str,
    path: str,
    build_auth: Callable[
        [tuple[str, str], UserModel, str], tuple[str, str]
    ],
) -> None:
    response = await client.get(
        path, auth=build_auth(docs_auth, active_user, user_password)
    )

    assert (
        response.status_code == 401
    ), f"Expected 401 for {path} with wrong credentials."
    assert response.json()["detail"] == "Invalid username or password."
    assert response.headers["WWW-Authenticate"] == "Basic", (
        "The 401 response must ask the browser for Basic credentials."
    )


@pytest.mark.parametrize("path", ["/docs", "/redoc"])
async def test_docs_html_available_with_docs_login(
    client: AsyncClient, docs_auth: tuple[str, str], path: str
) -> None:
    response = await client.get(path, auth=docs_auth)

    assert response.status_code == 200, f"Expected 200 for {path}."
    assert response.headers["content-type"].startswith("text/html"), (
        f"{path} must return an HTML page."
    )
    assert "/openapi.json" in response.text, (
        f"{path} must load the schema from /openapi.json."
    )


async def test_openapi_json_available_with_docs_login(
    client: AsyncClient, docs_auth: tuple[str, str]
) -> None:
    schema = await get_openapi(client, docs_auth)

    assert schema["openapi"].startswith("3."), (
        "The response must be an OpenAPI 3 document."
    )


async def test_openapi_has_bearer_security_scheme(
    client: AsyncClient, docs_auth: tuple[str, str]
) -> None:
    schema = await get_openapi(client, docs_auth)

    schemes = schema["components"]["securitySchemes"]

    assert any(
        scheme["type"] == "http" and scheme["scheme"] == "bearer"
        for scheme in schemes.values()
    ), "Expected an HTTP bearer scheme in securitySchemes."


async def test_openapi_protected_operation_requires_security(
    client: AsyncClient, docs_auth: tuple[str, str]
) -> None:
    schema = await get_openapi(client, docs_auth)
    path, method = PROTECTED_OPERATION

    operation = schema["paths"][path][method]

    assert operation.get("security"), (
        f"{method.upper()} {path} must list a security requirement."
    )


async def test_openapi_public_operation_has_no_security(
    client: AsyncClient, docs_auth: tuple[str, str]
) -> None:
    schema = await get_openapi(client, docs_auth)
    path, method = PUBLIC_OPERATION

    operation = schema["paths"][path][method]

    assert not operation.get("security"), (
        f"{method.upper()} {path} is public and must not list security."
    )


async def test_openapi_hides_docs_routes(
    client: AsyncClient, docs_auth: tuple[str, str]
) -> None:
    schema = await get_openapi(client, docs_auth)

    assert not set(DOCS_PATHS) & set(schema["paths"]), (
        "The documentation routes must not appear in the schema."
    )
