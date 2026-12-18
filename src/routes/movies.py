from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status, Query, Request
from sqlalchemy import select, func
from sqlalchemy.exc import SQLAlchemyError, IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import joinedload, selectinload, with_expression

from database import (
    Base,
    DirectorModel,
    GenreModel,
    StarModel,
    CertificationModel,
    MovieModel,
    RatingModel,
    get_db,
)
from routes.movie_list import movie_list_with_filters
from routes.responses import FORBIDDEN_RESPONSE, UNAUTHORIZED_RESPONSE
from schemas import (
    MovieCreateSchema,
    MovieDetailSchema,
    MovieUpdateSchema,
    MovieListResponseSchema,
    GenreRequestSchema,
    GenreResponseSchema,
    GenreItemResponseSchema,
    GenreListResponseSchema,
    DirectorRequestSchema,
    DirectorResponseSchema,
    DirectorListSchema,
    StarRequestSchema,
    StarResponseSchema,
    StarListSchema,
    MovieFilterParams,
)
from security.http import moderator_or_admin

router = APIRouter()

MOVIE_DETAIL_EXAMPLE = {
    "id": 1,
    "uuid": "6f1c1f0e-8f0b-4a53-9b0e-2f5e5b1a7c11",
    "name": "Inception",
    "year": 2010,
    "time": 148,
    "imdb": 8.8,
    "votes": 2400000,
    "meta_score": 74.0,
    "gross": 292576195.0,
    "description": (
        "A thief who steals corporate secrets through dream-sharing "
        "technology is given the task of planting an idea in a mind."
    ),
    "price": "4.99",
    "certification": {"id": 1, "name": "PG-13"},
    "genres": [{"id": 1, "name": "Action"}, {"id": 2, "name": "Sci-Fi"}],
    "directors": [{"id": 1, "name": "Christopher Nolan"}],
    "stars": [{"id": 1, "name": "Leonardo DiCaprio"}],
    "avg_rating": 8.5,
}


async def get_obj_list(
    model: type[Base], data: list[int], db: AsyncSession
) -> list[Base]:
    obj_list = []
    not_found_id_list = []
    model_name = model.__name__.removesuffix("Model")
    normalized_data = sorted(set(data))

    for _id in normalized_data:
        stmt = select(model).where(model.id == _id)
        result = await db.execute(stmt)
        db_obj = result.scalar_one_or_none()
        if db_obj is None:
            not_found_id_list.append(_id)
        else:
            obj_list.append(db_obj)

    if not_found_id_list:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=(f"{model_name}s not found: {not_found_id_list}"),
        )

    return obj_list


@router.post(
    "/movies/",
    response_model=MovieDetailSchema,
    summary="Add a new movie",
    description=(
        "Create a new movie with certification, genres, stars, and "
        "directors. Accessible only to moderators or administrators. "
        "Prevents duplicate entries with the same name, release year, "
        "and runtime. The certification, genres, directors and stars are "
        "passed as ids of existing records; at least one genre, director "
        "and star is required. The response contains the full movie "
        "details."
    ),
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(moderator_or_admin)],
    responses={
        201: {
            "description": "The movie has been created.",
            "content": {
                "application/json": {
                    "examples": {
                        "movie_created": {
                            "summary": "New movie",
                            "value": MOVIE_DETAIL_EXAMPLE,
                        },
                    },
                },
            },
        },
        400: {
            "description": "Database error during movie creation",
            "content": {
                "application/json": {
                    "examples": {
                        "database_error": {
                            "summary": "Movie creation failed",
                            "value": {
                                "detail": (
                                    "An error occurred during movie "
                                    "creation."
                                )
                            },
                        }
                    }
                }
            },
        },
        401: UNAUTHORIZED_RESPONSE,
        403: FORBIDDEN_RESPONSE,
        404: {
            "description": "Related entity not found",
            "content": {
                "application/json": {
                    "examples": {
                        "certification_not_found": {
                            "summary": "Certification ID not found",
                            "value": {
                                "detail": (
                                    "Certificate with the specified "
                                    "id was not found"
                                )
                            },
                        },
                        "genres_not_found": {
                            "summary": "One or more genre IDs missing",
                            "value": {"detail": "Genres not found: [1, 2]"},
                        },
                        "stars_not_found": {
                            "summary": "One or more star IDs missing",
                            "value": {"detail": "Stars not found: [1, 2]"},
                        },
                        "directors_not_found": {
                            "summary": ("One or more director IDs missing"),
                            "value": {"detail": "Directors not found: [1, 2]"},
                        },
                    }
                }
            },
        },
        409: {
            "description": "Movie already exists",
            "content": {
                "application/json": {
                    "examples": {
                        "duplicate_movie": {
                            "summary": "Duplicate movie entry",
                            "value": {
                                "detail": (
                                    "A movie with the name 'Inception', "
                                    "release year 2010, time 148 "
                                    "already exists."
                                )
                            },
                        }
                    }
                }
            },
        },
    },
)
async def create_movie(
    movie_data: MovieCreateSchema, db: Annotated[AsyncSession, Depends(get_db)]
) -> MovieDetailSchema:
    existing_stmt = select(MovieModel).where(
        (MovieModel.name == movie_data.name),
        (MovieModel.year == movie_data.year),
        (MovieModel.time == movie_data.time),
    )
    existing_result = await db.execute(existing_stmt)
    existing_movie = existing_result.scalar_one_or_none()

    if existing_movie:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                f"A movie with the name {movie_data.name!r}, "
                f"release year {movie_data.year!r}, "
                f"time {movie_data.time!r} already exists."
            ),
        )

    try:
        certification_stmt = select(CertificationModel).where(
            CertificationModel.id == movie_data.certification_id
        )
        certification_result = await db.execute(certification_stmt)
        certification = certification_result.scalar_one_or_none()
        if not certification:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=("Certificate with the specified id was not found"),
            )

        genres_list = await get_obj_list(GenreModel, movie_data.genres_ids, db)
        stars_list = await get_obj_list(StarModel, movie_data.stars_ids, db)
        directors_list = await get_obj_list(
            DirectorModel, movie_data.directors_ids, db
        )

        movie = MovieModel(
            name=movie_data.name,
            year=movie_data.year,
            time=movie_data.time,
            imdb=movie_data.imdb,
            votes=movie_data.votes,
            meta_score=movie_data.meta_score,
            gross=movie_data.gross,
            description=movie_data.description,
            price=movie_data.price,
            certification=certification,
            genres=genres_list,
            directors=directors_list,
            stars=stars_list,
        )
        db.add(movie)
        await db.commit()
        await db.refresh(
            movie, ["certification", "genres", "directors", "stars"]
        )

        return MovieDetailSchema.model_validate(movie)

    except SQLAlchemyError as error:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="An error occurred during movie creation."
        ) from error


