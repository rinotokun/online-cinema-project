import math

from datetime import datetime, timezone
from typing import Annotated

from fastapi import (
    APIRouter,
    Depends,
    HTTPException,
    status,
    Request,
    Query,
    BackgroundTasks
)
from sqlalchemy import select, func
from sqlalchemy.exc import SQLAlchemyError, IntegrityError
from sqlalchemy.orm import aliased, with_expression
from sqlalchemy.ext.asyncio import AsyncSession

from config import get_accounts_email_notificator
from database import (
    CommentModel,
    CommentLikeModel,
    MovieModel,
    UserModel,
    get_db,
)
from notifications import EmailSenderInterface
from routes.responses import UNAUTHORIZED_RESPONSE
from schemas import (
    CommentResponseSchema,
    CommentRequestSchema,
    CommentListItemSchema,
    CommentListResponseSchema,
    MessageResponseSchema
)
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
        "The author of the parent comment is notified by email in the "
        "background, unless they reply to their own comment. "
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
    background_tasks: BackgroundTasks,
    reply_data: CommentRequestSchema,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[UserModel, Depends(get_current_user)],
    email_sender: Annotated[
        EmailSenderInterface,
        Depends(get_accounts_email_notificator)
    ],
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

    result_user = await db.execute(
        select(UserModel)
        .where(UserModel.id == db_comment.user_id)
    )
    db_user = result_user.scalar_one()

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
        if current_user.id != db_user.id:
            background_tasks.add_task(
                email_sender.send_comment_reply_email,
                str(db_user.email),
                current_user.id,
                db_movie.name,
                reply_data.text
            )

        return CommentResponseSchema.model_validate(reply)


@router.get(
    "/movies/{movie_id}/comments/",
    response_model=CommentListResponseSchema,
    summary="List comments of a movie",
    description=(
        "Returns the top-level comments of the specified movie, newest "
        "first. Replies are not included: each item carries total_replies, "
        "the number of its direct replies, which a client can open with "
        "the replies endpoint. Results are paginated with page and "
        "per_page (1 to 20); prev_page and next_page are absolute links "
        "that keep the query parameters and are null on the first and "
        "last page. The author is exposed only as user_id. "
        "No authentication is required."
    ),
    responses={
        200: {
            "description": "A page of top-level comments.",
            "content": {
                "application/json": {
                    "examples": {
                        "comments_page": {
                            "summary": "First page of three",
                            "value": {
                                "comments": [
                                    {
                                        "text": "The ending gives me chills.",
                                        "id": 7,
                                        "created_at": "2026-12-18T13:38:00Z",
                                        "user_id": 3,
                                        "movie_id": 5,
                                        "parent_id": None,
                                        "total_replies": 2,
                                    },
                                    {
                                        "text": "Great soundtrack.",
                                        "id": 4,
                                        "created_at": "2026-12-18T12:10:00Z",
                                        "user_id": 4,
                                        "movie_id": 5,
                                        "parent_id": None,
                                        "total_replies": 0,
                                    },
                                ],
                                "prev_page": None,
                                "next_page": (
                                    "http://127.0.0.1:8000/api/v1/cinema/"
                                    "movies/5/comments/?page=2&per_page=2"
                                ),
                                "total_pages": 3,
                                "total_items": 5,
                            },
                        },
                    },
                },
            },
        },
        404: {
            "description": (
                "Movie not found, or there are no comments on the "
                "requested page."
            ),
            "content": {
                "application/json": {
                    "examples": {
                        "movie_not_found": {
                            "summary": "Missing movie",
                            "value": {"detail": "Movie not found."},
                        },
                        "comments_not_found": {
                            "summary": "No comments or page out of range",
                            "value": {"detail": "No comments found."},
                        },
                    },
                },
            },
        },
    },
)
async def get_comments_list(
    movie_id: int,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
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
) -> CommentListResponseSchema:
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

    replies = aliased(CommentModel)
    total_replies = (
        select(func.count(replies.parent_id))
        .where(replies.parent_id == CommentModel.id)
        .scalar_subquery()
    )
    stmt = (
        select(CommentModel)
        .options(with_expression(CommentModel.total_replies, total_replies))
        .where(CommentModel.movie_id == db_movie.id)
        .where(CommentModel.parent_id.is_(None))
    )

    count_items = await db.execute(
        select(func.count()).select_from(stmt.subquery())
    )
    total_items = count_items.scalar() or 0
    total_pages = math.ceil(total_items / per_page)

    if total_items == 0:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No comments found."
        )
    if page > total_pages:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No comments found."
        )

    start_item = per_page * page - per_page
    result = await db.execute(
        stmt.order_by(
            CommentModel.created_at.desc(),
            CommentModel.id.desc()
        )
        .offset(start_item)
        .limit(per_page)
    )
    comments = result.scalars().all()

    comments_list = [
        CommentListItemSchema.model_validate(comment)
        for comment in comments
    ]

    if page > 1:
        prev_page = request.url.include_query_params(
            page=(page - 1), per_page=per_page
        )
        prev_page = str(prev_page)
    else:
        prev_page = None

    if (total_pages - page) >= 1:
        next_page = request.url.include_query_params(
            page=(page + 1), per_page=per_page
        )
        next_page = str(next_page)
    else:
        next_page = None

    return CommentListResponseSchema(
        comments=comments_list,
        prev_page=prev_page,
        next_page=next_page,
        total_pages=total_pages,
        total_items=total_items
    )


