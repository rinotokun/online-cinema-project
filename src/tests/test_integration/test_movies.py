import datetime
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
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


MOVIES_URL = "/api/v1/cinema/movies/"
NONEXISTENT_ID = 999
CURRENT_YEAR = datetime.date.today().year
WRITE_METHODS = ["POST", "PATCH", "DELETE"]


@dataclass
class Catalog:
    certification_ids: list[int]
    genre_ids: list[int]
    director_ids: list[int]
    star_ids: list[int]
    movie_id: int
    movie_relations: dict[str, list[int]]
    other_movie_id: int
    other_movie_relations: dict[str, list[int]]


@pytest.fixture
async def catalog(db_session: AsyncSession) -> Catalog:
    certifications = [CertificationModel(name=name) for name in ("PG-13", "R")]
    genres = [
        GenreModel(name=name) for name in ("Action", "Drama", "Thriller")
    ]
    directors = [
        DirectorModel(name=name)
        for name in ("Christopher Nolan", "Martin Scorsese")
    ]
    stars = [
        StarModel(name=name)
        for name in ("Leonardo DiCaprio", "Tom Hardy", "Mark Ruffalo")
    ]
    db_session.add_all([*certifications, *genres, *directors, *stars])

    movie = MovieModel(
        name="Inception",
        year=2010,
        time=148,
        imdb=8.8,
        votes=2_400_000,
        meta_score=74,
        gross=292.6,
        description="A thief steals secrets through dreams.",
        price=Decimal("4.99"),
        certification=certifications[0],
        genres=genres[:2],
        directors=[directors[0]],
        stars=stars[:2],
    )
    other_movie = MovieModel(
        name="Shutter Island",
        year=2010,
        time=138,
        imdb=8.2,
        votes=1_400_000,
        meta_score=63,
        gross=128.0,
        description="A marshal investigates a hospital on an island.",
        price=Decimal("3.99"),
        certification=certifications[1],
        genres=[genres[2]],
        directors=[directors[1]],
        stars=[stars[0], stars[2]],
    )
    db_session.add_all([movie, other_movie])
    await db_session.commit()

    return Catalog(
        certification_ids=[item.id for item in certifications],
        genre_ids=[item.id for item in genres],
        director_ids=[item.id for item in directors],
        star_ids=[item.id for item in stars],
        movie_id=movie.id,
        movie_relations={
            "genres": sorted(item.id for item in genres[:2]),
            "directors": [directors[0].id],
            "stars": sorted(item.id for item in stars[:2]),
        },
        other_movie_id=other_movie.id,
        other_movie_relations={
            "genres": [genres[2].id],
            "directors": [directors[1].id],
            "stars": sorted([stars[0].id, stars[2].id]),
        },
    )


def movie_payload(catalog: Catalog) -> dict[str, Any]:
    return {
        "name": "The Departed",
        "year": 2006,
        "time": 151,
        "imdb": 8.5,
        "votes": 1_500_000,
        "meta_score": 85,
        "gross": 132.4,
        "description": "An undercover cop and a mole in the police.",
        "price": "5.99",
        "certification_id": catalog.certification_ids[1],
        "genres_ids": [catalog.genre_ids[1], catalog.genre_ids[2]],
        "directors_ids": [catalog.director_ids[1]],
        "stars_ids": [catalog.star_ids[0]],
    }


def build_write_request(
    method: str, catalog: Catalog
) -> tuple[str, dict[str, Any] | None]:
    if method == "POST":
        return MOVIES_URL, movie_payload(catalog)

    url = f"{MOVIES_URL}{catalog.movie_id}/"
    if method == "PATCH":
        return url, {"price": "9.99"}
    return url, None


async def count_movies(db_session: AsyncSession) -> int:
    result = await db_session.execute(
        select(func.count()).select_from(MovieModel)
    )
    return result.scalar_one()


