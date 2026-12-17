from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

import pytest

from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from database import (
    Base,
    CertificationModel,
    MovieModel,
    RatingModel,
    ReactionModel,
    UserModel,
)


NONEXISTENT_ID = 999
MOVIE_NOT_FOUND = "Movie not found."


def reaction_url(movie_id: int) -> str:
    return f"/api/v1/cinema/movies/{movie_id}/reaction/"


def rating_url(movie_id: int) -> str:
    return f"/api/v1/cinema/movies/{movie_id}/rating/"


def movie_url(movie_id: int) -> str:
    return f"/api/v1/cinema/movies/{movie_id}/"


@dataclass
class Scene:
    user_id: int
    other_user_id: int
    movie_id: int
    other_movie_id: int
    noise_reactions: set[tuple[int, int, str]]
    noise_ratings: set[tuple[int, int, int]]


@pytest.fixture
async def scene(
    db_session: AsyncSession,
    active_user: UserModel,
    create_user: Callable[..., Awaitable[UserModel]],
) -> Scene:
    other_user = await create_user("other_user@example.com")
    certification = CertificationModel(name="PG-13")
    movie = MovieModel(
        name="Inception",
        year=2010,
        time=148,
        imdb=8.8,
        votes=2_400_000,
        description="A thief steals secrets through dreams.",
        price=Decimal("4.99"),
        certification=certification,
    )
    other_movie = MovieModel(
        name="Shutter Island",
        year=2010,
        time=138,
        imdb=8.2,
        votes=1_400_000,
        description="A marshal investigates a hospital on an island.",
        price=Decimal("3.99"),
        certification=certification,
    )
    db_session.add_all([movie, other_movie])
    await db_session.commit()

    noise_reactions = {
        (other_user.id, movie.id, "like"),
        (active_user.id, other_movie.id, "dislike"),
    }
    noise_ratings = {
        (other_user.id, movie.id, 3),
        (active_user.id, other_movie.id, 5),
    }
    db_session.add_all(
        [
            ReactionModel(user_id=user_id, movie_id=movie_id, reaction=value)
            for user_id, movie_id, value in noise_reactions
        ]
        + [
            RatingModel(user_id=user_id, movie_id=movie_id, rating=value)
            for user_id, movie_id, value in noise_ratings
        ]
    )
    await db_session.commit()

    return Scene(
        user_id=active_user.id,
        other_user_id=other_user.id,
        movie_id=movie.id,
        other_movie_id=other_movie.id,
        noise_reactions=noise_reactions,
        noise_ratings=noise_ratings,
    )


async def add_row(db_session: AsyncSession, row: Base) -> None:
    db_session.add(row)
    await db_session.commit()


async def get_reactions(db_session: AsyncSession) -> set[tuple[int, int, str]]:
    result = await db_session.execute(
        select(
            ReactionModel.user_id,
            ReactionModel.movie_id,
            ReactionModel.reaction,
        )
    )
    return {
        (user_id, movie_id, reaction.value)
        for user_id, movie_id, reaction in result.all()
    }


async def get_ratings(db_session: AsyncSession) -> set[tuple[int, int, int]]:
    result = await db_session.execute(
        select(RatingModel.user_id, RatingModel.movie_id, RatingModel.rating)
    )
    return {tuple(row) for row in result.all()}


async def assert_nothing_changed(
    db_session: AsyncSession, scene: Scene
) -> None:
    assert (
        await get_reactions(db_session) == scene.noise_reactions
    ), "A rejected request must not change reactions."
    assert (
        await get_ratings(db_session) == scene.noise_ratings
    ), "A rejected request must not change ratings."


