from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status, Request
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

from routes.responses import FORBIDDEN_RESPONSE, UNAUTHORIZED_RESPONSE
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
                            "value": {
                                "detail": "Movie not found",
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
async def reaction(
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
            detail="Movie not found"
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
