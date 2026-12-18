from decimal import Decimal
from typing import Any

import pytest

from httpx import URL, AsyncClient, Response
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from database import (
    CertificationModel,
    DirectorModel,
    GenreModel,
    MovieModel,
    StarModel,
)


MOVIES_URL = "/api/v1/cinema/movies/"
GENRES_URL = "/api/v1/cinema/genres/"
NOT_FOUND_DETAIL = "No movies found."
DEFAULT_ORDER = [
    "Inception",
    "The Prestige",
    "Shutter Island",
    "Goodfellas",
    "Dunkirk",
]


@pytest.fixture
async def catalog_movies(db_session: AsyncSession) -> None:
    certification = CertificationModel(name="PG-13")
    nolan = DirectorModel(name="Christopher Nolan")
    scorsese = DirectorModel(name="Martin Scorsese")
    dicaprio = StarModel(name="Leonardo DiCaprio")
    hardy = StarModel(name="Tom Hardy")
    bale = StarModel(name="Christian Bale")
    de_niro = StarModel(name="Robert De Niro")
    ruffalo = StarModel(name="Mark Ruffalo")
    drama = GenreModel(name="Drama")
    action = GenreModel(name="Action")
    mystery = GenreModel(name="Mystery")
    science_fiction = GenreModel(name="Science Fiction")
    crime = GenreModel(name="Crime")
    thriller = GenreModel(name="Thriller")

    movies = [
        {
            "name": "Dunkirk",
            "year": 2017,
            "imdb": 7.8,
            "votes": 700_000,
            "price": Decimal("5.99"),
            "description": "Allied soldiers wait for rescue on a beach.",
            "directors": [nolan],
            "stars": [hardy],
            "genres": [drama, action],
        },
        {
            "name": "The Prestige",
            "year": 2006,
            "imdb": 8.5,
            "votes": 1_400_000,
            "price": Decimal("2.99"),
            "description": "Two rival magicians fight over a trick.",
            "directors": [nolan],
            "stars": [bale],
            "genres": [drama, mystery],
        },
        {
            "name": "Inception",
            "year": 2010,
            "imdb": 8.8,
            "votes": 2_400_000,
            "price": Decimal("4.99"),
            "description": "A thief steals secrets through dreams.",
            "directors": [nolan],
            "stars": [dicaprio, hardy],
            "genres": [action, science_fiction],
        },
        {
            "name": "Goodfellas",
            "year": 1990,
            "imdb": 8.7,
            "votes": 1_200_000,
            "price": Decimal("3.99"),
            "description": "A young man rises through the ranks of the mob.",
            "directors": [scorsese],
            "stars": [de_niro],
            "genres": [crime, drama],
        },
        {
            "name": "Shutter Island",
            "year": 2010,
            "imdb": 8.2,
            "votes": 1_400_000,
            "price": Decimal("3.99"),
            "description": "A marshal investigates a hospital on an island.",
            "directors": [scorsese],
            "stars": [dicaprio, ruffalo],
            "genres": [mystery, thriller],
        },
    ]
    for movie in movies:
        db_session.add(
            MovieModel(**movie, time=120, certification=certification)
        )
        await db_session.commit()

    db_session.add(GenreModel(name="Western"))
    await db_session.commit()


@pytest.fixture
async def genre_ids(
    db_session: AsyncSession,
    catalog_movies: None,
) -> dict[str, int]:
    result = await db_session.execute(select(GenreModel.name, GenreModel.id))
    return dict(result.all())


def movie_names(response: Response) -> list[str]:
    return [movie["name"] for movie in response.json()["movies"]]


def link_params(link: str | None) -> dict[str, str] | None:
    if link is None:
        return None
    url = URL(link)
    assert url.path == MOVIES_URL, "A page link must point to the catalog."
    return dict(url.params)