async def get_movie_fields(
    db_session: AsyncSession, movie_id: int
) -> dict[str, Any] | None:
    result = await db_session.execute(
        select(
            MovieModel.name,
            MovieModel.year,
            MovieModel.time,
            MovieModel.meta_score,
            MovieModel.price,
            MovieModel.certification_id,
        ).where(MovieModel.id == movie_id)
    )
    row = result.one_or_none()
    return row._asdict() if row else None


async def get_related_ids(
    db_session: AsyncSession, model: type[Base], movie_id: int
) -> list[int]:
    result = await db_session.execute(
        select(model.id)
        .join(model.movies)
        .where(MovieModel.id == movie_id)
        .order_by(model.id)
    )
    return list(result.scalars().all())


async def get_relations(
    db_session: AsyncSession, movie_id: int
) -> dict[str, list[int]]:
    return {
        "genres": await get_related_ids(db_session, GenreModel, movie_id),
        "directors": await get_related_ids(
            db_session, DirectorModel, movie_id
        ),
        "stars": await get_related_ids(db_session, StarModel, movie_id),
    }


async def assert_catalog_unchanged(
    db_session: AsyncSession, catalog: Catalog
) -> None:
    assert (
        await count_movies(db_session) == 2
    ), "A rejected request must not create or delete movies."
    fields = await get_movie_fields(db_session, catalog.movie_id)
    assert fields["price"] == Decimal(
        "4.99"
    ), "A rejected request must not change the movie."


# Anonymous


@pytest.mark.parametrize("method", WRITE_METHODS)
async def test_movie_write_routes_reject_anonymous(
    client: AsyncClient,
    db_session: AsyncSession,
    catalog: Catalog,
    method: str,
) -> None:
    url, body = build_write_request(method, catalog)

    response = await client.request(method, url, json=body)

    assert (
        response.status_code == 401
    ), "Expected status code 401 without an access token."
    await assert_catalog_unchanged(db_session, catalog)


async def test_get_movie_is_public(
    client: AsyncClient,
    catalog: Catalog,
) -> None:
    response = await client.get(f"{MOVIES_URL}{catalog.movie_id}/")

    assert response.status_code == 200, "Expected status code 200."
    data = response.json()
    assert data["id"] == catalog.movie_id
    assert data["name"] == "Inception"
    assert data["certification"]["id"] == catalog.certification_ids[0]
    assert {
        "genres": sorted(item["id"] for item in data["genres"]),
        "directors": sorted(item["id"] for item in data["directors"]),
        "stars": sorted(item["id"] for item in data["stars"]),
    } == catalog.movie_relations, "The movie must come with its relations."


async def test_get_movie_not_found(
    client: AsyncClient,
    catalog: Catalog,
) -> None:
    response = await client.get(f"{MOVIES_URL}{NONEXISTENT_ID}/")

    assert (
        response.status_code == 404
    ), "Expected status code 404 for a nonexistent movie."
    assert (
        response.json()["detail"] == "Movie with the given ID was not found."
    )


# Regular user


@pytest.mark.parametrize("method", WRITE_METHODS)
async def test_movie_write_routes_reject_user(
    client: AsyncClient,
    db_session: AsyncSession,
    catalog: Catalog,
    active_user: UserModel,
    auth_headers: Callable[[UserModel], dict[str, str]],
    method: str,
) -> None:
    url, body = build_write_request(method, catalog)

    response = await client.request(
        method, url, json=body, headers=auth_headers(active_user)
    )

    assert (
        response.status_code == 403
    ), "Expected status code 403 for the user group."
    await assert_catalog_unchanged(db_session, catalog)


# Moderator and admin: create