@router.get(
    "/movies/",
    response_model=MovieListResponseSchema,
    summary="Get a paginated list of movies",
    description=(
            "This endpoint retrieves a paginated list of movies from the "
            "database. Clients can specify the `page` number and the "
            "number of items per page using `per_page`. The response includes "
            "details about the movies, total pages, and total items, along "
            "with links to the previous and next pages if applicable. "
            "Results can be filtered by year, minimum_imdb_rating and "
            "genre_id, searched by a substring of the name, description, "
            "stars and directors, and sorted by price, year or votes "
            "(a minus sign means descending; the default is -votes). "
            "per_page is limited to 20. A page outside the range gives "
            "404. Public, no authentication required."
    ),
    responses={
        200: {
            "description": "A page of movies.",
            "content": {
                "application/json": {
                    "examples": {
                        "movie_page": {
                            "summary": "First page of two",
                            "value": {
                                "movies": [
                                    {
                                        "id": 1,
                                        "name": "Inception",
                                        "year": 2010,
                                        "votes": 2400000,
                                        "description": (
                                            "A thief who steals corporate "
                                            "secrets through dream-sharing "
                                            "technology."
                                        ),
                                    },
                                    {
                                        "id": 2,
                                        "name": "The Prestige",
                                        "year": 2006,
                                        "votes": 1400000,
                                        "description": (
                                            "Two rival magicians fight "
                                            "over a trick."
                                        ),
                                    },
                                ],
                                "prev_page": None,
                                "next_page": (
                                    "http://127.0.0.1:8000/api/v1/cinema/"
                                    "movies/?page=2&per_page=2"
                                ),
                                "total_pages": 2,
                                "total_items": 3,
                            },
                        },
                    },
                },
            },
        },
        404: {
            "description": "No movies found.",
            "content": {
                "application/json": {
                    "example": {"detail": "No movies found."}
                }
            },
        }
    }
)
async def get_movie_list(
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    params: Annotated[MovieFilterParams, Query()],
    page: Annotated[
        int,
        Query(ge=1, description="Page number (1-based index)")
    ] = 1,
    per_page: Annotated[
        int,
        Query(
            ge=1,
            le=20,
            description="Number of items per page"
        ),
    ] = 10,
) -> MovieListResponseSchema:
    stmt = select(MovieModel)

    movie_list = await movie_list_with_filters(
        stmt=stmt,
        params=params,
        page=page,
        per_page=per_page,
        request=request,
        db=db
    )

    return movie_list


