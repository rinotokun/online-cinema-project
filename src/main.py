from fastapi import FastAPI

from routes import (
    accounts_router,
    admin_router,
    movies_router,
    reactions_router,
    favorites_router,
    comments_router,
    docs_router,
)

app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)

api_version_prefix = "/api/v1"

app.include_router(
    accounts_router,
    prefix=f"{api_version_prefix}/accounts",
    tags=["accounts"]
)
app.include_router(
    admin_router,
    prefix=f"{api_version_prefix}/admin",
    tags=["admin"]
)
app.include_router(
    movies_router,
    prefix=f"{api_version_prefix}/cinema",
    tags=["movies"]
)
app.include_router(
    reactions_router,
    prefix=f"{api_version_prefix}/cinema",
    tags=["reactions"]
)
app.include_router(
    favorites_router,
    prefix=f"{api_version_prefix}/favorites",
    tags=["favorites"]
)
app.include_router(
    comments_router,
    prefix=f"{api_version_prefix}/cinema",
    tags=["comments"]
)
app.include_router(docs_router)


@app.get("/")
async def hello_world() -> dict:
    return {"message": "Hello World!"}