@pytest.mark.parametrize(
    "group", [UserGroupEnum.MODERATOR, UserGroupEnum.ADMIN]
)
async def test_create_movie_success(
    client: AsyncClient,
    db_session: AsyncSession,
    create_user: Callable[..., Awaitable[UserModel]],
    auth_headers: Callable[[UserModel], dict[str, str]],
    catalog: Catalog,
    group: UserGroupEnum,
) -> None:
    current_user = await create_user("staff@example.com", group=group)
    payload = movie_payload(catalog)

    response = await client.post(
        MOVIES_URL, json=payload, headers=auth_headers(current_user)
    )

    assert response.status_code == 201, "Expected status code 201."
    data = response.json()
    assert data["name"] == payload["name"]
    assert data["certification"]["id"] == payload["certification_id"]
    assert sorted(item["id"] for item in data["genres"]) == sorted(
        payload["genres_ids"]
    ), "The response must show the new movie's genres."

    assert await count_movies(db_session) == 3, "One movie must be added."
    assert await get_movie_fields(db_session, data["id"]) == {
        "name": "The Departed",
        "year": 2006,
        "time": 151,
        "meta_score": 85,
        "price": Decimal("5.99"),
        "certification_id": payload["certification_id"],
    }, "The movie must be saved in the database."
    assert await get_relations(db_session, data["id"]) == {
        "genres": sorted(payload["genres_ids"]),
        "directors": payload["directors_ids"],
        "stars": payload["stars_ids"],
    }, "The movie must be linked to the given ids."
    assert (
        await get_relations(db_session, catalog.movie_id)
        == catalog.movie_relations
    ), "Other movies must keep their relations."


async def test_create_movie_duplicate(
    client: AsyncClient,
    db_session: AsyncSession,
    moderator: UserModel,
    auth_headers: Callable[[UserModel], dict[str, str]],
    catalog: Catalog,
) -> None:
    payload = movie_payload(catalog) | {
        "name": "Inception",
        "year": 2010,
        "time": 148,
    }

    response = await client.post(
        MOVIES_URL, json=payload, headers=auth_headers(moderator)
    )

    assert (
        response.status_code == 409
    ), "Expected status code 409 for the same name, year and time."
    assert response.json()["detail"] == (
        "A movie with the name 'Inception', release year 2010, "
        "time 148 already exists."
    )
    assert await count_movies(db_session) == 2, "No movie must be added."


@pytest.mark.parametrize(
    "field, value, detail",
    [
        pytest.param(
            "certification_id",
            NONEXISTENT_ID,
            "Certificate with the specified id was not found",
            id="certification",
        ),
        pytest.param(
            "genres_ids",
            [NONEXISTENT_ID, 998],
            "Genres not found: [998, 999]",
            id="genres",
        ),
        pytest.param(
            "directors_ids",
            [NONEXISTENT_ID],
            "Directors not found: [999]",
            id="directors",
        ),
        pytest.param(
            "stars_ids",
            [NONEXISTENT_ID],
            "Stars not found: [999]",
            id="stars",
        ),
    ],
)
async def test_create_movie_missing_related(
    client: AsyncClient,
    db_session: AsyncSession,
    moderator: UserModel,
    auth_headers: Callable[[UserModel], dict[str, str]],
    catalog: Catalog,
    field: str,
    value: int | list[int],
    detail: str,
) -> None:
    payload = movie_payload(catalog) | {field: value}

    response = await client.post(
        MOVIES_URL, json=payload, headers=auth_headers(moderator)
    )

    assert (
        response.status_code == 404
    ), f"Expected status code 404 for a missing id in {field}."
    assert response.json()["detail"] == detail
    assert await count_movies(db_session) == 2, "No movie must be added."


@pytest.mark.parametrize(
    "field, value",
    [
        pytest.param("year", 1894, id="year_before_cinema"),
        pytest.param("year", CURRENT_YEAR + 2, id="year_too_far_ahead"),
        pytest.param("imdb", 10.5, id="imdb_above_10"),
        pytest.param("price", "0", id="zero_price"),
        pytest.param("name", "x" * 256, id="name_too_long"),
        pytest.param("genres_ids", [], id="no_genres"),
    ],
)
async def test_create_movie_invalid_data(
    client: AsyncClient,
    db_session: AsyncSession,
    moderator: UserModel,
    auth_headers: Callable[[UserModel], dict[str, str]],
    catalog: Catalog,
    field: str,
    value: Any,
) -> None:
    payload = movie_payload(catalog) | {field: value}

    response = await client.post(
        MOVIES_URL, json=payload, headers=auth_headers(moderator)
    )

    assert (
        response.status_code == 422
    ), f"Expected status code 422 for an invalid {field}."
    assert response.json()["detail"][0]["loc"] == ["body", field]
    assert await count_movies(db_session) == 2, "No movie must be added."