async def test_movie_list_is_public(
    client: AsyncClient,
    catalog_movies: None,
) -> None:
    response = await client.get(MOVIES_URL)

    assert response.status_code == 200, "Expected status code 200."
    data = response.json()
    assert movie_names(response) == DEFAULT_ORDER, (
        "Without a sort parameter the most voted movies come first."
    )
    assert data["total_items"] == 5
    assert data["total_pages"] == 1
    assert data["prev_page"] is None
    assert data["next_page"] is None
    assert set(data["movies"][0]) == {
        "id",
        "name",
        "year",
        "votes",
        "description",
    }, "A list item must carry only the short movie fields."


async def test_movie_list_empty_catalog(client: AsyncClient) -> None:
    response = await client.get(MOVIES_URL)

    assert (
        response.status_code == 404
    ), "Expected status code 404 when there are no movies."
    assert response.json()["detail"] == NOT_FOUND_DETAIL


@pytest.mark.parametrize(
    "page, expected_names, expected_links",
    [
        pytest.param(
            1,
            ["Inception", "The Prestige"],
            (None, {"page": "2", "per_page": "2"}),
            id="first_page",
        ),
        pytest.param(
            2,
            ["Shutter Island", "Goodfellas"],
            (
                {"page": "1", "per_page": "2"},
                {"page": "3", "per_page": "2"},
            ),
            id="middle_page",
        ),
        pytest.param(
            3,
            ["Dunkirk"],
            ({"page": "2", "per_page": "2"}, None),
            id="last_page",
        ),
    ],
)
async def test_movie_list_pages(
    client: AsyncClient,
    catalog_movies: None,
    page: int,
    expected_names: list[str],
    expected_links: tuple[dict[str, str] | None, dict[str, str] | None],
) -> None:
    response = await client.get(
        MOVIES_URL, params={"page": page, "per_page": 2}
    )

    assert response.status_code == 200, "Expected status code 200."
    data = response.json()
    assert movie_names(response) == expected_names
    assert data["total_items"] == 5
    assert data["total_pages"] == 3
    assert (
        link_params(data["prev_page"]),
        link_params(data["next_page"]),
    ) == expected_links, "Wrong links to the neighbouring pages."


async def test_movie_list_page_out_of_range(
    client: AsyncClient,
    catalog_movies: None,
) -> None:
    response = await client.get(
        MOVIES_URL, params={"page": 4, "per_page": 2}
    )

    assert (
        response.status_code == 404
    ), "Expected status code 404 for a page after the last one."
    assert response.json()["detail"] == NOT_FOUND_DETAIL


async def test_movie_list_links_keep_filters(
    client: AsyncClient,
    catalog_movies: None,
) -> None:
    filters = {"minimum_imdb_rating": "8.5", "sort": "-year"}

    response = await client.get(
        MOVIES_URL, params={**filters, "page": 2, "per_page": 1}
    )

    assert response.status_code == 200, "Expected status code 200."
    data = response.json()
    assert link_params(data["prev_page"]) == {
        **filters,
        "page": "1",
        "per_page": "1",
    }, "The previous page link must keep the filters."
    assert link_params(data["next_page"]) == {
        **filters,
        "page": "3",
        "per_page": "1",
    }, "The next page link must keep the filters."


async def test_movie_list_follow_next_links(
    client: AsyncClient,
    catalog_movies: None,
) -> None:
    url = f"{MOVIES_URL}?minimum_imdb_rating=8.5&sort=-year&per_page=1"
    names = []

    for _ in range(10):
        response = await client.get(url)
        assert response.status_code == 200, f"Link {url} must work."
        names.extend(movie_names(response))
        url = response.json()["next_page"]
        if url is None:
            break

    assert names == ["Inception", "The Prestige", "Goodfellas"], (
        "Following next_page must visit every filtered movie once."
    )


@pytest.mark.parametrize(
    "params, expected_names",
    [
        pytest.param(
            {"year": 2010},
            ["Inception", "Shutter Island"],
            id="year",
        ),
        pytest.param(
            {"minimum_imdb_rating": 8.5},
            ["Inception", "The Prestige", "Goodfellas"],
            id="imdb_includes_the_minimum",
        ),
        pytest.param(
            {"year": 2010, "minimum_imdb_rating": 8.5},
            ["Inception"],
            id="year_and_imdb",
        ),
        pytest.param(
            {"year": 2010, "search": "nolan"},
            ["Inception"],
            id="year_and_search",
        ),
    ],
)
async def test_movie_list_filters(
    client: AsyncClient,
    catalog_movies: None,
    params: dict[str, Any],
    expected_names: list[str],
) -> None:
    response = await client.get(MOVIES_URL, params=params)

    assert response.status_code == 200, "Expected status code 200."
    assert movie_names(response) == expected_names
    assert response.json()["total_items"] == len(
        expected_names
    ), "total_items must count only the filtered movies."