@pytest.mark.parametrize(
    "method, build_url, body",
    [
        ("POST", reaction_url, {"reaction": "like"}),
        ("PUT", rating_url, {"rating": 7}),
        ("DELETE", rating_url, None),
    ],
)
async def test_reaction_routes_reject_anonymous(
    client: AsyncClient,
    db_session: AsyncSession,
    scene: Scene,
    method: str,
    build_url: Callable[[int], str],
    body: dict[str, Any] | None,
) -> None:
    response = await client.request(
        method, build_url(scene.movie_id), json=body
    )

    assert (
        response.status_code == 401
    ), "Expected status code 401 without an access token."
    await assert_nothing_changed(db_session, scene)


@pytest.mark.parametrize(
    "method, build_url, body",
    [
        ("POST", reaction_url, {"reaction": "like"}),
        ("PUT", rating_url, {"rating": 7}),
        ("DELETE", rating_url, None),
    ],
)
async def test_reaction_routes_movie_not_found(
    client: AsyncClient,
    db_session: AsyncSession,
    scene: Scene,
    active_user: UserModel,
    auth_headers: Callable[[UserModel], dict[str, str]],
    method: str,
    build_url: Callable[[int], str],
    body: dict[str, Any] | None,
) -> None:
    response = await client.request(
        method,
        build_url(NONEXISTENT_ID),
        json=body,
        headers=auth_headers(active_user),
    )

    assert (
        response.status_code == 404
    ), "Expected status code 404 for a nonexistent movie."
    assert response.json()["detail"] == MOVIE_NOT_FOUND
    await assert_nothing_changed(db_session, scene)


@pytest.mark.parametrize(
    "value, message",
    [
        ("like", "You liked this movie."),
        ("dislike", "You disliked this movie."),
    ],
)
async def test_set_reaction(
    client: AsyncClient,
    db_session: AsyncSession,
    scene: Scene,
    active_user: UserModel,
    auth_headers: Callable[[UserModel], dict[str, str]],
    value: str,
    message: str,
) -> None:
    response = await client.post(
        reaction_url(scene.movie_id),
        json={"reaction": value},
        headers=auth_headers(active_user),
    )

    assert response.status_code == 200, "Expected status code 200."
    assert response.json() == {"reaction": value, "message": message}
    assert await get_reactions(db_session) == scene.noise_reactions | {
        (scene.user_id, scene.movie_id, value)
    }, "Only the user's reaction to this movie must be added."


@pytest.mark.parametrize("value", ["like", "dislike"])
async def test_same_reaction_removes_it(
    client: AsyncClient,
    db_session: AsyncSession,
    scene: Scene,
    active_user: UserModel,
    auth_headers: Callable[[UserModel], dict[str, str]],
    value: str,
) -> None:
    await add_row(
        db_session,
        ReactionModel(
            user_id=scene.user_id, movie_id=scene.movie_id, reaction=value
        ),
    )

    response = await client.post(
        reaction_url(scene.movie_id),
        json={"reaction": value},
        headers=auth_headers(active_user),
    )

    assert response.status_code == 200, "Expected status code 200."
    assert response.json() == {
        "reaction": None,
        "message": "You removed your reaction.",
    }
    assert (
        await get_reactions(db_session) == scene.noise_reactions
    ), "Only the user's reaction to this movie must be removed."


@pytest.mark.parametrize(
    "old, new, message",
    [
        ("like", "dislike", "You disliked this movie."),
        ("dislike", "like", "You liked this movie."),
    ],
)
async def test_other_reaction_switches_it(
    client: AsyncClient,
    db_session: AsyncSession,
    scene: Scene,
    active_user: UserModel,
    auth_headers: Callable[[UserModel], dict[str, str]],
    old: str,
    new: str,
    message: str,
) -> None:
    await add_row(
        db_session,
        ReactionModel(
            user_id=scene.user_id, movie_id=scene.movie_id, reaction=old
        ),
    )

    response = await client.post(
        reaction_url(scene.movie_id),
        json={"reaction": new},
        headers=auth_headers(active_user),
    )

    assert response.status_code == 200, "Expected status code 200."
    assert response.json() == {"reaction": new, "message": message}
    assert await get_reactions(db_session) == scene.noise_reactions | {
        (scene.user_id, scene.movie_id, new)
    }, "The user must keep exactly one reaction, the new one."