# Moderator: update


async def test_update_movie_fields(
    client: AsyncClient,
    db_session: AsyncSession,
    moderator: UserModel,
    auth_headers: Callable[[UserModel], dict[str, str]],
    catalog: Catalog,
) -> None:
    response = await client.patch(
        f"{MOVIES_URL}{catalog.movie_id}/",
        json={"name": "Inception 2", "price": "6.49"},
        headers=auth_headers(moderator),
    )

    assert response.status_code == 200, "Expected status code 200."
    assert response.json() == {"detail": "Movie updated successfully."}

    fields = await get_movie_fields(db_session, catalog.movie_id)
    assert fields["name"] == "Inception 2", "The name must be updated."
    assert fields["price"] == Decimal("6.49"), "The price must be updated."
    assert fields["year"] == 2010, "Fields not sent must stay the same."
    assert (
        await get_relations(db_session, catalog.movie_id)
        == catalog.movie_relations
    ), "Relations not sent must stay the same."
    other_fields = await get_movie_fields(db_session, catalog.other_movie_id)
    assert (
        other_fields["name"] == "Shutter Island"
    ), "Other movies must not change."


async def test_update_movie_relations(
    client: AsyncClient,
    db_session: AsyncSession,
    moderator: UserModel,
    auth_headers: Callable[[UserModel], dict[str, str]],
    catalog: Catalog,
) -> None:
    new_genres = [catalog.genre_ids[2]]
    new_stars = [catalog.star_ids[2], catalog.star_ids[1]]

    response = await client.patch(
        f"{MOVIES_URL}{catalog.movie_id}/",
        json={"genres_ids": new_genres, "stars_ids": new_stars},
        headers=auth_headers(moderator),
    )

    assert response.status_code == 200, "Expected status code 200."
    assert await get_relations(db_session, catalog.movie_id) == {
        "genres": new_genres,
        "directors": catalog.movie_relations["directors"],
        "stars": sorted(new_stars),
    }, "The sent lists must replace the old ones; the rest must stay."
    assert (
        await get_relations(db_session, catalog.other_movie_id)
        == catalog.other_movie_relations
    ), "Other movies must keep their relations."


async def test_update_movie_explicit_nulls(
    client: AsyncClient,
    db_session: AsyncSession,
    moderator: UserModel,
    auth_headers: Callable[[UserModel], dict[str, str]],
    catalog: Catalog,
) -> None:
    response = await client.patch(
        f"{MOVIES_URL}{catalog.movie_id}/",
        json={"name": None, "meta_score": None},
        headers=auth_headers(moderator),
    )

    assert response.status_code == 200, "Expected status code 200."
    fields = await get_movie_fields(db_session, catalog.movie_id)
    assert (
        fields["name"] == "Inception"
    ), "Null for a required field must be skipped."
    assert fields["meta_score"] is None, "Null must clear meta_score."


async def test_update_movie_duplicate(
    client: AsyncClient,
    db_session: AsyncSession,
    moderator: UserModel,
    auth_headers: Callable[[UserModel], dict[str, str]],
    catalog: Catalog,
) -> None:
    response = await client.patch(
        f"{MOVIES_URL}{catalog.other_movie_id}/",
        json={"name": "Inception", "time": 148},
        headers=auth_headers(moderator),
    )

    assert (
        response.status_code == 409
    ), "Expected status code 409 for the same name, year and time."
    assert response.json()["detail"] == (
        "A movie with the name 'Inception', release year 2010, "
        "time 148 already exists."
    ), "The year that was not sent must come from the database."
    fields = await get_movie_fields(db_session, catalog.other_movie_id)
    assert (fields["name"], fields["time"]) == (
        "Shutter Island",
        138,
    ), "The movie must not change."


