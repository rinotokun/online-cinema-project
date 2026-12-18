from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any, Optional
from unittest.mock import patch

import pytest

from httpx import URL, AsyncClient, Response
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from database import (
    CertificationModel,
    CommentLikeModel,
    CommentModel,
    MovieModel,
    UserModel,
)
from tests.doubles.stubs.emails import StubEmailSender


NONEXISTENT_ID = 999
MOVIE_NOT_FOUND = "Movie not found."
COMMENT_NOT_FOUND = "Comment not found."
NO_COMMENTS_FOUND = "No comments found."
LIKED = "You liked a comment."
UNLIKED = "You removed your like from the comment."
ALREADY_LIKED = "You have already liked this comment."
ITEM_KEYS = {
    "text",
    "id",
    "created_at",
    "user_id",
    "movie_id",
    "parent_id",
    "total_replies",
}

CommentRow = tuple[str, int, int, Optional[int]]


def comments_url(movie_id: int) -> str:
    return f"/api/v1/cinema/movies/{movie_id}/comments/"


def replies_url(movie_id: int, comment_id: int) -> str:
    return f"{comments_url(movie_id)}{comment_id}/replies/"


def like_url(movie_id: int, comment_id: int) -> str:
    return f"{comments_url(movie_id)}{comment_id}/like/"


def at(hour: int, minute: int = 0) -> datetime:
    return datetime(2026, 12, 18, hour, minute, tzinfo=timezone.utc)


@dataclass
class Scene:
    author: UserModel
    other_user: UserModel
    third_user: UserModel
    movie_id: int
    other_movie_id: int
    empty_movie_id: int
    comment_ids: dict[str, int]
    comments: set[CommentRow]
    likes: set[tuple[int, int]]


@pytest.fixture
async def scene(
    db_session: AsyncSession,
    active_user: UserModel,
    create_user: Callable[..., Awaitable[UserModel]],
) -> Scene:
    other_user = await create_user("other_user@example.com")
    third_user = await create_user("third_user@example.com")
    certification = CertificationModel(name="PG-13")
    movies = [
        MovieModel(
            name="Inception",
            year=2010,
            time=148,
            imdb=8.8,
            votes=2_400_000,
            description="A thief steals secrets through dreams.",
            price=Decimal("4.99"),
            certification=certification,
        ),
        MovieModel(
            name="Shutter Island",
            year=2010,
            time=138,
            imdb=8.2,
            votes=1_400_000,
            description="A marshal investigates a hospital on an island.",
            price=Decimal("3.99"),
            certification=certification,
        ),
        MovieModel(
            name="Dunkirk",
            year=2017,
            time=106,
            imdb=7.8,
            votes=700_000,
            description="Allied soldiers wait for rescue on a beach.",
            price=Decimal("5.99"),
            certification=certification,
        ),
    ]
    db_session.add_all(movies)
    await db_session.commit()
    movie, other_movie, empty_movie = movies

    comments = {
        "root_old": CommentModel(
            text="The ending still gives me chills.",
            created_at=at(10),
            user_id=active_user.id,
            movie_id=movie.id,
        ),
        "root_twin": CommentModel(
            text="Great soundtrack.",
            created_at=at(11),
            user_id=other_user.id,
            movie_id=movie.id,
        ),
        "root_new": CommentModel(
            text="Nolan at his best.",
            created_at=at(11),
            user_id=active_user.id,
            movie_id=movie.id,
        ),
        "other_root": CommentModel(
            text="That island is creepy.",
            created_at=at(12),
            user_id=active_user.id,
            movie_id=other_movie.id,
        ),
    }
    db_session.add_all(comments.values())
    await db_session.commit()

    replies = {
        "reply_first": CommentModel(
            text="Same here.",
            created_at=at(10, 5),
            user_id=other_user.id,
            movie_id=movie.id,
            parent_id=comments["root_old"].id,
        ),
        "reply_second": CommentModel(
            text="Thanks for watching!",
            created_at=at(10, 10),
            user_id=active_user.id,
            movie_id=movie.id,
            parent_id=comments["root_old"].id,
        ),
        "other_reply": CommentModel(
            text="Agreed.",
            created_at=at(12, 5),
            user_id=other_user.id,
            movie_id=other_movie.id,
            parent_id=comments["other_root"].id,
        ),
    }
    db_session.add_all(replies.values())
    await db_session.commit()
    comments.update(replies)

    nested_reply = CommentModel(
        text="Glad you agree.",
        created_at=at(10, 20),
        user_id=active_user.id,
        movie_id=movie.id,
        parent_id=replies["reply_first"].id,
    )
    db_session.add(nested_reply)
    await db_session.commit()
    comments["reply_nested"] = nested_reply

    comment_ids = {name: comment.id for name, comment in comments.items()}
    likes = {
        (other_user.id, comment_ids["root_old"]),
        (third_user.id, comment_ids["root_old"]),
        (third_user.id, comment_ids["root_twin"]),
        (active_user.id, comment_ids["other_root"]),
    }
    db_session.add_all(
        [
            CommentLikeModel(user_id=user_id, comment_id=comment_id)
            for user_id, comment_id in likes
        ]
    )
    await db_session.commit()

    return Scene(
        author=active_user,
        other_user=other_user,
        third_user=third_user,
        movie_id=movie.id,
        other_movie_id=other_movie.id,
        empty_movie_id=empty_movie.id,
        comment_ids=comment_ids,
        comments={
            (
                comment.text,
                comment.user_id,
                comment.movie_id,
                comment.parent_id,
            )
            for comment in comments.values()
        },
        likes=likes,
    )


