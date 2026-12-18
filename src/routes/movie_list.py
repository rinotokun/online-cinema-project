import math

from fastapi import Request, HTTPException, status
from sqlalchemy import select, Select, func, or_
from sqlalchemy.ext.asyncio import AsyncSession

from database import (
    MovieModel,
    GenreModel,
    StarModel,
    DirectorModel
)
from schemas import (
    MovieListItemSchema,
    MovieListResponseSchema,
    MovieFilterParams
)


async def movie_list_with_filters(
    stmt: Select,
    params: MovieFilterParams,
    page: int,
    per_page: int,
    request: Request,
    db: AsyncSession
) -> MovieListResponseSchema:
    if params.year:
        stmt = stmt.where(MovieModel.year == params.year)

    if params.minimum_imdb_rating:
        stmt = stmt.where(MovieModel.imdb >= params.minimum_imdb_rating)

    if params.genre_id:
        stmt = stmt.where(
            MovieModel.genres.any(GenreModel.id == params.genre_id)
        )

    if params.search:
        stmt = stmt.where(
            or_(
                MovieModel.name.icontains(params.search),
                MovieModel.description.icontains(params.search),
                MovieModel.stars.any(StarModel.name.icontains(params.search)),
                MovieModel.directors.any(
                    DirectorModel.name.icontains(params.search)
                ),
            )
        )

    count_items = await db.execute(
        select(func.count()).select_from(stmt.subquery())
    )
    total_items = count_items.scalar() or 0
    total_pages = math.ceil(total_items / per_page)

    if total_items == 0:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No movies found."
        )
    if page > total_pages:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No movies found."
        )

    if params.sort.startswith("-"):
        stmt = stmt.order_by(getattr(MovieModel, params.sort[1:]).desc())
    else:
        stmt = stmt.order_by(getattr(MovieModel, params.sort).asc())

    start_item = per_page * page - per_page
    result = await db.execute(
        stmt.order_by(MovieModel.id.asc()).offset(start_item).limit(per_page)
    )
    movies = result.scalars().all()

    movie_list = [
        MovieListItemSchema.model_validate(movie)
        for movie in movies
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

    return MovieListResponseSchema(
        movies=movie_list,
        prev_page=prev_page,
        next_page=next_page,
        total_items=total_items,
        total_pages=total_pages,
    )