@pytest.mark.parametrize(
    "body, detail",
    [
        pytest.param(
            {"certification_id": NONEXISTENT_ID},
            "Certificate with the specified id was not found",
            id="certification",
        ),
        pytest.param(
            {"genres_ids": [NONEXISTENT_ID]},
            "Genres not found: [999]",
            id="genres",
        ),
        pytest.param(
            {"directors_ids": [NONEXISTENT_ID]},
            "Directors not found: [999]",
            id="directors",
        ),
        pytest.param(
            {"stars_ids": [NONEXISTENT_ID]},
            "Stars not found: [999]",
            id="stars",
        ),
    ],
)
async def test_update_movie_missing_related(
    client: AsyncClient,
    db_session: AsyncSession,
    moderator: UserModel,
    auth_headers: Callable[[UserModel], dict[str, str]],
    catalog: Catalog,
    body: dict[str, Any],
    detail: str,
) -> None:
    response = await client.patch(
        f"{MOVIES_URL}{catalog.movie_id}/",
        json=body,
        headers=auth_headers(moderator),
    )

    assert response.status_code == 404, "Expected status code 404."
    assert response.json()["detail"] == detail
    fields = await get_movie_fields(db_session, catalog.movie_id)
    assert (
        fields["certification_id"] == catalog.certification_ids[0]
    ), "The certification must not change."
    assert (
        await get_relations(db_session, catalog.movie_id)
        == catalog.movie_relations
    ), "Relations must not change."


async def test_update_movie_not_found(
    client: AsyncClient,
    moderator: UserModel,
    auth_headers: Callable[[UserModel], dict[str, str]],
    catalog: Catalog,
) -> None:
    response = await client.patch(
        f"{MOVIES_URL}{NONEXISTENT_ID}/",
        json={"price": "1.99"},
        headers=auth_headers(moderator),
    )

    assert (
        response.status_code == 404
    ), "Expected status code 404 for a nonexistent movie."
    assert (
        response.json()["detail"] == "Movie with the given ID was not found."
    )


# Moderator: delete


async def test_delete_movie_success(
    client: AsyncClient,
    db_session: AsyncSession,
    moderator: UserModel,
    auth_headers: Callable[[UserModel], dict[str, str]],
    catalog: Catalog,
) -> None:
    response = await client.delete(
        f"{MOVIES_URL}{catalog.movie_id}/",
        headers=auth_headers(moderator),
    )

    assert response.status_code == 204, "Expected status code 204."
    assert response.content == b"", "A 204 response must have no body."
    assert (
        await get_movie_fields(db_session, catalog.movie_id) is None
    ), "The movie must be deleted."
    assert await get_relations(db_session, catalog.movie_id) == {
        "genres": [],
        "directors": [],
        "stars": [],
    }, "The movie's links must be deleted with it."
    genres_count = await db_session.execute(
        select(func.count()).select_from(GenreModel)
    )
    assert genres_count.scalar_one() == 3, "Genres themselves must stay."
    assert (
        await get_relations(db_session, catalog.other_movie_id)
        == catalog.other_movie_relations
    ), "Other movies must keep their relations."


async def test_delete_movie_not_found(
    client: AsyncClient,
    db_session: AsyncSession,
    moderator: UserModel,
    auth_headers: Callable[[UserModel], dict[str, str]],
    catalog: Catalog,
) -> None:
    response = await client.delete(
        f"{MOVIES_URL}{NONEXISTENT_ID}/",
        headers=auth_headers(moderator),
    )

    assert (
        response.status_code == 404
    ), "Expected status code 404 for a nonexistent movie."
    assert await count_movies(db_session) == 2, "No movie must be deleted."