async def get_comments(db_session: AsyncSession) -> set[CommentRow]:
    result = await db_session.execute(
        select(
            CommentModel.text,
            CommentModel.user_id,
            CommentModel.movie_id,
            CommentModel.parent_id,
        )
    )
    return {tuple(row) for row in result.all()}


async def get_likes(db_session: AsyncSession) -> set[tuple[int, int]]:
    result = await db_session.execute(
        select(CommentLikeModel.user_id, CommentLikeModel.comment_id)
    )
    return {tuple(row) for row in result.all()}


async def assert_nothing_changed(
    db_session: AsyncSession, scene: Scene
) -> None:
    assert (
        await get_comments(db_session) == scene.comments
    ), "The request must not change any comments."
    assert (
        await get_likes(db_session) == scene.likes
    ), "The request must not change any likes."


def listed_ids(response: Response) -> list[int]:
    return [comment["id"] for comment in response.json()["comments"]]


def listed_replies_counts(response: Response) -> list[int]:
    return [
        comment["total_replies"] for comment in response.json()["comments"]
    ]


def link_params(link: Optional[str], path: str) -> Optional[dict[str, str]]:
    if link is None:
        return None
    url = URL(link)
    assert url.path == path, "A page link must point to the same list."
    return dict(url.params)


@pytest.mark.parametrize(
    "build_url",
    [
        pytest.param(
            lambda scene: comments_url(scene.movie_id), id="comment"
        ),
        pytest.param(
            lambda scene: replies_url(
                scene.movie_id, scene.comment_ids["root_old"]
            ),
            id="reply",
        ),
        pytest.param(
            lambda scene: like_url(
                scene.movie_id, scene.comment_ids["root_twin"]
            ),
            id="like",
        ),
    ],
)
async def test_comment_writes_reject_anonymous(
    client: AsyncClient,
    db_session: AsyncSession,
    scene: Scene,
    build_url: Callable[[Scene], str],
) -> None:
    response = await client.post(build_url(scene), json={"text": "Hello"})

    assert (
        response.status_code == 401
    ), "Expected status code 401 without an access token."
    await assert_nothing_changed(db_session, scene)


async def test_create_comment(
    client: AsyncClient,
    db_session: AsyncSession,
    scene: Scene,
    auth_headers: Callable[[UserModel], dict[str, str]],
) -> None:
    response = await client.post(
        comments_url(scene.movie_id),
        json={"text": "  A dream within a dream.\n"},
        headers=auth_headers(scene.author),
    )

    assert response.status_code == 201, "Expected status code 201."
    data = response.json()
    assert data["text"] == "A dream within a dream.", (
        "The text must be saved without surrounding whitespace."
    )
    assert data["user_id"] == scene.author.id
    assert data["movie_id"] == scene.movie_id
    assert data["parent_id"] is None, "A comment must be top-level."
    assert data["created_at"]
    assert "total_replies" not in data
    assert await get_comments(db_session) == scene.comments | {
        ("A dream within a dream.", scene.author.id, scene.movie_id, None)
    }, "Exactly one top-level comment must be added."


