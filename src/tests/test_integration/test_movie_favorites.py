import asyncio

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

import pytest

from httpx import URL, AsyncClient, Response
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from database import (
    CertificationModel,
    FavoriteMovieModel,
    GenreModel,
    MovieModel,
    StarModel,
    UserModel,
)


FAVORITES_URL = "/api/v1/favorites/movies/"
NONEXISTENT_ID = 999
MOVIE_NOT_FOUND = "Movie not found."
NO_MOVIES_FOUND = "No movies found."
ADDED = "Movie has been added to favorites."
ALREADY_ADDED = "Movie has already been added to favorites."


def favorite_url(movie_id: int) -> str:
    return f"{FAVORITES_URL}{movie_id}/"


@dataclass
class Scene:
    user_id: int
    other_user: UserModel
    movie_ids: dict[str, int]
    genre_ids: dict[str, int]
    favorites: set[tuple[int, int]]


@pytest.fixture
async def scene(
    db_session: AsyncSession,
    active_user: UserModel,
    create_user: Callable[..., Awaitable[UserModel]],
) -> Scene:
    other_user = await create_user("other_user@example.com")
    certification = CertificationModel(name="PG-13")
    drama = GenreModel(name="Drama")
    action = GenreModel(name="Action")
    crime = GenreModel(name="Crime")

    movies = {
        "Inception": MovieModel(
            name="Inception",
            year=2010,
            imdb=8.8,
            votes=2_400_000,
            price=Decimal("4.99"),
            description="A thief steals secrets through dreams.",
            stars=[StarModel(name="Leonardo DiCaprio")],
            genres=[action],
        ),
        "The Prestige": MovieModel(
            name="The Prestige",
            year=2006,
            imdb=8.5,
            votes=1_400_000,
            price=Decimal("2.99"),
            description="Two rival magicians fight over a trick.",
            stars=[StarModel(name="Christian Bale")],
            genres=[drama],
        ),
        "Dunkirk": MovieModel(
            name="Dunkirk",
            year=2017,
            imdb=7.8,
            votes=700_000,
            price=Decimal("5.99"),
            description="Allied soldiers wait for rescue on a beach.",
            stars=[StarModel(name="Tom Hardy")],
            genres=[drama, action],
        ),
        "Goodfellas": MovieModel(
            name="Goodfellas",
            year=1990,
            imdb=8.7,
            votes=1_200_000,
            price=Decimal("3.99"),
            description="A young man rises through the ranks of the mob.",
            stars=[StarModel(name="Robert De Niro")],
            genres=[crime, drama],
        ),
    }
    for movie in movies.values():
        movie.time = 120
        movie.certification = certification
    db_session.add_all(movies.values())
    await db_session.commit()

    movie_ids = {name: movie.id for name, movie in movies.items()}
    favorites = {
        (active_user.id, movie_ids["Inception"]),
        (active_user.id, movie_ids["The Prestige"]),
        (active_user.id, movie_ids["Dunkirk"]),
        (other_user.id, movie_ids["Inception"]),
        (other_user.id, movie_ids["Goodfellas"]),
    }
    db_session.add_all(
        [
            FavoriteMovieModel(user_id=user_id, movie_id=movie_id)
            for user_id, movie_id in favorites
        ]
    )
    await db_session.commit()

    return Scene(
        user_id=active_user.id,
        other_user=other_user,
        movie_ids=movie_ids,
        genre_ids={
            "Drama": drama.id,
            "Action": action.id,
            "Crime": crime.id,
        },
        favorites=favorites,
    )


async def get_favorites(db_session: AsyncSession) -> set[tuple[int, int]]:
    result = await db_session.execute(
        select(FavoriteMovieModel.user_id, FavoriteMovieModel.movie_id)
    )
    return {tuple(row) for row in result.all()}


async def assert_nothing_changed(
    db_session: AsyncSession, scene: Scene
) -> None:
    assert (
        await get_favorites(db_session) == scene.favorites
    ), "The request must not change any favorites."


def movie_names(response: Response) -> list[str]:
    return [movie["name"] for movie in response.json()["movies"]]


def link_params(link: str | None) -> dict[str, str] | None:
    if link is None:
        return None
    url = URL(link)
    assert url.path == FAVORITES_URL, "A page link must point to favorites."
    return dict(url.params)


@pytest.mark.parametrize(
    "method, movie_name",
    [
        ("POST", "Goodfellas"),
        ("DELETE", "Inception"),
        ("GET", None),
    ],
    ids=["add", "remove", "list"],
)
async def test_favorite_routes_reject_anonymous(
    client: AsyncClient,
    db_session: AsyncSession,
    scene: Scene,
    method: str,
    movie_name: str | None,
) -> None:
    url = (
        favorite_url(scene.movie_ids[movie_name])
        if movie_name
        else FAVORITES_URL
    )

    response = await client.request(method, url)

    assert (
        response.status_code == 401
    ), "Expected status code 401 without an access token."
    await assert_nothing_changed(db_session, scene)