@router.get(
    "/movies/{movie_id}/",
    response_model=MovieDetailSchema,
    summary="Get movie details by ID",
    description=(
        "Fetch detailed information about a specific movie by its unique ID. "
        "This endpoint retrieves all available details for the movie, such as "
        "its name, year, runtime and IMDb rating, together with its "
        "certification, genres, directors and stars. The response also "
        "includes avg_rating: the average of user ratings rounded to one "
        "decimal place, or null if the movie has not been rated yet. If the "
        "movie with the given ID is not found, a 404 error will be returned. "
        "Public, no authentication required."
    ),
    responses={
        200: {
            "description": "The movie details.",
            "content": {
                "application/json": {
                    "examples": {
                        "movie_details": {
                            "summary": "Movie with its relations",
                            "value": MOVIE_DETAIL_EXAMPLE,
                        },
                    },
                },
            },
        },
        404: {
            "description": "Movie not found.",
            "content": {
                "application/json": {
                    "example": {
                        "detail": "Movie with the given ID was not found."
                    }
                }
            },
        }
    },
)
async def get_movie_by_id(
    movie_id: int,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> MovieDetailSchema:
    avg_subq = (
        select(func.round(func.avg(RatingModel.rating), 1))
        .where(RatingModel.movie_id == movie_id)
        .scalar_subquery()
    )

    stmt = (
        select(MovieModel)
        .options(
            joinedload(MovieModel.certification),
            selectinload(MovieModel.genres),
            selectinload(MovieModel.directors),
            selectinload(MovieModel.stars),
            with_expression(MovieModel.avg_rating, avg_subq),
        )
        .where(MovieModel.id == movie_id)
    )
    result = await db.execute(stmt)
    movie = result.scalar_one_or_none()

    if not movie:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Movie with the given ID was not found."
        )

    return MovieDetailSchema.model_validate(movie)


@router.patch(
    "/movies/{movie_id}/",
    dependencies=[Depends(moderator_or_admin)],
    summary="Update a movie",
    description=(
        "Partially update an existing movie by ID, including its "
        "certification, genres, directors, and stars. Prevents "
        "duplicate entries with the same name, release year, and "
        "runtime. Only the fields present in the body are changed; a "
        "non-empty list of genres, directors or stars replaces the "
        "current one. Accessible only to moderators or administrators."
    ),
    responses={
        200: {
            "description": "The movie has been updated.",
            "content": {
                "application/json": {
                    "examples": {
                        "movie_updated": {
                            "summary": "Movie updated",
                            "value": {
                                "detail": "Movie updated successfully.",
                            },
                        },
                    },
                },
            },
        },
        401: UNAUTHORIZED_RESPONSE,
        403: FORBIDDEN_RESPONSE,
        404: {
            "description": "Movie or related entity not found",
            "content": {
                "application/json": {
                    "examples": {
                        "movie_not_found": {
                            "summary": "Movie ID not found",
                            "value": {
                                "detail": (
                                    "Movie with the given ID was not "
                                    "found."
                                )
                            },
                        },
                        "certification_not_found": {
                            "summary": "Certification ID not found",
                            "value": {
                                "detail": (
                                    "Certificate with the specified "
                                    "id was not found"
                                )
                            },
                        },
                        "genres_not_found": {
                            "summary": "One or more genre IDs missing",
                            "value": {
                                "detail": "Genres not found: [1, 2]"
                            },
                        },
                        "directors_not_found": {
                            "summary": (
                                "One or more director IDs missing"
                            ),
                            "value": {
                                "detail": "Directors not found: [1, 2]"
                            },
                        },
                        "stars_not_found": {
                            "summary": "One or more star IDs missing",
                            "value": {
                                "detail": "Stars not found: [1, 2]"
                            },
                        },
                    }
                }
            },
        },
        409: {
            "description": "Movie already exists",
            "content": {
                "application/json": {
                    "examples": {
                        "duplicate_movie": {
                            "summary": "Duplicate movie entry",
                            "value": {
                                "detail": (
                                    "A movie with the name 'Inception', "
                                    "release year 2010, time 148 "
                                    "already exists."
                                )
                            },
                        }
                    }
                }
            },
        },
        500: {
            "description": "Database error during movie update",
            "content": {
                "application/json": {
                    "examples": {
                        "database_error": {
                            "summary": "Movie update failed",
                            "value": {
                                "detail": (
                                    "An error occurred during movie "
                                    "updating."
                                )
                            },
                        }
                    }
                }
            },
        },
    },
)
async def update_movie(
    movie_id: int,
    movie_data: MovieUpdateSchema,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> dict[str, str]:
    stmt = (
        select(MovieModel)
        .options(
            joinedload(MovieModel.certification),
            selectinload(MovieModel.genres),
            selectinload(MovieModel.directors),
            selectinload(MovieModel.stars),
        )
        .where(MovieModel.id == movie_id)
    )
    result = await db.execute(stmt)
    movie = result.scalars().first()

    if not movie:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Movie with the given ID was not found."
        )

    normalized_data = movie_data.model_dump(exclude_unset=True)
    if normalized_data.get("certification_id"):
        certification_stmt = select(CertificationModel).where(
            CertificationModel.id == movie_data.certification_id
        )
        certification_result = await db.execute(certification_stmt)
        certification = certification_result.scalar_one_or_none()
        if not certification:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=("Certificate with the specified id was not found"),
            )
        normalized_data["certification"] = certification
        del normalized_data["certification_id"]
    if normalized_data.get("genres_ids"):
        normalized_data["genres"] = await get_obj_list(
            GenreModel,
            movie_data.genres_ids,
            db
        )
        del normalized_data["genres_ids"]
    if normalized_data.get("directors_ids"):
        normalized_data["directors"] = await get_obj_list(
            DirectorModel,
            movie_data.directors_ids,
            db
        )
        del normalized_data["directors_ids"]
    if normalized_data.get("stars_ids"):
        normalized_data["stars"] = await get_obj_list(
            StarModel,
            movie_data.stars_ids,
            db
        )
        del normalized_data["stars_ids"]

    for field, value in normalized_data.items():
        if field not in ("meta_score", "gross") and value is None:
            continue
        setattr(movie, field, value)

    name, year, time = movie.name, movie.year, movie.time

    try:
        await db.commit()
        await db.refresh(movie)
    except IntegrityError as error:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                f"A movie with the name {name!r}, "
                f"release year {year!r}, "
                f"time {time!r} already exists."
            ),
        ) from error
    except SQLAlchemyError as error:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="An error occurred during movie updating.",
        ) from error

    return {"detail": "Movie updated successfully."}