@router.get(
    "/movies/{movie_id}/comments/{comment_id}/replies/",
    response_model=CommentListResponseSchema,
    summary="List replies to a comment",
    description=(
        "Returns the direct replies to the specified comment, oldest "
        "first, so the thread reads like a conversation. Replies can be "
        "nested to any depth: each reply has its own total_replies, and "
        "its replies are opened with this same endpoint using the reply's "
        "id. The comment must belong to the movie in the path, otherwise "
        "it is treated as not found. Pagination and response shape are "
        "the same as for the movie's comments. "
        "No authentication is required."
    ),
    responses={
        200: {
            "description": "A page of direct replies.",
            "content": {
                "application/json": {
                    "examples": {
                        "replies_page": {
                            "summary": "Replies to comment 1",
                            "value": {
                                "comments": [
                                    {
                                        "text": "Same here, watched it twice.",
                                        "id": 2,
                                        "created_at": "2026-12-18T13:40:00Z",
                                        "user_id": 4,
                                        "movie_id": 5,
                                        "parent_id": 1,
                                        "total_replies": 1,
                                    },
                                    {
                                        "text": "Totally agree.",
                                        "id": 6,
                                        "created_at": "2026-12-18T14:05:00Z",
                                        "user_id": 8,
                                        "movie_id": 5,
                                        "parent_id": 1,
                                        "total_replies": 0,
                                    },
                                ],
                                "prev_page": None,
                                "next_page": None,
                                "total_pages": 1,
                                "total_items": 2,
                            },
                        },
                    },
                },
            },
        },
        404: {
            "description": (
                "Movie not found, the comment does not exist or belongs "
                "to another movie, or there are no replies on the "
                "requested page."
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
                        "replies_not_found": {
                            "summary": "No replies or page out of range",
                            "value": {"detail": "No comments found."},
                        },
                    },
                },
            },
        },
    },
)
async def get_replies_list(
    movie_id: int,
    comment_id: int,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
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
) -> CommentListResponseSchema:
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

    sub_replies = aliased(CommentModel)
    total_replies = (
        select(func.count(sub_replies.parent_id))
        .where(sub_replies.parent_id == CommentModel.id)
        .scalar_subquery()
    )
    stmt = (
        select(CommentModel)
        .options(with_expression(CommentModel.total_replies, total_replies))
        .where(CommentModel.movie_id == db_movie.id)
        .where(CommentModel.parent_id == db_comment.id)
    )

    count_items = await db.execute(
        select(func.count()).select_from(stmt.subquery())
    )
    total_items = count_items.scalar() or 0
    total_pages = math.ceil(total_items / per_page)

    if total_items == 0:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No comments found."
        )
    if page > total_pages:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No comments found."
        )

    start_item = per_page * page - per_page
    result = await db.execute(
        stmt.order_by(CommentModel.id.asc())
        .offset(start_item)
        .limit(per_page)
    )
    comments = result.scalars().all()

    comments_list = [
        CommentListItemSchema.model_validate(comment)
        for comment in comments
    ]

    if page > 1:
        prev_page = request.url.include_query_params(
            page=(page - 1), per_page=per_page
        )
        prev_page = str(prev_page)
    else:
        prev_page = None

    if (total_pages - page) >= 1:
        next_page = request.url.include_query_params(
            page=(page + 1), per_page=per_page
        )
        next_page = str(next_page)
    else:
        next_page = None

    return CommentListResponseSchema(
        comments=comments_list,
        prev_page=prev_page,
        next_page=next_page,
        total_pages=total_pages,
        total_items=total_items
    )