@pytest.mark.parametrize("method", ["POST", "DELETE"])
async def test_favorite_routes_movie_not_found(
    client: AsyncClient,
    db_session: AsyncSession,
    scene: Scene,
    active_user: UserModel,
    auth_headers: Callable[[UserModel], dict[str, str]],
    method: str,
) -> None:
    response = await client.request(
        method,
        favorite_url(NONEXISTENT_ID),
        headers=auth_headers(active_user),
    )

    assert (
        response.status_code == 404
    ), "Expected status code 404 for a nonexistent movie."
    assert response.json()["detail"] == MOVIE_NOT_FOUND
    await assert_nothing_changed(db_session, scene)


async def test_add_favorite(
    client: AsyncClient,
    db_session: AsyncSession,
    scene: Scene,
    active_user: UserModel,
    auth_headers: Callable[[UserModel], dict[str, str]],
) -> None:
    movie_id = scene.movie_ids["Goodfellas"]

    response = await client.post(
        favorite_url(movie_id), headers=auth_headers(active_user)
    )

    assert response.status_code == 200, "Expected status code 200."
    assert response.json() == {"message": ADDED}, (
        "Another user's favorite must not count as the user's own."
    )
    assert await get_favorites(db_session) == scene.favorites | {
        (scene.user_id, movie_id)
    }, "Only the user's favorite for this movie must be added."


async def test_add_favorite_already_added(
    client: AsyncClient,
    db_session: AsyncSession,
    scene: Scene,
    active_user: UserModel,
    auth_headers: Callable[[UserModel], dict[str, str]],
) -> None:
    response = await client.post(
        favorite_url(scene.movie_ids["Inception"]),
        headers=auth_headers(active_user),
    )

    assert (
        response.status_code == 200
    ), "Adding a movie twice must not be an error."
    assert response.json() == {"message": ALREADY_ADDED}
    await assert_nothing_changed(db_session, scene)


async def test_add_favorite_simultaneous_requests(
    client: AsyncClient,
    db_session: AsyncSession,
    scene: Scene,
    active_user: UserModel,
    auth_headers: Callable[[UserModel], dict[str, str]],
) -> None:
    movie_id = scene.movie_ids["Goodfellas"]
    headers = auth_headers(active_user)

    responses = await asyncio.gather(
        client.post(favorite_url(movie_id), headers=headers),
        client.post(favorite_url(movie_id), headers=headers),
    )

    assert [response.status_code for response in responses] == [
        200,
        200,
    ], "A double tap must not end in a server error."
    assert {response.json()["message"] for response in responses} == {
        ADDED,
        ALREADY_ADDED,
    }
    assert await get_favorites(db_session) == scene.favorites | {
        (scene.user_id, movie_id)
    }, "A double tap must add exactly one favorite."


async def test_remove_favorite(
    client: AsyncClient,
    db_session: AsyncSession,
    scene: Scene,
    active_user: UserModel,
    auth_headers: Callable[[UserModel], dict[str, str]],
) -> None:
    movie_id = scene.movie_ids["Inception"]

    response = await client.delete(
        favorite_url(movie_id), headers=auth_headers(active_user)
    )

    assert response.status_code == 204, "Expected status code 204."
    assert response.content == b""
    assert await get_favorites(db_session) == scene.favorites - {
        (scene.user_id, movie_id)
    }, "Only the user's favorite for this movie must be removed."


async def test_remove_missing_favorite(
    client: AsyncClient,
    db_session: AsyncSession,
    scene: Scene,
    active_user: UserModel,
    auth_headers: Callable[[UserModel], dict[str, str]],
) -> None:
    response = await client.delete(
        favorite_url(scene.movie_ids["Goodfellas"]),
        headers=auth_headers(active_user),
    )

    assert (
        response.status_code == 204
    ), "Removing a movie that is not in favorites must still return 204."
    await assert_nothing_changed(db_session, scene)


@pytest.mark.parametrize(
    "owner, expected_names",
    [
        ("active_user", ["Inception", "The Prestige", "Dunkirk"]),
        ("other_user", ["Inception", "Goodfellas"]),
    ],
)
async def test_favorite_list_shows_only_own_movies(
    client: AsyncClient,
    scene: Scene,
    active_user: UserModel,
    auth_headers: Callable[[UserModel], dict[str, str]],
    owner: str,
    expected_names: list[str],
) -> None:
    user = active_user if owner == "active_user" else scene.other_user

    response = await client.get(FAVORITES_URL, headers=auth_headers(user))

    assert response.status_code == 200, "Expected status code 200."
    data = response.json()
    assert movie_names(response) == expected_names, (
        "The list must hold only the user's favorites, most voted first."
    )
    assert data["total_items"] == len(expected_names)
    assert data["total_pages"] == 1
    assert data["prev_page"] is None
    assert data["next_page"] is None