async def test_create_comment_max_length_after_strip(
    client: AsyncClient,
    db_session: AsyncSession,
    scene: Scene,
    auth_headers: Callable[[UserModel], dict[str, str]],
) -> None:
    text = "a" * 1500

    response = await client.post(
        comments_url(scene.movie_id),
        json={"text": f"  {text}  "},
        headers=auth_headers(scene.author),
    )

    assert response.status_code == 201, (
        "1500 characters after trimming must be accepted."
    )
    assert response.json()["text"] == text


@pytest.mark.parametrize(
    "payload",
    [
        pytest.param({"text": ""}, id="empty"),
        pytest.param({"text": "  \n\t "}, id="whitespace"),
        pytest.param({"text": "a" * 1501}, id="too_long"),
        pytest.param({"text": 123}, id="not_a_string"),
        pytest.param({}, id="missing"),
    ],
)
async def test_create_comment_invalid_text(
    client: AsyncClient,
    db_session: AsyncSession,
    scene: Scene,
    auth_headers: Callable[[UserModel], dict[str, str]],
    payload: dict[str, Any],
) -> None:
    response = await client.post(
        comments_url(scene.movie_id),
        json=payload,
        headers=auth_headers(scene.author),
    )

    assert (
        response.status_code == 422
    ), "Expected status code 422 for invalid text."
    assert response.json()["detail"][0]["loc"] == ["body", "text"]
    await assert_nothing_changed(db_session, scene)


async def test_create_comment_movie_not_found(
    client: AsyncClient,
    db_session: AsyncSession,
    scene: Scene,
    auth_headers: Callable[[UserModel], dict[str, str]],
) -> None:
    response = await client.post(
        comments_url(NONEXISTENT_ID),
        json={"text": "Hello"},
        headers=auth_headers(scene.author),
    )

    assert (
        response.status_code == 404
    ), "Expected status code 404 for a nonexistent movie."
    assert response.json()["detail"] == MOVIE_NOT_FOUND
    await assert_nothing_changed(db_session, scene)


async def test_create_comment_db_error(
    client: AsyncClient,
    db_session: AsyncSession,
    scene: Scene,
    auth_headers: Callable[[UserModel], dict[str, str]],
) -> None:
    with patch(
        "routes.comments.AsyncSession.commit", side_effect=SQLAlchemyError
    ):
        response = await client.post(
            comments_url(scene.movie_id),
            json={"text": "Hello"},
            headers=auth_headers(scene.author),
        )

    assert (
        response.status_code == 500
    ), "Expected status code 500 for a database error."
    assert response.json()["detail"] == (
        "An error occurred during comment creation."
    )
    await assert_nothing_changed(db_session, scene)


@pytest.mark.parametrize(
    "parent_name, replier_name, recipient_name",
    [
        pytest.param(
            "root_old", "other_user", "author", id="reply_to_comment"
        ),
        pytest.param(
            "reply_first", "author", "other_user", id="reply_to_reply"
        ),
    ],
)
async def test_create_reply(
    client: AsyncClient,
    db_session: AsyncSession,
    scene: Scene,
    auth_headers: Callable[[UserModel], dict[str, str]],
    email_sender_stub: StubEmailSender,
    parent_name: str,
    replier_name: str,
    recipient_name: str,
) -> None:
    parent_id = scene.comment_ids[parent_name]
    replier = getattr(scene, replier_name)
    recipient = getattr(scene, recipient_name)

    with patch.object(
        email_sender_stub, "send_comment_reply_email"
    ) as mock_email:
        response = await client.post(
            replies_url(scene.movie_id, parent_id),
            json={"text": "  Totally agree.  "},
            headers=auth_headers(replier),
        )

    assert response.status_code == 201, "Expected status code 201."
    data = response.json()
    assert data["parent_id"] == parent_id, (
        "The reply must point to the comment it answers."
    )
    assert data["user_id"] == replier.id
    assert data["movie_id"] == scene.movie_id
    assert data["text"] == "Totally agree."
    assert await get_comments(db_session) == scene.comments | {
        ("Totally agree.", replier.id, scene.movie_id, parent_id)
    }, "Exactly one reply must be added."

    mock_email.assert_awaited_once()
    assert mock_email.await_args.args == (
        recipient.email,
        replier.id,
        "Inception",
        "Totally agree.",
    ), "The email must go to the author of the answered comment."