@router.delete(
    "/movies/{movie_id}/",
    dependencies=[Depends(moderator_or_admin)],
    summary="Delete a movie by ID",
    description=(
            "Delete a specific movie from the database by its unique ID. "
            "If the movie exists, it will be deleted. If it "
            "does not exist, a 404 error will be returned. Accessible "
            "only to moderators or administrators."
    ),
    responses={
        204: {
            "description": "Movie deleted successfully."
        },
        401: UNAUTHORIZED_RESPONSE,
        403: FORBIDDEN_RESPONSE,
        404: {
            "description": "Movie not found.",
            "content": {
                "application/json": {
                    "example": {
                        "detail": "Movie with the given ID was not found."
                    }
                }
            },
        },
    },
    status_code=status.HTTP_204_NO_CONTENT
)
async def delete_movie(
    movie_id: int,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> None:
    stmt = select(MovieModel).where(MovieModel.id == movie_id)
    result = await db.execute(stmt)
    movie = result.scalars().first()

    if not movie:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Movie with the given ID was not found."
        )

    await db.delete(movie)
    await db.commit()


@router.post(
    "/genres/",
    response_model=GenreResponseSchema,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(moderator_or_admin)],
    summary="Create a new genre",
    description=(
        "Create a new movie genre by name. Accessible only to "
        "moderators or administrators. Prevents duplicate genre names."
    ),
    responses={
        201: {
            "description": "The genre has been created.",
            "content": {
                "application/json": {
                    "examples": {
                        "genre_created": {
                            "summary": "New genre",
                            "value": {"id": 1, "name": "Action"},
                        },
                    },
                },
            },
        },
        401: UNAUTHORIZED_RESPONSE,
        403: FORBIDDEN_RESPONSE,
        409: {
            "description": "Genre already exists",
            "content": {
                "application/json": {
                    "examples": {
                        "duplicate_genre": {
                            "summary": "Duplicate genre name",
                            "value": {
                                "detail": (
                                    "Genre with the name 'Action' "
                                    "already exists."
                                )
                            },
                        }
                    }
                }
            },
        },
        500: {
            "description": "Database error during genre creation",
            "content": {
                "application/json": {
                    "examples": {
                        "database_error": {
                            "summary": "Genre creation failed",
                            "value": {
                                "detail": (
                                    "An error occurred during genre "
                                    "creation."
                                )
                            },
                        }
                    }
                }
            },
        },
    },
)
async def create_genre(
    genre_data: GenreRequestSchema,
    db: Annotated[AsyncSession, Depends(get_db)]
) -> GenreResponseSchema:
    existing_result = await db.execute(
        select(GenreModel).where(GenreModel.name == genre_data.name)
    )
    existing_genre = existing_result.scalar_one_or_none()

    if existing_genre:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                f"Genre with the name {genre_data.name!r} already exists."
            ),
        )

    try:
        genre = GenreModel(name=genre_data.name)
        db.add(genre)
        await db.commit()
    except SQLAlchemyError as error:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="An error occurred during genre creation.",
        ) from error
    else:
        return GenreResponseSchema.model_validate(genre)


