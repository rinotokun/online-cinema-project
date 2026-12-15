from collections.abc import Awaitable, Callable
from decimal import Decimal
from typing import Any

import pytest

from httpx import AsyncClient
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from database import (
    Base,
    CertificationModel,
    DirectorModel,
    GenreModel,
    MovieModel,
    StarModel,
    UserGroupEnum,
    UserModel,
)


CINEMA_URL = "/api/v1/cinema"
NONEXISTENT_ID = 999
WRITE_METHODS = ["POST", "PATCH", "DELETE"]

ENTITIES = [
    pytest.param("genres", GenreModel, id="genres"),
    pytest.param("stars", StarModel, id="stars"),
    pytest.param("directors", DirectorModel, id="directors"),
]
LISTED_ENTITIES = [
    pytest.param("stars", StarModel, id="stars"),
    pytest.param("directors", DirectorModel, id="directors"),
]


def label(model: type[Base]) -> str:
    return model.__name__.removesuffix("Model")


async def add_entities(
    db_session: AsyncSession, model: type[Base], *names: str
) -> list[int]:
    items = [model(name=name) for name in names]
    db_session.add_all(items)
    await db_session.commit()
    return [item.id for item in items]


async def add_movie_with(
    db_session: AsyncSession, entity: str, model: type[Base], name: str
) -> int:
    item = model(name=name)
    movie = MovieModel(
        name="Inception",
        year=2010,
        time=148,
        imdb=8.8,
        votes=2_400_000,
        description="A thief steals secrets through dreams.",
        price=Decimal("4.99"),
        certification=CertificationModel(name="PG-13"),
        **{entity: [item]},
    )
    db_session.add(movie)
    await db_session.commit()
    return item.id


async def get_names(
    db_session: AsyncSession, model: type[Base]
) -> dict[int, str]:
    result = await db_session.execute(select(model.id, model.name))
    return dict(result.all())


async def count_links(
    db_session: AsyncSession, model: type[Base], item_id: int
) -> int:
    result = await db_session.execute(
        select(func.count())
        .select_from(model)
        .join(model.movies)
        .where(model.id == item_id)
    )
    return result.scalar_one()


def build_write_request(
    method: str, entity: str, item_id: int
) -> tuple[str, dict[str, Any] | None]:
    if method == "POST":
        return f"{CINEMA_URL}/{entity}/", {"name": "New name"}

    url = f"{CINEMA_URL}/{entity}/{item_id}/"
    if method == "PATCH":
        return url, {"name": "New name"}
    return url, None


# Anonymous


@pytest.mark.parametrize("method", WRITE_METHODS)
@pytest.mark.parametrize("entity, model", ENTITIES)
async def test_write_routes_reject_anonymous(
    client: AsyncClient,
    db_session: AsyncSession,
    entity: str,
    model: type[Base],
    method: str,
) -> None:
    [item_id] = await add_entities(db_session, model, "First")
    url, body = build_write_request(method, entity, item_id)

    response = await client.request(method, url, json=body)

    assert (
        response.status_code == 401
    ), "Expected status code 401 without an access token."
    assert await get_names(db_session, model) == {
        item_id: "First"
    }, "A rejected request must not change the table."


@pytest.mark.parametrize("entity, model", LISTED_ENTITIES)
async def test_list_is_public(
    client: AsyncClient,
    db_session: AsyncSession,
    entity: str,
    model: type[Base],
) -> None:
    first_id, second_id = await add_entities(
        db_session, model, "First", "Second"
    )

    response = await client.get(f"{CINEMA_URL}/{entity}/")

    assert response.status_code == 200, "Expected status code 200."
    items = sorted(response.json()[entity], key=lambda item: item["id"])
    assert items == [
        {"id": first_id, "name": "First"},
        {"id": second_id, "name": "Second"},
    ], f"The list must show all {entity}."