async def test_create_reply_to_own_comment_sends_no_email(
    client: AsyncClient,
    db_session: AsyncSession,
    scene: Scene,
    auth_headers: Callable[[UserModel], dict[str, str]],
    email_sender_stub: StubEmailSender,
) -> None:
    parent_id = scene.comment_ids["root_old"]

    with patch.object(
        email_sender_stub, "send_comment_reply_email"
    ) as mock_email:
        response = await client.post(
            replies_url(scene.movie_id, parent_id),
            json={"text": "One more thought."},
            headers=auth_headers(scene.author),
        )

    assert response.status_code == 201, "Expected status code 201."
    assert await get_comments(db_session) == scene.comments | {
        ("One more thought.", scene.author.id, scene.movie_id, parent_id)
    }
    mock_email.assert_not_awaited()


@pytest.mark.parametrize(
    "build_url, expected_detail",
    [
        pytest.param(
            lambda scene: replies_url(
                NONEXISTENT_ID, scene.comment_ids["root_old"]
            ),
            MOVIE_NOT_FOUND,
            id="movie",
        ),
        pytest.param(
            lambda scene: replies_url(scene.movie_id, NONEXISTENT_ID),
            COMMENT_NOT_FOUND,
            id="comment",
        ),
        pytest.param(
            lambda scene: replies_url(
                scene.movie_id, scene.comment_ids["other_root"]
            ),
            COMMENT_NOT_FOUND,
            id="comment_of_another_movie",
        ),
    ],
)
async def test_create_reply_not_found(
    client: AsyncClient,
    db_session: AsyncSession,
    scene: Scene,
    auth_headers: Callable[[UserModel], dict[str, str]],
    email_sender_stub: StubEmailSender,
    build_url: Callable[[Scene], str],
    expected_detail: str,
) -> None:
    with patch.object(
        email_sender_stub, "send_comment_reply_email"
    ) as mock_email:
        response = await client.post(
            build_url(scene),
            json={"text": "Hello"},
            headers=auth_headers(scene.other_user),
        )

    assert response.status_code == 404, "Expected status code 404."
    assert response.json()["detail"] == expected_detail
    await assert_nothing_changed(db_session, scene)
    mock_email.assert_not_awaited()


async def test_create_reply_invalid_text(
    client: AsyncClient,
    db_session: AsyncSession,
    scene: Scene,
    auth_headers: Callable[[UserModel], dict[str, str]],
) -> None:
    response = await client.post(
        replies_url(scene.movie_id, scene.comment_ids["root_old"]),
        json={"text": "   "},
        headers=auth_headers(scene.other_user),
    )

    assert (
        response.status_code == 422
    ), "Expected status code 422 for whitespace-only text."
    assert response.json()["detail"][0]["loc"] == ["body", "text"]
    await assert_nothing_changed(db_session, scene)


async def test_create_reply_db_error(
    client: AsyncClient,
    db_session: AsyncSession,
    scene: Scene,
    auth_headers: Callable[[UserModel], dict[str, str]],
    email_sender_stub: StubEmailSender,
) -> None:
    with (
        patch(
            "routes.comments.AsyncSession.commit",
            side_effect=SQLAlchemyError,
        ),
        patch.object(
            email_sender_stub, "send_comment_reply_email"
        ) as mock_email,
    ):
        response = await client.post(
            replies_url(scene.movie_id, scene.comment_ids["root_old"]),
            json={"text": "Hello"},
            headers=auth_headers(scene.other_user),
        )

    assert (
        response.status_code == 500
    ), "Expected status code 500 for a database error."
    assert response.json()["detail"] == (
        "An error occurred during reply creation."
    )
    await assert_nothing_changed(db_session, scene)
    mock_email.assert_not_awaited()