@router.patch(
    "/genres/{genre_id}/",
    dependencies=[Depends(moderator_or_admin)],
    response_model=GenreResponseSchema,
    summary="Update a genre",
    description=(
        "Update an existing movie genre name by ID. Accessible only "
        "to moderators or administrators. Prevents duplicate genre "
        "names."
    ),
    responses={
        200: {
            "description": "The genre has been renamed.",
            "content": {
                "application/json": {
                    "examples": {
                        "genre_updated": {
                            "summary": "Renamed genre",
                            "value": {"id": 1, "name": "Sci-Fi"},
                        },
                    },
                },
            },
        },
        401: UNAUTHORIZED_RESPONSE,
        403: FORBIDDEN_RESPONSE,
        404: {
            "description": "Genre not found",
            "content": {
                "application/json": {
                    "examples": {
                        "genre_not_found": {
                            "summary": "Genre ID not found",
                            "value": {
                                "detail": (
                                    "Genre with the given ID=1 does "
                                    "not exist."
                                )
                            },
                        }
                    }
                }
            },
        },
        409: {
            "description": "Genre already exists",
            "content": {
                "application/json": {
                    "examples": {
                        "duplicate_genre": {
                            "summary": "Duplicate genre name",
                            "value": {
                                "detail": (
                                    "Genre with the name 'Action' "
                                    "already exists."
                                )
                            },
                        }
                    }
                }
            },
        },
        500: {
            "description": "Database error during genre update",
            "content": {
                "application/json": {
                    "examples": {
                        "database_error": {
                            "summary": "Genre update failed",
                            "value": {
                                "detail": (
                                    "An error occurred during genre "
                                    "updating."
                                )
                            },
                        }
                    }
                }
            },
        },
    },
)
async def update_genre(
    genre_id: int,
    genre_data: GenreRequestSchema,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> GenreResponseSchema:
    genre_result = await db.execute(
        select(GenreModel).where(GenreModel.id == genre_id)
    )
    db_genre = genre_result.scalar_one_or_none()

    if not db_genre:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=(
                f"Genre with the given ID={genre_id} does not exist."
            ),
        )

    existing_result = await db.execute(
        select(GenreModel)
        .where(GenreModel.name == genre_data.name)
        .where(GenreModel.id != db_genre.id)
    )
    existing_genre = existing_result.scalar_one_or_none()

    if existing_genre:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                f"Genre with the name {genre_data.name!r} already exists."
            ),
        )

    try:
        db_genre.name = genre_data.name
        db.add(db_genre)
        await db.commit()
    except SQLAlchemyError as error:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="An error occurred during genre updating.",
        ) from error
    else:
        return GenreResponseSchema.model_validate(db_genre)


@router.delete(
    "/genres/{genre_id}/",
    dependencies=[Depends(moderator_or_admin)],
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete a genre",
    description=(
        "Delete a movie genre by ID. Accessible only to moderators "
        "or administrators. Fails with a conflict if at least one "
        "movie references the genre."
    ),
    responses={
        401: UNAUTHORIZED_RESPONSE,
        403: FORBIDDEN_RESPONSE,
        404: {
            "description": "Genre not found",
            "content": {
                "application/json": {
                    "examples": {
                        "genre_not_found": {
                            "summary": "Genre ID not found",
                            "value": {
                                "detail": (
                                    "Genre with the given ID=1 does "
                                    "not exist."
                                )
                            },
                        }
                    }
                }
            },
        },
        409: {
            "description": "Genre is referenced by movies",
            "content": {
                "application/json": {
                    "examples": {
                        "genre_in_use": {
                            "summary": "Genre referenced by a movie",
                            "value": {
                                "detail": (
                                    "Genre cannot be deleted if a "
                                    "movie references it."
                                )
                            },
                        }
                    }
                }
            },
        },
    },
)
async def delete_genre(
    genre_id: int,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> None:
    genre_result = await db.execute(
        select(GenreModel)
        .options(selectinload(GenreModel.movies))
        .where(GenreModel.id == genre_id)
    )
    db_genre = genre_result.scalars().first()

    if not db_genre:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=(
                f"Genre with the given ID={genre_id} does not exist."
            ),
        )
    if db_genre.movies:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                "Genre cannot be deleted if a movie references it."
            ),
        )

    await db.delete(db_genre)
    await db.commit()


@router.get(
    "/genres/",
    response_model=GenreListResponseSchema,
    summary="Get list of genres",
    description=(
        "Returns all genres sorted alphabetically by name along with the "
        "total count of associated movies. Raises 404 when no genres "
        "exist. Public, no authentication required."
    ),
    responses={
        200: {
            "description": "All genres with their movie counts.",
            "content": {
                "application/json": {
                    "examples": {
                        "genre_list": {
                            "summary": "Genres by name",
                            "value": {
                                "genres": [
                                    {
                                        "id": 1,
                                        "name": "Action",
                                        "total_movies": 12,
                                    },
                                    {
                                        "id": 2,
                                        "name": "Sci-Fi",
                                        "total_movies": 7,
                                    },
                                ],
                            },
                        },
                    },
                },
            },
        },
        404: {
            "description": "No genres found in the database.",
            "content": {
                "application/json": {
                    "examples": {
                        "no_genres_found": {
                            "summary": "Empty genres list",
                            "value": {
                                "detail": "No genres found.",
                            },
                        },
                    },
                },
            },
        },
    },
)
async def get_genre_list(
    db: Annotated[AsyncSession, Depends(get_db)]
) -> GenreListResponseSchema:
    stmt = (
        select(
            GenreModel.id,
            GenreModel.name,
            func.count(MovieModel.id).label("total_movies")
        )
        .outerjoin(GenreModel.movies)
        .group_by(GenreModel.id)
        .order_by(GenreModel.name)
    )
    genres_result = await db.execute(stmt)
    genres = genres_result.all()

    if not genres:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No genres found."
        )

    genres = [
        GenreItemResponseSchema.model_validate(genre)
        for genre in genres
    ]

    return GenreListResponseSchema(genres=genres)


