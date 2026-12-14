import aiofiles
import asyncio
import json

from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from config import get_settings
from database import (
    MovieModel,
    GenreModel,
    Base,
    StarModel,
    DirectorModel,
    CertificationModel,
    get_db_contextmanager,
)

settings = get_settings()
PATH_TO_MOVIE_DATA = str(
    settings.BASE_DIR / "database" / "seed_data" / "movies.json"
)


async def is_db_populated(db_session: AsyncSession) -> bool:
    result = await db_session.execute(select(MovieModel).limit(1))
    first_movie = result.scalar_one_or_none()
    return first_movie is not None


def list_data_to_update(
    data: list[str],
    cache: dict[str, Base],
    model: type[Base]
) -> list[Base]:
    data_to_update = []

    for name in data:
        if name not in cache:
            cache[name] = model(name=name)
        data_to_update.append(cache[name])

    return data_to_update


async def main() -> None:
    relations = {
        ("genres", GenreModel): {},
        ("directors", DirectorModel): {},
        ("stars", StarModel): {},
    }
    certification_cache = {}

    async with get_db_contextmanager() as db_session:

        if not await is_db_populated(db_session):
            async with aiofiles.open(
                PATH_TO_MOVIE_DATA, mode="r", encoding="utf-8"
            ) as file:
                content = await file.read()
                data = json.loads(content)
                for movie in data:
                    for (field, model), cache in relations.items():
                        data_to_update = list_data_to_update(
                            movie[field],
                            cache,
                            model
                        )
                        movie[field] = data_to_update

                    certification_name = movie["certification"]
                    if certification_name not in certification_cache:
                        certification_cache[certification_name] = (
                            CertificationModel(name=certification_name)
                        )
                    movie["certification"] = certification_cache[
                        certification_name
                    ]
                    movie["price"] = Decimal(movie["price"])

                    db_movie = MovieModel(**movie)
                    db_session.add(db_movie)
                await db_session.commit()
        else:
            print("Database is already populated. Skipping seeding.")


if __name__ == "__main__":
    asyncio.run(main())