async def test_comment_list_is_public(
    client: AsyncClient,
    scene: Scene,
) -> None:
    response = await client.get(comments_url(scene.movie_id))

    assert response.status_code == 200, "Expected status code 200."
    data = response.json()
    assert listed_ids(response) == [
        scene.comment_ids["root_new"],
        scene.comment_ids["root_twin"],
        scene.comment_ids["root_old"],
    ], (
        "Only this movie's top-level comments, newest first, "
        "the later id first on equal time."
    )
    assert listed_replies_counts(response) == [0, 0, 2], (
        "total_replies must count only direct replies."
    )
    assert set(data["comments"][0]) == ITEM_KEYS
    assert data["total_items"] == 3
    assert data["total_pages"] == 1
    assert data["prev_page"] is None
    assert data["next_page"] is None


@pytest.mark.parametrize(
    "page, expected_names, expected_links",
    [
        pytest.param(
            1,
            ["root_new", "root_twin"],
            (None, {"page": "2", "per_page": "2"}),
            id="first_page",
        ),
        pytest.param(
            2,
            ["root_old"],
            ({"page": "1", "per_page": "2"}, None),
            id="last_page",
        ),
    ],
)
async def test_comment_list_pages(
    client: AsyncClient,
    scene: Scene,
    page: int,
    expected_names: list[str],
    expected_links: tuple[
        Optional[dict[str, str]], Optional[dict[str, str]]
    ],
) -> None:
    path = comments_url(scene.movie_id)

    response = await client.get(path, params={"page": page, "per_page": 2})

    assert response.status_code == 200, "Expected status code 200."
    data = response.json()
    assert listed_ids(response) == [
        scene.comment_ids[name] for name in expected_names
    ]
    assert data["total_items"] == 3
    assert data["total_pages"] == 2
    assert (
        link_params(data["prev_page"], path),
        link_params(data["next_page"], path),
    ) == expected_links, "Page links must keep per_page."


@pytest.mark.parametrize(
    "build_url, params, expected_detail",
    [
        pytest.param(
            lambda scene: comments_url(NONEXISTENT_ID),
            {},
            MOVIE_NOT_FOUND,
            id="movie",
        ),
        pytest.param(
            lambda scene: comments_url(scene.empty_movie_id),
            {},
            NO_COMMENTS_FOUND,
            id="no_comments",
        ),
        pytest.param(
            lambda scene: comments_url(scene.movie_id),
            {"page": 2},
            NO_COMMENTS_FOUND,
            id="page_out_of_range",
        ),
    ],
)
async def test_comment_list_not_found(
    client: AsyncClient,
    scene: Scene,
    build_url: Callable[[Scene], str],
    params: dict[str, int],
    expected_detail: str,
) -> None:
    response = await client.get(build_url(scene), params=params)

    assert response.status_code == 404, "Expected status code 404."
    assert response.json()["detail"] == expected_detail


@pytest.mark.parametrize(
    "params",
    [
        pytest.param({"page": 0}, id="page_zero"),
        pytest.param({"per_page": 0}, id="per_page_zero"),
        pytest.param({"per_page": 21}, id="per_page_too_big"),
    ],
)
async def test_comment_list_invalid_pagination(
    client: AsyncClient,
    scene: Scene,
    params: dict[str, int],
) -> None:
    response = await client.get(comments_url(scene.movie_id), params=params)

    assert (
        response.status_code == 422
    ), "Expected status code 422 for invalid pagination."


@pytest.mark.parametrize(
    "parent_name, expected_names, expected_counts",
    [
        pytest.param(
            "root_old",
            ["reply_first", "reply_second"],
            [1, 0],
            id="replies_to_comment",
        ),
        pytest.param(
            "reply_first",
            ["reply_nested"],
            [0],
            id="replies_to_reply",
        ),
    ],
)
async def test_reply_list(
    client: AsyncClient,
    scene: Scene,
    parent_name: str,
    expected_names: list[str],
    expected_counts: list[int],
) -> None:
    parent_id = scene.comment_ids[parent_name]

    response = await client.get(replies_url(scene.movie_id, parent_id))

    assert response.status_code == 200, "Expected status code 200."
    data = response.json()
    assert listed_ids(response) == [
        scene.comment_ids[name] for name in expected_names
    ], "Only direct replies, oldest first."
    assert listed_replies_counts(response) == expected_counts
    assert {comment["parent_id"] for comment in data["comments"]} == {
        parent_id
    }
    assert data["total_items"] == len(expected_names)
    assert data["prev_page"] is None
    assert data["next_page"] is None