@pytest.mark.parametrize(
    "params",
    [
        pytest.param({"year": 1999}, id="year"),
        pytest.param({"minimum_imdb_rating": 9.5}, id="imdb"),
        pytest.param({"search": "matrix"}, id="search"),
        pytest.param({"genre_id": 999}, id="unknown_genre"),
    ],
)
async def test_movie_list_filters_nothing_found(
    client: AsyncClient,
    catalog_movies: None,
    params: dict[str, Any],
) -> None:
    response = await client.get(MOVIES_URL, params=params)

    assert (
        response.status_code == 404
    ), "Expected status code 404 when no movie matches."
    assert response.json()["detail"] == NOT_FOUND_DETAIL


@pytest.mark.parametrize(
    "sort, expected_names",
    [
        pytest.param(
            "votes",
            [
                "Dunkirk",
                "Goodfellas",
                "The Prestige",
                "Shutter Island",
                "Inception",
            ],
            id="votes",
        ),
        pytest.param("-votes", DEFAULT_ORDER, id="-votes"),
        pytest.param(
            "price",
            [
                "The Prestige",
                "Goodfellas",
                "Shutter Island",
                "Inception",
                "Dunkirk",
            ],
            id="price",
        ),
        pytest.param(
            "-price",
            [
                "Dunkirk",
                "Inception",
                "Goodfellas",
                "Shutter Island",
                "The Prestige",
            ],
            id="-price",
        ),
        pytest.param(
            "year",
            [
                "Goodfellas",
                "The Prestige",
                "Inception",
                "Shutter Island",
                "Dunkirk",
            ],
            id="year",
        ),
        pytest.param(
            "-year",
            [
                "Dunkirk",
                "Inception",
                "Shutter Island",
                "The Prestige",
                "Goodfellas",
            ],
            id="-year",
        ),
    ],
)
async def test_movie_list_sorting(
    client: AsyncClient,
    catalog_movies: None,
    sort: str,
    expected_names: list[str],
) -> None:
    response = await client.get(MOVIES_URL, params={"sort": sort})

    assert response.status_code == 200, "Expected status code 200."
    assert movie_names(response) == expected_names, (
        f"Wrong order for sort={sort}."
    )


@pytest.mark.parametrize(
    "search, expected_names",
    [
        pytest.param("inception", ["Inception"], id="name"),
        pytest.param("MAGICIANS", ["The Prestige"], id="description"),
        pytest.param(
            "dicaprio",
            ["Inception", "Shutter Island"],
            id="star",
        ),
        pytest.param(
            "nolan",
            ["Inception", "The Prestige", "Dunkirk"],
            id="director",
        ),
    ],
)
async def test_movie_list_search(
    client: AsyncClient,
    catalog_movies: None,
    search: str,
    expected_names: list[str],
) -> None:
    response = await client.get(MOVIES_URL, params={"search": search})

    assert response.status_code == 200, "Expected status code 200."
    assert (
        movie_names(response) == expected_names
    ), "A movie must appear once, even with several matching stars."
    assert response.json()["total_items"] == len(expected_names)


