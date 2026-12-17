from typing import Optional

from pydantic import BaseModel, Field

from database import ReactionEnum


class ReactionRequestSchema(BaseModel):
    reaction: ReactionEnum


class ReactionResponseSchema(BaseModel):
    reaction: Optional[ReactionEnum] = None
    message: str


class RatingRequestSchema(BaseModel):
    rating: int = Field(..., ge=1, le=10)
