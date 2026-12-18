from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status, Query, Request
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError, IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from database import (
    FavoriteMovieModel,
    UserModel,
    MovieModel,
    get_db,
)
from routes.movie_list import movie_list_with_filters
from routes.responses import UNAUTHORIZED_RESPONSE
from schemas import (
    MessageResponseSchema,
    MovieListResponseSchema,
    MovieFilterParams
)
from security.http import get_current_user

router = APIRouter()


@router.post(
    "/movies/{movie_id}/",
    response_model=MessageResponseSchema,
    summary="Add movie to favorites",
    description=(
        "Adds the specified movie to the current user's favorites. "
        "Adding a movie that is already in favorites is not an error: "
        "nothing changes and the message says so. "
        "Requires an authenticated active user."
    ),
    responses={
        200: {
            "description": "The movie is in the user's favorites.",
            "content": {
                "application/json": {
                    "examples": {
                        "added": {
                            "summary": "Movie added",
                            "value": {
                                "message": (
                                    "Movie has been added to favorites."
                                ),
                            },
                        },
                        "already_added": {
                            "summary": "Movie was already in favorites",
                            "value": {
                                "message": (
                                    "Movie has already been added "
                                    "to favorites."
                                ),
                            },
                        },
                    },
                },
            },
        },
        401: UNAUTHORIZED_RESPONSE,
        404: {
            "description": "Movie not found.",
            "content": {
                "application/json": {
                    "examples": {
                        "movie_not_found": {
                            "summary": "Missing movie",
                            "value": {"detail": "Movie not found."},
                        },
                    },
                },
            },
        },
        500: {
            "description": "Database error while adding the movie.",
            "content": {
                "application/json": {
                    "examples": {
                        "favorite_db_error": {
                            "summary": "Failed to save the favorite",
                            "value": {
                                "detail": (
                                    "An error occurred while adding "
                                    "the movie to favorites."
                                ),
                            },
                        },
                    },
                },
            },
        },
    },
)
async def add_favorite_movie(
    movie_id: int,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[UserModel, Depends(get_current_user)]
) -> MessageResponseSchema:
    result_movie = await db.execute(
        select(MovieModel)
        .where(MovieModel.id == movie_id)
    )
    db_movie = result_movie.scalar_one_or_none()

    if not db_movie:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Movie not found."
        )

    stmt_favorite_movie = (
        select(FavoriteMovieModel)
        .where(
            (FavoriteMovieModel.movie_id == db_movie.id),
            (FavoriteMovieModel.user_id == current_user.id)
        )
    )
    result_favorite_movie = await db.execute(stmt_favorite_movie)
    db_favorite_movie = result_favorite_movie.scalar_one_or_none()

    try:
        if db_favorite_movie:
            message = "Movie has already been added to favorites."
        else:
            favorite_movie = FavoriteMovieModel(
                user_id=current_user.id,
                movie_id=db_movie.id
            )
            db.add(favorite_movie)
            await db.commit()
            message = "Movie has been added to favorites."
    except IntegrityError:
        await db.rollback()
        return MessageResponseSchema(
            message="Movie has already been added to favorites."
        )
    except SQLAlchemyError as error:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="An error occurred while adding the movie to favorites."
        ) from error
    else:
        return MessageResponseSchema(message=message)


@router.delete(
    "/movies/{movie_id}/",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Remove movie from favorites",
    description=(
        "Removes the specified movie from the current user's favorites. "
        "Returns 204 even if the movie was not in favorites, so a "
        "repeated request gives the same result. "
        "Requires an authenticated active user."
    ),
    responses={
        401: UNAUTHORIZED_RESPONSE,
        404: {
            "description": "Movie not found.",
            "content": {
                "application/json": {
                    "examples": {
                        "movie_not_found": {
                            "summary": "Missing movie",
                            "value": {"detail": "Movie not found."},
                        },
                    },
                },
            },
        },
    },
)
async def delete_favorite_movie(
    movie_id: int,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[UserModel, Depends(get_current_user)]
) -> None:
    result_movie = await db.execute(
        select(MovieModel)
        .where(MovieModel.id == movie_id)
    )
    db_movie = result_movie.scalar_one_or_none()

    if not db_movie:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Movie not found."
        )

    stmt_favorite_movie = (
        select(FavoriteMovieModel)
        .where(
            (FavoriteMovieModel.movie_id == db_movie.id),
            (FavoriteMovieModel.user_id == current_user.id)
        )
    )
    result_favorite_movie = await db.execute(stmt_favorite_movie)
    db_favorite_movie = result_favorite_movie.scalar_one_or_none()

    if db_favorite_movie:
        await db.delete(db_favorite_movie)
        await db.commit()


@router.get(
    "/movies/",
    response_model=MovieListResponseSchema,
    summary="Get a paginated list of favorite movies",
    description=(
        "Returns the current user's favorite movies with the same "
        "pagination, filters, search and sorting as the movie catalog. "
        "Links to the previous and next pages keep the query parameters. "
        "Requires an authenticated active user."
    ),
    responses={
        200: {
            "description": "A page of the user's favorite movies.",
            "content": {
                "application/json": {
                    "examples": {
                        "favorite_page": {
                            "summary": "Second page of three",
                            "value": {
                                "movies": [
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
                                "prev_page": (
                                    "http://127.0.0.1:8000/api/v1/"
                                    "favorites/movies/?page=1&per_page=1"
                                ),
                                "next_page": (
                                    "http://127.0.0.1:8000/api/v1/"
                                    "favorites/movies/?page=3&per_page=1"
                                ),
                                "total_pages": 3,
                                "total_items": 3,
                            },
                        },
                    },
                },
            },
        },
        401: UNAUTHORIZED_RESPONSE,
        404: {
            "description": (
                "No favorite movies match the query, or the page "
                "is out of range."
            ),
            "content": {
                "application/json": {
                    "examples": {
                        "no_movies": {
                            "summary": "No movies found",
                            "value": {"detail": "No movies found."},
                        },
                    },
                },
            },
        },
    },
)
async def get_favorite_movies_list(
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    params: Annotated[MovieFilterParams, Query()],
    current_user: Annotated[UserModel, Depends(get_current_user)],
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
    stmt = (
        select(MovieModel)
        .join(FavoriteMovieModel)
        .where(
            FavoriteMovieModel.user_id == current_user.id
        )
    )

    movie_list = await movie_list_with_filters(
        stmt=stmt,
        params=params,
        page=page,
        per_page=per_page,
        request=request,
        db=db
    )

    return movie_list