@router.post(
    "/stars/",
    response_model=StarResponseSchema,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(moderator_or_admin)],
    summary="Create a new star",
    description=(
        "Create a new star by name. Accessible only to "
        "moderators or administrators. Prevents duplicate star names."
    ),
    responses={
        201: {
            "description": "The star has been created.",
            "content": {
                "application/json": {
                    "examples": {
                        "star_created": {
                            "summary": "New star",
                            "value": {"id": 1, "name": "Leonardo DiCaprio"},
                        },
                    },
                },
            },
        },
        401: UNAUTHORIZED_RESPONSE,
        403: FORBIDDEN_RESPONSE,
        409: {
            "description": "Star already exists",
            "content": {
                "application/json": {
                    "examples": {
                        "duplicate_star": {
                            "summary": "Duplicate star name",
                            "value": {
                                "detail": (
                                    "Star with the name 'Leonardo DiCaprio' "
                                    "already exists."
                                )
                            },
                        }
                    }
                }
            },
        },
        500: {
            "description": "Database error during star creation",
            "content": {
                "application/json": {
                    "examples": {
                        "database_error": {
                            "summary": "Star creation failed",
                            "value": {
                                "detail": (
                                    "An error occurred during star "
                                    "creation."
                                )
                            },
                        }
                    }
                }
            },
        },
    },
)
async def create_star(
    star_data: StarRequestSchema,
    db: Annotated[AsyncSession, Depends(get_db)]
) -> StarResponseSchema:
    existing_result = await db.execute(
        select(StarModel).where(StarModel.name == star_data.name)
    )
    existing_star = existing_result.scalar_one_or_none()

    if existing_star:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                f"Star with the name {star_data.name!r} already exists."
            ),
        )

    try:
        star = StarModel(name=star_data.name)
        db.add(star)
        await db.commit()
    except SQLAlchemyError as error:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="An error occurred during star creation.",
        ) from error
    else:
        return StarResponseSchema.model_validate(star)


@router.get(
    "/stars/",
    response_model=StarListSchema,
    summary="Get list of stars",
    description=(
        "Retrieve all available stars from the database and return them "
        "as a StarListSchema response. Raises 404 when no stars exist. "
        "Public, no authentication required."
    ),
    responses={
        200: {
            "description": "All stars.",
            "content": {
                "application/json": {
                    "examples": {
                        "star_list": {
                            "summary": "Stars",
                            "value": {
                                "stars": [
                                    {"id": 1, "name": "Leonardo DiCaprio"},
                                    {"id": 2, "name": "Christian Bale"},
                                ],
                            },
                        },
                    },
                },
            },
        },
        404: {
            "description": "No stars found",
            "content": {
                "application/json": {
                    "examples": {
                        "no_stars_found": {
                            "summary": "Empty stars list",
                            "value": {
                                "detail": "No stars found."
                            },
                        }
                    }
                }
            },
        },
    },
)
async def get_stars_list(
    db: Annotated[AsyncSession, Depends(get_db)]
) -> StarListSchema:
    stars_result = await db.execute(select(StarModel))
    stars = stars_result.scalars().all()

    if not stars:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No stars found."
        )

    stars_list = [StarResponseSchema.model_validate(star) for star in stars]

    return StarListSchema(stars=stars_list)


@router.patch(
    "/stars/{star_id}/",
    dependencies=[Depends(moderator_or_admin)],
    response_model=StarResponseSchema,
    summary="Update a star",
    description=(
        "Update an existing star name by ID. Accessible only "
        "to moderators or administrators. Prevents duplicate star "
        "names."
    ),
    responses={
        200: {
            "description": "The star has been renamed.",
            "content": {
                "application/json": {
                    "examples": {
                        "star_updated": {
                            "summary": "Renamed star",
                            "value": {"id": 2, "name": "Christian Bale"},
                        },
                    },
                },
            },
        },
        401: UNAUTHORIZED_RESPONSE,
        403: FORBIDDEN_RESPONSE,
        404: {
            "description": "Star not found",
            "content": {
                "application/json": {
                    "examples": {
                        "star_not_found": {
                            "summary": "Star ID not found",
                            "value": {
                                "detail": (
                                    "Star with the given ID=1 does "
                                    "not exist."
                                )
                            },
                        }
                    }
                }
            },
        },
        409: {
            "description": "Star already exists",
            "content": {
                "application/json": {
                    "examples": {
                        "duplicate_star": {
                            "summary": "Duplicate star name",
                            "value": {
                                "detail": (
                                    "Star with the name 'Leonardo DiCaprio' "
                                    "already exists."
                                )
                            },
                        }
                    }
                }
            },
        },
        500: {
            "description": "Database error during star update",
            "content": {
                "application/json": {
                    "examples": {
                        "database_error": {
                            "summary": "Star update failed",
                            "value": {
                                "detail": (
                                    "An error occurred during star "
                                    "updating."
                                )
                            },
                        }
                    }
                }
            },
        },
    },
)
async def update_star(
    star_id: int,
    star_data: StarRequestSchema,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> StarResponseSchema:
    star_result = await db.execute(
        select(StarModel).where(StarModel.id == star_id)
    )
    db_star = star_result.scalar_one_or_none()

    if not db_star:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=(
                f"Star with the given ID={star_id} does not exist."
            ),
        )

    existing_result = await db.execute(
        select(StarModel)
        .where(StarModel.name == star_data.name)
        .where(StarModel.id != db_star.id)
    )
    existing_star = existing_result.scalar_one_or_none()

    if existing_star:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                f"Star with the name {star_data.name!r} already exists."
            ),
        )

    try:
        db_star.name = star_data.name
        db.add(db_star)
        await db.commit()
    except SQLAlchemyError as error:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="An error occurred during star updating.",
        ) from error
    else:
        return StarResponseSchema.model_validate(db_star)