async def test_reply_list_pages(
    client: AsyncClient,
    scene: Scene,
) -> None:
    path = replies_url(scene.movie_id, scene.comment_ids["root_old"])

    response = await client.get(path, params={"page": 2, "per_page": 1})

    assert response.status_code == 200, "Expected status code 200."
    data = response.json()
    assert listed_ids(response) == [scene.comment_ids["reply_second"]]
    assert data["total_items"] == 2
    assert data["total_pages"] == 2
    assert link_params(data["prev_page"], path) == {
        "page": "1",
        "per_page": "1",
    }
    assert data["next_page"] is None


@pytest.mark.parametrize(
    "build_url, params, expected_detail",
    [
        pytest.param(
            lambda scene: replies_url(
                NONEXISTENT_ID, scene.comment_ids["root_old"]
            ),
            {},
            MOVIE_NOT_FOUND,
            id="movie",
        ),
        pytest.param(
            lambda scene: replies_url(scene.movie_id, NONEXISTENT_ID),
            {},
            COMMENT_NOT_FOUND,
            id="comment",
        ),
        pytest.param(
            lambda scene: replies_url(
                scene.movie_id, scene.comment_ids["other_root"]
            ),
            {},
            COMMENT_NOT_FOUND,
            id="comment_of_another_movie",
        ),
        pytest.param(
            lambda scene: replies_url(
                scene.movie_id, scene.comment_ids["root_twin"]
            ),
            {},
            NO_COMMENTS_FOUND,
            id="no_replies",
        ),
        pytest.param(
            lambda scene: replies_url(
                scene.movie_id, scene.comment_ids["root_old"]
            ),
            {"page": 2},
            NO_COMMENTS_FOUND,
            id="page_out_of_range",
        ),
    ],
)
async def test_reply_list_not_found(
    client: AsyncClient,
    scene: Scene,
    build_url: Callable[[Scene], str],
    params: dict[str, int],
    expected_detail: str,
) -> None:
    response = await client.get(build_url(scene), params=params)

    assert response.status_code == 404, "Expected status code 404."
    assert response.json()["detail"] == expected_detail


@pytest.mark.parametrize(
    "comment_name, liker_name, recipient_name",
    [
        pytest.param(
            "root_twin", "author", "other_user", id="like_comment"
        ),
        pytest.param(
            "reply_nested", "other_user", "author", id="like_reply"
        ),
    ],
)
async def test_like_comment(
    client: AsyncClient,
    db_session: AsyncSession,
    scene: Scene,
    auth_headers: Callable[[UserModel], dict[str, str]],
    email_sender_stub: StubEmailSender,
    comment_name: str,
    liker_name: str,
    recipient_name: str,
) -> None:
    comment_id = scene.comment_ids[comment_name]
    liker = getattr(scene, liker_name)
    recipient = getattr(scene, recipient_name)

    with patch.object(
        email_sender_stub, "send_comment_like_email"
    ) as mock_email:
        response = await client.post(
            like_url(scene.movie_id, comment_id),
            headers=auth_headers(liker),
        )

    assert response.status_code == 200, "Expected status code 200."
    assert response.json() == {"message": LIKED}, (
        "Another user's like must not count as the user's own."
    )
    assert await get_likes(db_session) == scene.likes | {
        (liker.id, comment_id)
    }, "Exactly one like must be added."

    mock_email.assert_awaited_once()
    assert mock_email.await_args.args == (
        recipient.email,
        liker.id,
        "Inception",
    ), "The email must go to the author of the liked comment."


async def test_unlike_comment(
    client: AsyncClient,
    db_session: AsyncSession,
    scene: Scene,
    auth_headers: Callable[[UserModel], dict[str, str]],
    email_sender_stub: StubEmailSender,
) -> None:
    comment_id = scene.comment_ids["root_old"]

    with patch.object(
        email_sender_stub, "send_comment_like_email"
    ) as mock_email:
        response = await client.post(
            like_url(scene.movie_id, comment_id),
            headers=auth_headers(scene.other_user),
        )

    assert response.status_code == 200, "Expected status code 200."
    assert response.json() == {"message": UNLIKED}
    assert await get_likes(db_session) == scene.likes - {
        (scene.other_user.id, comment_id)
    }, "Only the user's own like must be removed."
    mock_email.assert_not_awaited()


