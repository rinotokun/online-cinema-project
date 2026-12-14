from fastapi import FastAPI

from routes import accounts_router, admin_router

app = FastAPI()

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


@app.get("/")
async def hello_world() -> dict:
    return {"message": "Hello World!"}
