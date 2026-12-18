from datetime import datetime, timezone
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status, Request
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError, IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from database import (
    CommentModel,
    CommentLikeModel,
    MovieModel,
    UserModel,
    get_db,
)
from routes.responses import UNAUTHORIZED_RESPONSE
from schemas import CommentResponseSchema, CommentRequestSchema
from security.http import get_current_user

router = APIRouter()


@router.post(
    "/movies/{movie_id}/comments/",
    response_model=CommentResponseSchema,
    status_code=status.HTTP_201_CREATED,
    summary="Comment on a movie",
    description=(
        "Creates a top-level comment on the specified movie on behalf of "
        "the current user. The text is trimmed of leading and trailing "
        "whitespace and must be 1 to 1500 characters long after trimming; "
        "whitespace-only text is rejected with 422. The author is exposed "
        "only as user_id. Requires an authenticated active user."
    ),
    responses={
        201: {
            "description": "The comment has been created.",
            "content": {
                "application/json": {
                    "examples": {
                        "comment_created": {
                            "summary": "New top-level comment",
                            "value": {
                                "text": "The ending still gives me chills.",
                                "id": 1,
                                "created_at": "2026-12-18T13:38:00Z",
                                "user_id": 3,
                                "movie_id": 5,
                                "parent_id": None,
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
            "description": "Database error while saving the comment.",
            "content": {
                "application/json": {
                    "examples": {
                        "comment_db_error": {
                            "summary": "Failed to save the comment",
                            "value": {
                                "detail": (
                                    "An error occurred during comment "
                                    "creation."
                                ),
                            },
                        },
                    },
                },
            },
        },
    },
)
async def create_comment(
    movie_id: int,
    comment_data: CommentRequestSchema,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[UserModel, Depends(get_current_user)]
) -> CommentResponseSchema:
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

    try:
        comment = CommentModel(
            text=comment_data.text,
            created_at=datetime.now(timezone.utc),
            user_id=current_user.id,
            movie_id=db_movie.id
        )
        db.add(comment)
        await db.commit()
    except SQLAlchemyError as error:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="An error occurred during comment creation."
        ) from error
    else:
        return CommentResponseSchema.model_validate(comment)


@router.post(
    "/movies/{movie_id}/comments/{comment_id}/replies/",
    response_model=CommentResponseSchema,
    status_code=status.HTTP_201_CREATED,
    summary="Reply to a comment",
    description=(
        "Creates a reply to the specified comment on behalf of the current "
        "user. The parent can be a top-level comment or another reply, so "
        "threads can be nested to any depth; the parent's id is returned "
        "as parent_id. The parent must belong to the movie in the path, "
        "otherwise the comment is treated as not found. Text rules are the "
        "same as for comments: trimmed, 1 to 1500 characters. "
        "Requires an authenticated active user."
    ),
    responses={
        201: {
            "description": "The reply has been created.",
            "content": {
                "application/json": {
                    "examples": {
                        "reply_created": {
                            "summary": "New reply",
                            "value": {
                                "text": "Same here, I watched it twice.",
                                "id": 2,
                                "created_at": "2026-12-18T13:40:00Z",
                                "user_id": 4,
                                "movie_id": 5,
                                "parent_id": 1,
                            },
                        },
                    },
                },
            },
        },
        401: UNAUTHORIZED_RESPONSE,
        404: {
            "description": (
                "Movie not found, or the comment does not exist or "
                "belongs to another movie."
            ),
            "content": {
                "application/json": {
                    "examples": {
                        "movie_not_found": {
                            "summary": "Missing movie",
                            "value": {"detail": "Movie not found."},
                        },
                        "comment_not_found": {
                            "summary": "Missing comment or another movie",
                            "value": {"detail": "Comment not found."},
                        },
                    },
                },
            },
        },
        500: {
            "description": "Database error while saving the reply.",
            "content": {
                "application/json": {
                    "examples": {
                        "reply_db_error": {
                            "summary": "Failed to save the reply",
                            "value": {
                                "detail": (
                                    "An error occurred during reply "
                                    "creation."
                                ),
                            },
                        },
                    },
                },
            },
        },
    },
)
async def create_reply(
    movie_id: int,
    comment_id: int,
    reply_data: CommentRequestSchema,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[UserModel, Depends(get_current_user)]
) -> CommentResponseSchema:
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

    result_comment = await db.execute(
        select(CommentModel)
        .where(CommentModel.id == comment_id)
    )
    db_comment = result_comment.scalar_one_or_none()

    if not db_comment or db_comment.movie_id != db_movie.id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Comment not found."
        )

    try:
        reply = CommentModel(
            text=reply_data.text,
            created_at=datetime.now(timezone.utc),
            user_id=current_user.id,
            movie_id=db_movie.id,
            parent_id=db_comment.id
        )
        db.add(reply)
        await db.commit()
    except SQLAlchemyError as error:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="An error occurred during reply creation."
        ) from error
    else:
        return CommentResponseSchema.model_validate(reply)
