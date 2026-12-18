import uuid as uuid_pkg

from datetime import datetime
from decimal import Decimal
from enum import StrEnum
from typing import Optional, List

from pydantic import BaseModel, Field, field_validator

YEAR_FIRST_FILMS = 1895


class BaseSchema(BaseModel):
    name: str = Field(..., max_length=255)

    model_config = {
        "from_attributes": True
    }


class GenreRequestSchema(BaseSchema):
    pass


class GenreResponseSchema(BaseSchema):
    id: int


class GenreItemResponseSchema(GenreResponseSchema):
    total_movies: int


class GenreListResponseSchema(BaseModel):
    genres: list[GenreItemResponseSchema]


class DirectorRequestSchema(BaseSchema):
    pass


class DirectorResponseSchema(BaseSchema):
    id: int


class DirectorListSchema(BaseModel):
    directors: list[DirectorResponseSchema]


class StarRequestSchema(BaseSchema):
    pass


class StarResponseSchema(BaseSchema):
    id: int


class StarListSchema(BaseModel):
    stars: list[StarResponseSchema]


class CertificationResponseSchema(BaseSchema):
    id: int


class MovieBaseSchema(BaseSchema):
    year: int
    time: int = Field(..., ge=1)
    imdb: float = Field(..., ge=1, le=10)
    votes: int = Field(..., ge=1)
    meta_score: Optional[float] = Field(None, ge=1, le=100)
    gross: Optional[float] = Field(None, ge=1)
    description: str
    price: Decimal = Field(..., gt=0)

    @field_validator("year")
    @classmethod
    def validate_date(cls, value: int) -> int:
        current_year = datetime.now().year
        if value is None:
            return value
        if value > current_year + 1:
            raise ValueError(
                f"The year cannot be greater"
                f" than {current_year + 1}."
            )
        if value < YEAR_FIRST_FILMS:
            raise ValueError(
                "'year' cannot be earlier than "
                "the official starting point of "
                f"commercial cinema: {YEAR_FIRST_FILMS}."
            )
        return value


class MovieCreateSchema(MovieBaseSchema):
    certification_id: int
    genres_ids: list[int] = Field(..., min_length=1)
    directors_ids: list[int] = Field(..., min_length=1)
    stars_ids: list[int] = Field(..., min_length=1)


class MovieUpdateSchema(MovieCreateSchema):
    name: Optional[str] = None
    year: Optional[int] = None
    time: Optional[int] = Field(None, ge=1)
    imdb: Optional[float] = Field(None, ge=1, le=10)
    votes: Optional[int] = Field(None, ge=1)
    description: Optional[str] = None
    price: Optional[Decimal] = Field(None, gt=0)
    certification_id: Optional[int] = None
    genres_ids: Optional[list[int]] = Field(None, min_length=1)
    directors_ids: Optional[list[int]] = Field(None, min_length=1)
    stars_ids: Optional[list[int]] = Field(None, min_length=1)


class MovieDetailSchema(MovieBaseSchema):
    id: int
    uuid: uuid_pkg.UUID
    certification: CertificationResponseSchema
    genres: list[GenreResponseSchema]
    directors: list[DirectorResponseSchema]
    stars: list[StarResponseSchema]
    avg_rating: Optional[float] = None


class MovieListItemSchema(BaseModel):
    id: int
    name: str
    year: int
    votes: int
    description: str

    model_config = {
        "from_attributes": True
    }


class MovieListResponseSchema(BaseModel):
    movies: List[MovieListItemSchema]
    prev_page: Optional[str]
    next_page: Optional[str]
    total_pages: int
    total_items: int

    model_config = {
        "from_attributes": True
    }


class SortParameter(StrEnum):
    price = "price"
    year = "year"
    votes = "votes"
    price_negative = "-price"
    year_negative = "-year"
    votes_negative = "-votes"


class MovieFilterParams(BaseModel):
    year: int | None = Field(
        None,
        ge=YEAR_FIRST_FILMS,
        description="Movie release year"
    )
    minimum_imdb_rating: float | None = Field(
        None,
        ge=0,
        le=10,
        description="Minimum IMDb rating"
    )
    sort: SortParameter = Field(
        SortParameter.votes_negative,
        description=(
            "Sort by the fields `price`, `year`, or "
            "`votes` in ASC or DESC order. Prefix "
            "the field with a <b>minus</b> sign "
            "for <b>descending</b> order"
        )
    )
    search: str | None = Field(
        None,
        description=(
            "A parameter for searching for a substring "
            "within the `name`, `description`, `stars`, "
            "and `directors` fields of the `MovieModel` model."
        )
    )
    genre_id: int | None = Field(
        None,
        gt=0,
        description="Filtering films by genre ID"
    )