@router.post(
    "/movies/{movie_id}/comments/{comment_id}/like/",
    response_model=MessageResponseSchema,
    summary="Like or unlike a comment",
    description=(
        "Toggles the current user's like on the specified comment or "
        "reply: the first call adds a like, the next one removes it. "
        "The comment must belong to the movie in the path, otherwise it "
        "is treated as not found. When a like is added, the author of the "
        "comment is notified by email in the background, unless they like "
        "their own comment; removing a like sends nothing. If two requests "
        "add the same like at once, only one is saved and the other gets "
        "a message that the comment is already liked. "
        "Requires an authenticated active user."
    ),
    responses={
        200: {
            "description": "The like has been added or removed.",
            "content": {
                "application/json": {
                    "examples": {
                        "liked": {
                            "summary": "Like added",
                            "value": {"message": "You liked a comment."},
                        },
                        "unliked": {
                            "summary": "Like removed",
                            "value": {
                                "message": (
                                    "You removed your like from the "
                                    "comment."
                                ),
                            },
                        },
                        "already_liked": {
                            "summary": "Saved by a parallel request",
                            "value": {
                                "message": (
                                    "You have already liked this comment."
                                ),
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
            "description": "Database error while saving or removing the like.",
            "content": {
                "application/json": {
                    "examples": {
                        "like_db_error": {
                            "summary": "Failed to update the like",
                            "value": {
                                "detail": (
                                    "An error occurred while you were "
                                    "liking."
                                ),
                            },
                        },
                    },
                },
            },
        },
    },
)
async def toggle_like_comment(
    movie_id: int,
    comment_id: int,
    background_tasks: BackgroundTasks,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[UserModel, Depends(get_current_user)],
    email_sender: Annotated[
        EmailSenderInterface,
        Depends(get_accounts_email_notificator)
    ],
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

    result_user = await db.execute(
        select(UserModel)
        .where(UserModel.id == db_comment.user_id)
    )
    db_user = result_user.scalar_one()

    result_comment_like = await db.execute(
        select(CommentLikeModel)
        .where(
            CommentLikeModel.user_id == current_user.id,
            CommentLikeModel.comment_id == db_comment.id
        )
    )
    db_comment_like = result_comment_like.scalar_one_or_none()
    message = "You liked a comment."
    is_new_like = False

    try:
        if db_comment_like:
            await db.delete(db_comment_like)
            message = "You removed your like from the comment."
        else:
            db_comment_like = CommentLikeModel(
                user_id=current_user.id,
                comment_id=db_comment.id
            )
            is_new_like = True
            db.add(db_comment_like)
        await db.commit()
    except IntegrityError:
        await db.rollback()
        return MessageResponseSchema(
            message="You have already liked this comment."
        )
    except SQLAlchemyError as error:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="An error occurred while you were liking."
        ) from error
    else:
        if is_new_like and db_user.id != current_user.id:
            background_tasks.add_task(
                email_sender.send_comment_like_email,
                str(db_user.email),
                current_user.id,
                db_movie.name
            )

        return MessageResponseSchema(message=message)