@pytest.mark.parametrize("entity, model", LISTED_ENTITIES)
async def test_empty_list_not_found(
    client: AsyncClient,
    entity: str,
    model: type[Base],
) -> None:
    response = await client.get(f"{CINEMA_URL}/{entity}/")

    assert (
        response.status_code == 404
    ), "Expected status code 404 for an empty list."
    assert response.json()["detail"] == f"No {entity} found."


# Regular user


@pytest.mark.parametrize("method", WRITE_METHODS)
@pytest.mark.parametrize("entity, model", ENTITIES)
async def test_write_routes_reject_user(
    client: AsyncClient,
    db_session: AsyncSession,
    active_user: UserModel,
    auth_headers: Callable[[UserModel], dict[str, str]],
    entity: str,
    model: type[Base],
    method: str,
) -> None:
    [item_id] = await add_entities(db_session, model, "First")
    url, body = build_write_request(method, entity, item_id)

    response = await client.request(
        method, url, json=body, headers=auth_headers(active_user)
    )

    assert (
        response.status_code == 403
    ), "Expected status code 403 for the user group."
    assert await get_names(db_session, model) == {
        item_id: "First"
    }, "A rejected request must not change the table."


# Moderator and admin: create


@pytest.mark.parametrize(
    "group", [UserGroupEnum.MODERATOR, UserGroupEnum.ADMIN]
)
@pytest.mark.parametrize("entity, model", ENTITIES)
async def test_create_success(
    client: AsyncClient,
    db_session: AsyncSession,
    create_user: Callable[..., Awaitable[UserModel]],
    auth_headers: Callable[[UserModel], dict[str, str]],
    entity: str,
    model: type[Base],
    group: UserGroupEnum,
) -> None:
    current_user = await create_user("staff@example.com", group=group)
    [existing_id] = await add_entities(db_session, model, "First")

    response = await client.post(
        f"{CINEMA_URL}/{entity}/",
        json={"name": "Second"},
        headers=auth_headers(current_user),
    )

    assert response.status_code == 201, "Expected status code 201."
    data = response.json()
    assert data["name"] == "Second"
    assert await get_names(db_session, model) == {
        existing_id: "First",
        data["id"]: "Second",
    }, f"The new {label(model).lower()} must be saved in the database."


@pytest.mark.parametrize("entity, model", ENTITIES)
async def test_create_duplicate(
    client: AsyncClient,
    db_session: AsyncSession,
    moderator: UserModel,
    auth_headers: Callable[[UserModel], dict[str, str]],
    entity: str,
    model: type[Base],
) -> None:
    [existing_id] = await add_entities(db_session, model, "First")

    response = await client.post(
        f"{CINEMA_URL}/{entity}/",
        json={"name": "First"},
        headers=auth_headers(moderator),
    )

    assert (
        response.status_code == 409
    ), "Expected status code 409 for a duplicate name."
    detail = response.json()["detail"]
    assert "'First'" in detail and "already exists" in detail
    assert await get_names(db_session, model) == {
        existing_id: "First"
    }, "No duplicate must be added."


# Moderator: update


@pytest.mark.parametrize("entity, model", ENTITIES)
async def test_update_success(
    client: AsyncClient,
    db_session: AsyncSession,
    moderator: UserModel,
    auth_headers: Callable[[UserModel], dict[str, str]],
    entity: str,
    model: type[Base],
) -> None:
    first_id, second_id = await add_entities(
        db_session, model, "First", "Second"
    )

    response = await client.patch(
        f"{CINEMA_URL}/{entity}/{first_id}/",
        json={"name": "Renamed"},
        headers=auth_headers(moderator),
    )

    assert response.status_code == 200, "Expected status code 200."
    assert response.json() == {"id": first_id, "name": "Renamed"}
    assert await get_names(db_session, model) == {
        first_id: "Renamed",
        second_id: "Second",
    }, "Only the chosen row must be renamed."


