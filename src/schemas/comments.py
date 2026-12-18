from datetime import datetime
from typing import Any, Optional, List

from pydantic import (
    BaseModel,
    field_validator,
    Field,
)


class CommentRequestSchema(BaseModel):
    text: str = Field(..., min_length=1, max_length=1500)

    @field_validator("text", mode="before")
    @classmethod
    def validate_text(cls, value: Any) -> Any:
        if not isinstance(value, str):
            return value
        if not (normalized_text := value.strip()):
            raise ValueError("The text field cannot be empty")
        return normalized_text


class CommentResponseSchema(CommentRequestSchema):
    id: int
    created_at: datetime
    user_id: int
    movie_id: int
    parent_id: Optional[int] = None

    model_config = {
        "from_attributes": True
    }


class CommentListItemSchema(CommentResponseSchema):
    total_replies: int


class CommentListResponseSchema(BaseModel):
    comments: List[CommentListItemSchema]
    prev_page: Optional[str]
    next_page: Optional[str]
    total_pages: int
    total_items: int

    model_config = {
        "from_attributes": True
    }