@router.delete(
    "/stars/{star_id}/",
    dependencies=[Depends(moderator_or_admin)],
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete a star",
    description=(
        "Delete a star by ID. Accessible only to moderators "
        "or administrators. Fails with a conflict if at least one "
        "movie references the star."
    ),
    responses={
        401: UNAUTHORIZED_RESPONSE,
        403: FORBIDDEN_RESPONSE,
        404: {
            "description": "Star not found",
            "content": {
                "application/json": {
                    "examples": {
                        "star_not_found": {
                            "summary": "Star ID not found",
                            "value": {
                                "detail": (
                                    "Star with the given ID=1 does "
                                    "not exist."
                                )
                            },
                        }
                    }
                }
            },
        },
        409: {
            "description": "Star is referenced by movies",
            "content": {
                "application/json": {
                    "examples": {
                        "star_in_use": {
                            "summary": "Star referenced by a movie",
                            "value": {
                                "detail": (
                                    "Star cannot be deleted if a "
                                    "movie references it."
                                )
                            },
                        }
                    }
                }
            },
        },
    },
)
async def delete_star(
    star_id: int,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> None:
    star_result = await db.execute(
        select(StarModel)
        .options(selectinload(StarModel.movies))
        .where(StarModel.id == star_id)
    )
    db_star = star_result.scalars().first()

    if not db_star:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=(
                f"Star with the given ID={star_id} does not exist."
            ),
        )
    if db_star.movies:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                "Star cannot be deleted if a movie references it."
            ),
        )

    await db.delete(db_star)
    await db.commit()


@router.post(
    "/directors/",
    response_model=DirectorResponseSchema,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(moderator_or_admin)],
    summary="Create a new director",
    description=(
        "Create a new director by name. Accessible only to "
        "moderators or administrators. Prevents duplicate directors names."
    ),
    responses={
        201: {
            "description": "The director has been created.",
            "content": {
                "application/json": {
                    "examples": {
                        "director_created": {
                            "summary": "New director",
                            "value": {"id": 1, "name": "Christopher Nolan"},
                        },
                    },
                },
            },
        },
        401: UNAUTHORIZED_RESPONSE,
        403: FORBIDDEN_RESPONSE,
        409: {
            "description": "Director already exists",
            "content": {
                "application/json": {
                    "examples": {
                        "duplicate_director": {
                            "summary": "Duplicate director name",
                            "value": {
                                "detail": (
                                    "Director with the name "
                                    "'Christopher Nolan' already exists."
                                )
                            },
                        }
                    }
                }
            },
        },
        500: {
            "description": "Database error during director creation",
            "content": {
                "application/json": {
                    "examples": {
                        "database_error": {
                            "summary": "Director creation failed",
                            "value": {
                                "detail": (
                                    "An error occurred during "
                                    "director creation."
                                )
                            },
                        }
                    }
                }
            },
        },
    },
)
async def create_director(
    director_data: DirectorRequestSchema,
    db: Annotated[AsyncSession, Depends(get_db)]
) -> DirectorResponseSchema:
    existing_result = await db.execute(
        select(DirectorModel).where(DirectorModel.name == director_data.name)
    )
    existing_director = existing_result.scalar_one_or_none()

    if existing_director:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                f"Director with the name {director_data.name!r} "
                "already exists."
            ),
        )

    try:
        director = DirectorModel(name=director_data.name)
        db.add(director)
        await db.commit()
    except SQLAlchemyError as error:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="An error occurred during director creation.",
        ) from error
    else:
        return DirectorResponseSchema.model_validate(director)


