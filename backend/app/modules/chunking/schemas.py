from pydantic import BaseModel, ConfigDict, Field


class ChunkDraft(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=True)

    chunk_type: str = Field(min_length=1, max_length=120)
    section: str = Field(min_length=1, max_length=120)
    content: str = Field(min_length=1)
    content_hash: str = Field(pattern=r"^[0-9a-f]{64}$")
    page_number: int = Field(ge=1)
    end_page_number: int | None = Field(default=None, ge=1)
    chunk_index: int = Field(ge=0)
    metadata: dict[str, str | int | float | bool] = Field(default_factory=dict)