@pytest.mark.parametrize("entity, model", ENTITIES)
async def test_update_to_own_name(
    client: AsyncClient,
    db_session: AsyncSession,
    moderator: UserModel,
    auth_headers: Callable[[UserModel], dict[str, str]],
    entity: str,
    model: type[Base],
) -> None:
    [item_id] = await add_entities(db_session, model, "First")

    response = await client.patch(
        f"{CINEMA_URL}/{entity}/{item_id}/",
        json={"name": "First"},
        headers=auth_headers(moderator),
    )

    assert (
        response.status_code == 200
    ), "Keeping the same name must not count as a duplicate."


@pytest.mark.parametrize("entity, model", ENTITIES)
async def test_update_duplicate(
    client: AsyncClient,
    db_session: AsyncSession,
    moderator: UserModel,
    auth_headers: Callable[[UserModel], dict[str, str]],
    entity: str,
    model: type[Base],
) -> None:
    first_id, second_id = await add_entities(
        db_session, model, "First", "Second"
    )

    response = await client.patch(
        f"{CINEMA_URL}/{entity}/{first_id}/",
        json={"name": "Second"},
        headers=auth_headers(moderator),
    )

    assert (
        response.status_code == 409
    ), "Expected status code 409 for a name that is taken."
    assert await get_names(db_session, model) == {
        first_id: "First",
        second_id: "Second",
    }, "Names must not change."


@pytest.mark.parametrize("entity, model", ENTITIES)
async def test_update_not_found(
    client: AsyncClient,
    moderator: UserModel,
    auth_headers: Callable[[UserModel], dict[str, str]],
    entity: str,
    model: type[Base],
) -> None:
    response = await client.patch(
        f"{CINEMA_URL}/{entity}/{NONEXISTENT_ID}/",
        json={"name": "Renamed"},
        headers=auth_headers(moderator),
    )

    assert response.status_code == 404, "Expected status code 404."
    assert response.json()["detail"] == (
        f"{label(model)} with the given ID={NONEXISTENT_ID} does not exist."
    )


# Moderator: delete


@pytest.mark.parametrize("entity, model", ENTITIES)
async def test_delete_success(
    client: AsyncClient,
    db_session: AsyncSession,
    moderator: UserModel,
    auth_headers: Callable[[UserModel], dict[str, str]],
    entity: str,
    model: type[Base],
) -> None:
    first_id, second_id = await add_entities(
        db_session, model, "First", "Second"
    )

    response = await client.delete(
        f"{CINEMA_URL}/{entity}/{first_id}/",
        headers=auth_headers(moderator),
    )

    assert response.status_code == 204, "Expected status code 204."
    assert response.content == b"", "A 204 response must have no body."
    assert await get_names(db_session, model) == {
        second_id: "Second"
    }, "Only the chosen row must be deleted."


@pytest.mark.parametrize("entity, model", ENTITIES)
async def test_delete_used_by_movie(
    client: AsyncClient,
    db_session: AsyncSession,
    moderator: UserModel,
    auth_headers: Callable[[UserModel], dict[str, str]],
    entity: str,
    model: type[Base],
) -> None:
    item_id = await add_movie_with(db_session, entity, model, "Used")

    response = await client.delete(
        f"{CINEMA_URL}/{entity}/{item_id}/",
        headers=auth_headers(moderator),
    )

    assert (
        response.status_code == 409
    ), "Expected status code 409 while a movie uses it."
    assert response.json()["detail"] == (
        f"{label(model)} cannot be deleted if a movie references it."
    )
    assert await get_names(db_session, model) == {
        item_id: "Used"
    }, "The row must stay."
    assert (
        await count_links(db_session, model, item_id) == 1
    ), "The link to the movie must stay."


@pytest.mark.parametrize("entity, model", ENTITIES)
async def test_delete_not_found(
    client: AsyncClient,
    moderator: UserModel,
    auth_headers: Callable[[UserModel], dict[str, str]],
    entity: str,
    model: type[Base],
) -> None:
    response = await client.delete(
        f"{CINEMA_URL}/{entity}/{NONEXISTENT_ID}/",
        headers=auth_headers(moderator),
    )

    assert response.status_code == 404, "Expected status code 404."
    assert response.json()["detail"] == (
        f"{label(model)} with the given ID={NONEXISTENT_ID} does not exist."
    )
