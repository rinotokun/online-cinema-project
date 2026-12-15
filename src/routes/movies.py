from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError, IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import joinedload, selectinload

from database import (
    Base,
    DirectorModel,
    GenreModel,
    StarModel,
    CertificationModel,
    MovieModel,
    get_db,
)
from routes.responses import FORBIDDEN_RESPONSE, UNAUTHORIZED_RESPONSE
from schemas import MovieCreateSchema, MovieDetailSchema, MovieUpdateSchema
from security.http import moderator_or_admin

router = APIRouter()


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
        "and runtime."
    ),
    status_code=201,
    dependencies=[Depends(moderator_or_admin)],
    responses={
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
    "/movies/{movie_id}/",
    response_model=MovieDetailSchema,
    summary="Get movie details by ID",
    description=(
        "Fetch detailed information about a specific movie by its unique ID. "
        "This endpoint retrieves all available details for the movie, such as "
        "its name, year, runtime and IMDb rating, together with its "
        "certification, genres, directors and stars. If the movie with "
        "the given ID is not found, a 404 error will be returned."
    ),
    responses={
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
    movie = result.scalar_one_or_none()

    if not movie:
        raise HTTPException(
            status_code=404, detail="Movie with the given ID was not found."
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
        "runtime."
    ),
    responses={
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
            "does not exist, a 404 error will be returned."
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
            status_code=404,
            detail="Movie with the given ID was not found."
        )

    await db.delete(movie)
    await db.commit()