async def test_favorite_list_empty(
    client: AsyncClient,
    scene: Scene,
    create_user: Callable[..., Awaitable[UserModel]],
    auth_headers: Callable[[UserModel], dict[str, str]],
) -> None:
    newcomer = await create_user("newcomer@example.com")

    response = await client.get(FAVORITES_URL, headers=auth_headers(newcomer))

    assert (
        response.status_code == 404
    ), "Expected status code 404 when the user has no favorites."
    assert response.json()["detail"] == NO_MOVIES_FOUND


@pytest.mark.parametrize(
    "build_params, expected_names",
    [
        pytest.param(
            lambda scene: {"year": 2017}, ["Dunkirk"], id="year"
        ),
        pytest.param(
            lambda scene: {"minimum_imdb_rating": 8.6},
            ["Inception"],
            id="minimum_imdb_rating",
        ),
        pytest.param(
            lambda scene: {"genre_id": scene.genre_ids["Drama"]},
            ["The Prestige", "Dunkirk"],
            id="genre",
        ),
        pytest.param(
            lambda scene: {"search": "magicians"},
            ["The Prestige"],
            id="search_description",
        ),
        pytest.param(
            lambda scene: {"search": "hardy"},
            ["Dunkirk"],
            id="search_star",
        ),
        pytest.param(
            lambda scene: {"sort": "price"},
            ["The Prestige", "Inception", "Dunkirk"],
            id="sort_price",
        ),
        pytest.param(
            lambda scene: {"sort": "-year"},
            ["Dunkirk", "Inception", "The Prestige"],
            id="sort_year_desc",
        ),
    ],
)
async def test_favorite_list_filters(
    client: AsyncClient,
    scene: Scene,
    active_user: UserModel,
    auth_headers: Callable[[UserModel], dict[str, str]],
    build_params: Callable[[Scene], dict[str, Any]],
    expected_names: list[str],
) -> None:
    response = await client.get(
        FAVORITES_URL,
        params=build_params(scene),
        headers=auth_headers(active_user),
    )

    assert response.status_code == 200, "Expected status code 200."
    assert movie_names(response) == expected_names


@pytest.mark.parametrize(
    "build_params",
    [
        pytest.param(lambda scene: {"year": 1990}, id="year"),
        pytest.param(
            lambda scene: {"genre_id": scene.genre_ids["Crime"]}, id="genre"
        ),
        pytest.param(lambda scene: {"search": "mob"}, id="search"),
    ],
)
async def test_favorite_list_ignores_other_users_favorites(
    client: AsyncClient,
    scene: Scene,
    active_user: UserModel,
    auth_headers: Callable[[UserModel], dict[str, str]],
    build_params: Callable[[Scene], dict[str, Any]],
) -> None:
    response = await client.get(
        FAVORITES_URL,
        params=build_params(scene),
        headers=auth_headers(active_user),
    )

    assert response.status_code == 404, (
        "A movie that only another user added must not match the filters."
    )
    assert response.json()["detail"] == NO_MOVIES_FOUND


@pytest.mark.parametrize(
    "page, expected_names, expected_links",
    [
        pytest.param(
            1,
            ["The Prestige", "Inception"],
            (None, {"sort": "price", "page": "2", "per_page": "2"}),
            id="first_page",
        ),
        pytest.param(
            2,
            ["Dunkirk"],
            ({"sort": "price", "page": "1", "per_page": "2"}, None),
            id="last_page",
        ),
    ],
)
async def test_favorite_list_pages(
    client: AsyncClient,
    scene: Scene,
    active_user: UserModel,
    auth_headers: Callable[[UserModel], dict[str, str]],
    page: int,
    expected_names: list[str],
    expected_links: tuple[dict[str, str] | None, dict[str, str] | None],
) -> None:
    response = await client.get(
        FAVORITES_URL,
        params={"sort": "price", "page": page, "per_page": 2},
        headers=auth_headers(active_user),
    )

    assert response.status_code == 200, "Expected status code 200."
    data = response.json()
    assert movie_names(response) == expected_names
    assert data["total_items"] == 3
    assert data["total_pages"] == 2
    assert (
        link_params(data["prev_page"]),
        link_params(data["next_page"]),
    ) == expected_links, "Page links must keep the sort parameter."


async def test_favorite_list_page_out_of_range(
    client: AsyncClient,
    scene: Scene,
    active_user: UserModel,
    auth_headers: Callable[[UserModel], dict[str, str]],
) -> None:
    response = await client.get(
        FAVORITES_URL,
        params={"page": 2},
        headers=auth_headers(active_user),
    )

    assert (
        response.status_code == 404
    ), "Expected status code 404 for a page past the last one."
    assert response.json()["detail"] == NO_MOVIES_FOUND


async def test_favorite_pair_is_unique(
    db_session: AsyncSession,
    scene: Scene,
) -> None:
    db_session.add(
        FavoriteMovieModel(
            user_id=scene.user_id, movie_id=scene.movie_ids["Inception"]
        )
    )

    with pytest.raises(IntegrityError):
        await db_session.commit()
    await db_session.rollback()

    await assert_nothing_changed(db_session, scene)