@pytest.mark.parametrize(
    "body",
    [{}, {"reaction": None}, {"reaction": "love"}],
)
async def test_set_reaction_invalid_body(
    client: AsyncClient,
    db_session: AsyncSession,
    scene: Scene,
    active_user: UserModel,
    auth_headers: Callable[[UserModel], dict[str, str]],
    body: dict[str, Any],
) -> None:
    response = await client.post(
        reaction_url(scene.movie_id),
        json=body,
        headers=auth_headers(active_user),
    )

    assert (
        response.status_code == 422
    ), "Expected status code 422 for an invalid reaction."
    assert response.json()["detail"][0]["loc"] == ["body", "reaction"]
    await assert_nothing_changed(db_session, scene)


@pytest.mark.parametrize("value", [1, 7, 10])
async def test_set_rating_creates_it(
    client: AsyncClient,
    db_session: AsyncSession,
    scene: Scene,
    active_user: UserModel,
    auth_headers: Callable[[UserModel], dict[str, str]],
    value: int,
) -> None:
    response = await client.put(
        rating_url(scene.movie_id),
        json={"rating": value},
        headers=auth_headers(active_user),
    )

    assert response.status_code == 200, "Expected status code 200."
    assert response.json() == {"message": f"You rated this movie {value}."}
    assert await get_ratings(db_session) == scene.noise_ratings | {
        (scene.user_id, scene.movie_id, value)
    }, "Only the user's rating for this movie must be added."


async def test_set_rating_updates_it(
    client: AsyncClient,
    db_session: AsyncSession,
    scene: Scene,
    active_user: UserModel,
    auth_headers: Callable[[UserModel], dict[str, str]],
) -> None:
    await add_row(
        db_session,
        RatingModel(user_id=scene.user_id, movie_id=scene.movie_id, rating=8),
    )

    response = await client.put(
        rating_url(scene.movie_id),
        json={"rating": 9},
        headers=auth_headers(active_user),
    )

    assert response.status_code == 200, "Expected status code 200."
    assert response.json() == {"message": "You rated this movie 9."}
    assert await get_ratings(db_session) == scene.noise_ratings | {
        (scene.user_id, scene.movie_id, 9)
    }, "The user must keep exactly one rating, the new one."


@pytest.mark.parametrize(
    "body",
    [{}, {"rating": None}, {"rating": 0}, {"rating": 11}, {"rating": "ten"}],
)
async def test_set_rating_invalid_body(
    client: AsyncClient,
    db_session: AsyncSession,
    scene: Scene,
    active_user: UserModel,
    auth_headers: Callable[[UserModel], dict[str, str]],
    body: dict[str, Any],
) -> None:
    response = await client.put(
        rating_url(scene.movie_id),
        json=body,
        headers=auth_headers(active_user),
    )

    assert (
        response.status_code == 422
    ), "Expected status code 422 for an invalid rating."
    assert response.json()["detail"][0]["loc"] == ["body", "rating"]
    await assert_nothing_changed(db_session, scene)


async def test_delete_rating(
    client: AsyncClient,
    db_session: AsyncSession,
    scene: Scene,
    active_user: UserModel,
    auth_headers: Callable[[UserModel], dict[str, str]],
) -> None:
    await add_row(
        db_session,
        RatingModel(user_id=scene.user_id, movie_id=scene.movie_id, rating=8),
    )

    response = await client.delete(
        rating_url(scene.movie_id), headers=auth_headers(active_user)
    )

    assert response.status_code == 204, "Expected status code 204."
    assert response.content == b""
    assert (
        await get_ratings(db_session) == scene.noise_ratings
    ), "Only the user's rating for this movie must be removed."


