from httpx import AsyncClient


async def test_get_main_root(client: AsyncClient) -> None:
    response = await client.get("/")

    assert response.status_code == 200, "Expected status code 200."
    response_data = response.json()
    assert response_data["message"] == "Hello World!"