@pytest.mark.parametrize(
    "genre, params, expected_names",
    [
        pytest.param(
            "Drama",
            {},
            ["The Prestige", "Goodfellas", "Dunkirk"],
            id="drama",
        ),
        pytest.param(
            "Action",
            {},
            ["Inception", "Dunkirk"],
            id="action",
        ),
        pytest.param(
            "Mystery",
            {"year": 2010},
            ["Shutter Island"],
            id="genre_and_year",
        ),
        pytest.param(
            "Drama",
            {"search": "nolan"},
            ["The Prestige", "Dunkirk"],
            id="genre_and_search",
        ),
        pytest.param(
            "Drama",
            {"sort": "-year"},
            ["Dunkirk", "The Prestige", "Goodfellas"],
            id="genre_and_sort",
        ),
    ],
)
async def test_movie_list_genre_filter(
    client: AsyncClient,
    genre_ids: dict[str, int],
    genre: str,
    params: dict[str, Any],
    expected_names: list[str],
) -> None:
    response = await client.get(
        MOVIES_URL, params={**params, "genre_id": genre_ids[genre]}
    )

    assert response.status_code == 200, "Expected status code 200."
    assert movie_names(response) == expected_names, (
        f"Wrong movies for the genre {genre}."
    )
    assert response.json()["total_items"] == len(expected_names)


@pytest.mark.parametrize(
    "genre, params",
    [
        pytest.param("Western", {}, id="genre_without_movies"),
        pytest.param("Drama", {"year": 2010}, id="genre_and_year"),
    ],
)
async def test_movie_list_genre_filter_nothing_found(
    client: AsyncClient,
    genre_ids: dict[str, int],
    genre: str,
    params: dict[str, Any],
) -> None:
    response = await client.get(
        MOVIES_URL, params={**params, "genre_id": genre_ids[genre]}
    )

    assert (
        response.status_code == 404
    ), "Expected status code 404 when no movie of the genre matches."
    assert response.json()["detail"] == NOT_FOUND_DETAIL


async def test_movie_list_genre_follow_next_links(
    client: AsyncClient,
    genre_ids: dict[str, int],
) -> None:
    url = f"{MOVIES_URL}?genre_id={genre_ids['Drama']}&per_page=1"
    names = []

    for _ in range(10):
        response = await client.get(url)
        assert response.status_code == 200, f"Link {url} must work."
        names.extend(movie_names(response))
        url = response.json()["next_page"]
        if url is None:
            break

    assert names == ["The Prestige", "Goodfellas", "Dunkirk"], (
        "Following next_page must stay inside the chosen genre."
    )


@pytest.mark.parametrize(
    "param, value",
    [
        pytest.param("page", 0, id="page_zero"),
        pytest.param("per_page", 0, id="per_page_zero"),
        pytest.param("per_page", 21, id="per_page_too_big"),
        pytest.param("year", 1894, id="year_before_cinema"),
        pytest.param("minimum_imdb_rating", -0.1, id="imdb_below_zero"),
        pytest.param("minimum_imdb_rating", 10.1, id="imdb_above_ten"),
        pytest.param("sort", "rating", id="unknown_sort"),
        pytest.param("genre_id", 0, id="genre_id_zero"),
        pytest.param("genre_id", "drama", id="genre_id_not_a_number"),
    ],
)
async def test_movie_list_invalid_query(
    client: AsyncClient,
    catalog_movies: None,
    param: str,
    value: Any,
) -> None:
    response = await client.get(MOVIES_URL, params={param: value})

    assert (
        response.status_code == 422
    ), f"Expected status code 422 for {param}={value}."
    assert response.json()["detail"][0]["loc"] == ["query", param]


async def test_genre_list_is_public_with_movie_counts(
    client: AsyncClient,
    genre_ids: dict[str, int],
) -> None:
    expected_counts = [
        ("Action", 2),
        ("Crime", 1),
        ("Drama", 3),
        ("Mystery", 2),
        ("Science Fiction", 1),
        ("Thriller", 1),
        ("Western", 0),
    ]

    response = await client.get(GENRES_URL)

    assert response.status_code == 200, "Expected status code 200."
    assert response.json()["genres"] == [
        {"id": genre_ids[name], "name": name, "total_movies": total}
        for name, total in expected_counts
    ], "Genres must come by name, each with its own movie count."


async def test_genre_list_empty(client: AsyncClient) -> None:
    response = await client.get(GENRES_URL)

    assert (
        response.status_code == 404
    ), "Expected status code 404 when there are no genres."
    assert response.json()["detail"] == "No genres found."