@router.get(
    "/directors/",
    response_model=DirectorListSchema,
    summary="Get list of directors",
    description=(
        "Retrieve all available directors from the database"
        " and return them as a DirectorListSchema response. Raises 404 "
        "when no directors exist. Public, no authentication required."
    ),
    responses={
        200: {
            "description": "All directors.",
            "content": {
                "application/json": {
                    "examples": {
                        "director_list": {
                            "summary": "Directors",
                            "value": {
                                "directors": [
                                    {"id": 1, "name": "Christopher Nolan"},
                                    {"id": 2, "name": "Denis Villeneuve"},
                                ],
                            },
                        },
                    },
                },
            },
        },
        404: {
            "description": "No directors found",
            "content": {
                "application/json": {
                    "examples": {
                        "no_directors_found": {
                            "summary": "Empty directors list",
                            "value": {
                                "detail": "No directors found."
                            },
                        }
                    }
                }
            },
        },
    },
)
async def get_directors_list(
    db: Annotated[AsyncSession, Depends(get_db)]
) -> DirectorListSchema:
    directors_result = await db.execute(select(DirectorModel))
    directors = directors_result.scalars().all()

    if not directors:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No directors found."
        )

    directors_list = [
        DirectorResponseSchema.model_validate(director)
        for director in directors
    ]

    return DirectorListSchema(directors=directors_list)


@router.patch(
    "/directors/{director_id}/",
    dependencies=[Depends(moderator_or_admin)],
    response_model=DirectorResponseSchema,
    summary="Update a director",
    description=(
        "Update an existing director name by ID. Accessible only "
        "to moderators or administrators. Prevents duplicate"
        " director names."
    ),
    responses={
        200: {
            "description": "The director has been renamed.",
            "content": {
                "application/json": {
                    "examples": {
                        "director_updated": {
                            "summary": "Renamed director",
                            "value": {"id": 2, "name": "Denis Villeneuve"},
                        },
                    },
                },
            },
        },
        401: UNAUTHORIZED_RESPONSE,
        403: FORBIDDEN_RESPONSE,
        404: {
            "description": "Director not found",
            "content": {
                "application/json": {
                    "examples": {
                        "director_not_found": {
                            "summary": "Director ID not found",
                            "value": {
                                "detail": (
                                    "Director with the given"
                                    " ID=1 does not exist."
                                )
                            },
                        }
                    }
                }
            },
        },
        409: {
            "description": "Director already exists",
            "content": {
                "application/json": {
                    "examples": {
                        "duplicate_director": {
                            "summary": "Duplicate director name",
                            "value": {
                                "detail": (
                                    "Director with the name "
                                    "'Christopher Nolan' already exists."
                                )
                            },
                        }
                    }
                }
            },
        },
        500: {
            "description": "Database error during director update",
            "content": {
                "application/json": {
                    "examples": {
                        "database_error": {
                            "summary": "Director update failed",
                            "value": {
                                "detail": (
                                    "An error occurred during "
                                    "director updating."
                                )
                            },
                        }
                    }
                }
            },
        },
    },
)
async def update_director(
    director_id: int,
    director_data: DirectorRequestSchema,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> DirectorResponseSchema:
    director_result = await db.execute(
        select(DirectorModel).where(DirectorModel.id == director_id)
    )
    db_director = director_result.scalar_one_or_none()

    if not db_director:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=(
                f"Director with the given ID={director_id} does not exist."
            ),
        )

    existing_result = await db.execute(
        select(DirectorModel)
        .where(DirectorModel.name == director_data.name)
        .where(DirectorModel.id != db_director.id)
    )
    existing_director = existing_result.scalar_one_or_none()

    if existing_director:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                f"Director with the name {director_data.name!r} "
                "already exists."
            ),
        )

    try:
        db_director.name = director_data.name
        db.add(db_director)
        await db.commit()
    except SQLAlchemyError as error:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="An error occurred during director updating.",
        ) from error
    else:
        return DirectorResponseSchema.model_validate(db_director)


@router.delete(
    "/directors/{director_id}/",
    dependencies=[Depends(moderator_or_admin)],
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete a director",
    description=(
        "Delete a director by ID. Accessible only to moderators "
        "or administrators. Fails with a conflict if at least one "
        "movie references the director."
    ),
    responses={
        401: UNAUTHORIZED_RESPONSE,
        403: FORBIDDEN_RESPONSE,
        404: {
            "description": "Director not found",
            "content": {
                "application/json": {
                    "examples": {
                        "director_not_found": {
                            "summary": "Director ID not found",
                            "value": {
                                "detail": (
                                    "Director with the given "
                                    "ID=1 does not exist."
                                )
                            },
                        }
                    }
                }
            },
        },
        409: {
            "description": "Director is referenced by movies",
            "content": {
                "application/json": {
                    "examples": {
                        "director_in_use": {
                            "summary": "Director referenced by a movie",
                            "value": {
                                "detail": (
                                    "Director cannot be deleted if a "
                                    "movie references it."
                                )
                            },
                        }
                    }
                }
            },
        },
    },
)
async def delete_director(
    director_id: int,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> None:
    director_result = await db.execute(
        select(DirectorModel)
        .options(selectinload(DirectorModel.movies))
        .where(DirectorModel.id == director_id)
    )
    db_director = director_result.scalars().first()

    if not db_director:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=(
                f"Director with the given ID={director_id} does not exist."
            ),
        )
    if db_director.movies:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                "Director cannot be deleted if a movie references it."
            ),
        )

    await db.delete(db_director)
    await db.commit()