async def test_like_own_comment_sends_no_email(
    client: AsyncClient,
    db_session: AsyncSession,
    scene: Scene,
    auth_headers: Callable[[UserModel], dict[str, str]],
    email_sender_stub: StubEmailSender,
) -> None:
    comment_id = scene.comment_ids["root_new"]

    with patch.object(
        email_sender_stub, "send_comment_like_email"
    ) as mock_email:
        response = await client.post(
            like_url(scene.movie_id, comment_id),
            headers=auth_headers(scene.author),
        )

    assert response.status_code == 200, "Expected status code 200."
    assert response.json() == {"message": LIKED}
    assert await get_likes(db_session) == scene.likes | {
        (scene.author.id, comment_id)
    }
    mock_email.assert_not_awaited()


@pytest.mark.parametrize(
    "build_url, expected_detail",
    [
        pytest.param(
            lambda scene: like_url(
                NONEXISTENT_ID, scene.comment_ids["root_twin"]
            ),
            MOVIE_NOT_FOUND,
            id="movie",
        ),
        pytest.param(
            lambda scene: like_url(scene.movie_id, NONEXISTENT_ID),
            COMMENT_NOT_FOUND,
            id="comment",
        ),
        pytest.param(
            lambda scene: like_url(
                scene.movie_id, scene.comment_ids["other_root"]
            ),
            COMMENT_NOT_FOUND,
            id="comment_of_another_movie",
        ),
    ],
)
async def test_like_not_found(
    client: AsyncClient,
    db_session: AsyncSession,
    scene: Scene,
    auth_headers: Callable[[UserModel], dict[str, str]],
    email_sender_stub: StubEmailSender,
    build_url: Callable[[Scene], str],
    expected_detail: str,
) -> None:
    with patch.object(
        email_sender_stub, "send_comment_like_email"
    ) as mock_email:
        response = await client.post(
            build_url(scene), headers=auth_headers(scene.author)
        )

    assert response.status_code == 404, "Expected status code 404."
    assert response.json()["detail"] == expected_detail
    await assert_nothing_changed(db_session, scene)
    mock_email.assert_not_awaited()


async def test_like_saved_by_parallel_request(
    client: AsyncClient,
    db_session: AsyncSession,
    scene: Scene,
    auth_headers: Callable[[UserModel], dict[str, str]],
    email_sender_stub: StubEmailSender,
) -> None:
    with (
        patch(
            "routes.comments.AsyncSession.commit",
            side_effect=IntegrityError("INSERT", {}, Exception("unique")),
        ),
        patch.object(
            email_sender_stub, "send_comment_like_email"
        ) as mock_email,
    ):
        response = await client.post(
            like_url(scene.movie_id, scene.comment_ids["root_twin"]),
            headers=auth_headers(scene.author),
        )

    assert response.status_code == 200, (
        "A like saved by a parallel request must not be a server error."
    )
    assert response.json() == {"message": ALREADY_LIKED}
    await assert_nothing_changed(db_session, scene)
    mock_email.assert_not_awaited()


async def test_like_db_error(
    client: AsyncClient,
    db_session: AsyncSession,
    scene: Scene,
    auth_headers: Callable[[UserModel], dict[str, str]],
    email_sender_stub: StubEmailSender,
) -> None:
    with (
        patch(
            "routes.comments.AsyncSession.commit",
            side_effect=SQLAlchemyError,
        ),
        patch.object(
            email_sender_stub, "send_comment_like_email"
        ) as mock_email,
    ):
        response = await client.post(
            like_url(scene.movie_id, scene.comment_ids["root_twin"]),
            headers=auth_headers(scene.author),
        )

    assert (
        response.status_code == 500
    ), "Expected status code 500 for a database error."
    assert response.json()["detail"] == (
        "An error occurred while you were liking."
    )
    await assert_nothing_changed(db_session, scene)
    mock_email.assert_not_awaited()


async def test_comment_like_pair_is_unique(
    db_session: AsyncSession,
    scene: Scene,
) -> None:
    db_session.add(
        CommentLikeModel(
            user_id=scene.other_user.id,
            comment_id=scene.comment_ids["root_old"],
        )
    )

    with pytest.raises(IntegrityError):
        await db_session.commit()
    await db_session.rollback()

    await assert_nothing_changed(db_session, scene)
