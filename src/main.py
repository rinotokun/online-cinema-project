from fastapi import FastAPI

from routes import accounts_router

app = FastAPI()

api_version_prefix = "/api/v1"

app.include_router(
    accounts_router,
    prefix=f"{api_version_prefix}/accounts",
    tags=["accounts"]
)


@app.get("/")
async def hello_world() -> dict:
    return {"message": "Hello World!"}
