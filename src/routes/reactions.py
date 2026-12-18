from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from database import (
    RatingModel,
    ReactionModel,
    UserModel,
    MovieModel,
    get_db,
)
from routes.responses import UNAUTHORIZED_RESPONSE
from schemas import (
    ReactionRequestSchema,
    ReactionResponseSchema,
    RatingRequestSchema,
    MessageResponseSchema
)
from security.http import get_current_user

router = APIRouter()


@router.post(
    "/movies/{movie_id}/reaction/",
    response_model=ReactionResponseSchema,
    summary="Toggle or set movie reaction",
    description=(
        "Sets a reaction for the specified movie, updates it if "
        "different, or removes it if the same reaction is sent again. "
        "The reaction is like or dislike; a user has at most one reaction "
        "per movie. The response shows the resulting reaction, or null "
        "when it was removed. Requires an authenticated active user."
    ),
    responses={
        200: {
            "description": "The resulting state of the reaction.",
            "content": {
                "application/json": {
                    "examples": {
                        "reaction_set": {
                            "summary": "Reaction set or changed",
                            "value": {
                                "reaction": "like",
                                "message": "You liked this movie.",
                            },
                        },
                        "reaction_removed": {
                            "summary": "Same reaction sent again",
                            "value": {
                                "reaction": None,
                                "message": "You removed your reaction.",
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
                            "value": {
                                "detail": "Movie not found.",
                            },
                        },
                    },
                },
            },
        },
        500: {
            "description": "Database error while saving reaction.",
            "content": {
                "application/json": {
                    "examples": {
                        "reaction_db_error": {
                            "summary": "Failed to persist reaction",
                            "value": {
                                "detail": (
                                    "An error occurred while changing "
                                    "the reaction."
                                ),
                            },
                        },
                    },
                },
            },
        },
    },
)
async def toggle_reaction(
    movie_id: int,
    reaction_data: ReactionRequestSchema,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[UserModel, Depends(get_current_user)]
) -> ReactionResponseSchema:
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

    stmt_reaction = (
        select(ReactionModel)
        .where(
            (ReactionModel.movie_id == db_movie.id),
            (ReactionModel.user_id == current_user.id)
        )
    )
    result_reaction = await db.execute(stmt_reaction)
    db_reaction = result_reaction.scalar_one_or_none()

    message = f"You {reaction_data.reaction}d this movie."
    reaction = None
    try:
        if not db_reaction:
            db_reaction = ReactionModel(
                reaction=reaction_data.reaction,
                user_id=current_user.id,
                movie_id=db_movie.id
            )
            db.add(db_reaction)
            reaction = db_reaction.reaction
        elif db_reaction.reaction != reaction_data.reaction:
            db_reaction.reaction = reaction_data.reaction
            reaction = db_reaction.reaction
        else:
            await db.delete(db_reaction)
            message = "You removed your reaction."
        await db.commit()
    except SQLAlchemyError as error:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="An error occurred while changing the reaction."
        ) from error
    else:
        return ReactionResponseSchema(
            reaction=reaction,
            message=message
        )


@router.put(
    "/movies/{movie_id}/rating/",
    response_model=MessageResponseSchema,
    summary="Set or update movie rating",
    description=(
        "Creates a new rating (1-10) for the specified movie or "
        "updates the current user's existing rating. The rating is an "
        "integer from 1 to 10, anything else is rejected with 422. The "
        "average rating is shown in the movie details. Requires an "
        "authenticated active user."
    ),
    responses={
        200: {
            "description": "The rating has been saved.",
            "content": {
                "application/json": {
                    "examples": {
                        "movie_rated": {
                            "summary": "Rating saved",
                            "value": {"message": "You rated this movie 9."},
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
                            "value": {
                                "detail": "Movie not found.",
                            },
                        },
                    },
                },
            },
        },
        500: {
            "description": "Database error while saving rating.",
            "content": {
                "application/json": {
                    "examples": {
                        "rating_db_error": {
                            "summary": "Failed to persist rating",
                            "value": {
                                "detail": (
                                    "An error occurred while changing "
                                    "the rating."
                                ),
                            },
                        },
                    },
                },
            },
        },
    },
)
async def set_rating(
    movie_id: int,
    rating_data: RatingRequestSchema,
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

    stmt_rating = (
        select(RatingModel)
        .where(
            (RatingModel.movie_id == db_movie.id),
            (RatingModel.user_id == current_user.id)
        )
    )
    result_rating = await db.execute(stmt_rating)
    db_rating = result_rating.scalar_one_or_none()

    try:
        if db_rating:
            db_rating.rating = rating_data.rating
        else:
            db_rating = RatingModel(
                rating=rating_data.rating,
                movie_id=movie_id,
                user_id=current_user.id
            )
            db.add(db_rating)
        await db.commit()
    except SQLAlchemyError as error:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="An error occurred while changing the rating."
        ) from error
    else:
        return MessageResponseSchema(
            message=f"You rated this movie {rating_data.rating}."
        )


@router.delete(
    "/movies/{movie_id}/rating/",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete movie rating",
    description=(
        "Deletes the current user's rating for the specified movie. "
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
                            "summary": "Movie not found.",
                            "value": {
                                "detail": (
                                    "Movie not found."
                                ),
                            },
                        },
                    },
                },
            },
        },
    },
)
async def delete_rating(
    movie_id: int,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[UserModel, Depends(get_current_user)]
) -> None:
    stmt = select(MovieModel).where(MovieModel.id == movie_id)
    result = await db.execute(stmt)
    db_movie = result.scalar_one_or_none()

    if not db_movie:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Movie not found."
        )

    stmt_rating = (
        select(RatingModel)
        .where(
            (RatingModel.movie_id == db_movie.id),
            (RatingModel.user_id == current_user.id)
        )
    )
    result_rating = await db.execute(stmt_rating)
    db_rating = result_rating.scalar_one_or_none()

    if db_rating:
        await db.delete(db_rating)
        await db.commit()