async def test_delete_missing_rating(
    client: AsyncClient,
    db_session: AsyncSession,
    scene: Scene,
    active_user: UserModel,
    auth_headers: Callable[[UserModel], dict[str, str]],
) -> None:
    response = await client.delete(
        rating_url(scene.movie_id), headers=auth_headers(active_user)
    )

    assert (
        response.status_code == 204
    ), "Deleting a rating that does not exist must still return 204."
    await assert_nothing_changed(db_session, scene)


@pytest.mark.parametrize(
    "build_row",
    [
        lambda scene: ReactionModel(
            user_id=scene.other_user_id,
            movie_id=scene.movie_id,
            reaction="dislike",
        ),
        lambda scene: RatingModel(
            user_id=scene.other_user_id, movie_id=scene.movie_id, rating=9
        ),
        lambda scene: RatingModel(
            user_id=scene.user_id, movie_id=scene.movie_id, rating=0
        ),
        lambda scene: RatingModel(
            user_id=scene.user_id, movie_id=scene.movie_id, rating=11
        ),
    ],
    ids=[
        "second_reaction",
        "second_rating",
        "rating_below_1",
        "rating_above_10",
    ],
)
async def test_database_constraints(
    db_session: AsyncSession,
    scene: Scene,
    build_row: Callable[[Scene], Base],
) -> None:
    db_session.add(build_row(scene))

    with pytest.raises(IntegrityError):
        await db_session.commit()
    await db_session.rollback()

    await assert_nothing_changed(db_session, scene)


async def get_average_rating(client: AsyncClient, movie_id: int) -> Any:
    response = await client.get(movie_url(movie_id))
    assert response.status_code == 200, "Expected status code 200."
    return response.json()["avg_rating"]


@pytest.mark.parametrize(
    "extra_ratings, expected",
    [
        ([], 3.0),
        ([8], 5.5),
        ([8, 9], 6.7),
    ],
    ids=["one_rating", "two_ratings", "rounded_to_one_decimal"],
)
async def test_movie_detail_average_rating(
    client: AsyncClient,
    db_session: AsyncSession,
    scene: Scene,
    create_user: Callable[..., Awaitable[UserModel]],
    extra_ratings: list[int],
    expected: float,
) -> None:
    for number, value in enumerate(extra_ratings):
        rater = await create_user(f"rater_{number}@example.com")
        await add_row(
            db_session,
            RatingModel(
                user_id=rater.id, movie_id=scene.movie_id, rating=value
            ),
        )

    assert (
        await get_average_rating(client, scene.movie_id) == expected
    ), "The average must count only this movie's ratings."
    assert (
        await get_average_rating(client, scene.other_movie_id) == 5.0
    ), "Ratings of one movie must not change the average of another."


async def test_movie_detail_without_ratings(
    client: AsyncClient,
    db_session: AsyncSession,
    scene: Scene,
) -> None:
    movie = MovieModel(
        name="Memento",
        year=2000,
        time=113,
        imdb=8.4,
        votes=1_300_000,
        description="A man with no short-term memory hunts a killer.",
        price=Decimal("2.99"),
        certification=CertificationModel(name="R"),
    )
    await add_row(db_session, movie)

    assert (
        await get_average_rating(client, movie.id) is None
    ), "A movie without ratings must have a null average."


async def test_movie_detail_average_follows_rating_routes(
    client: AsyncClient,
    scene: Scene,
    active_user: UserModel,
    auth_headers: Callable[[UserModel], dict[str, str]],
) -> None:
    await client.put(
        rating_url(scene.movie_id),
        json={"rating": 9},
        headers=auth_headers(active_user),
    )
    assert (
        await get_average_rating(client, scene.movie_id) == 6.0
    ), "A new rating must be counted in the average."

    await client.delete(
        rating_url(scene.movie_id), headers=auth_headers(active_user)
    )
    assert (
        await get_average_rating(client, scene.movie_id) == 3.0
    ), "A deleted rating must leave the average."
