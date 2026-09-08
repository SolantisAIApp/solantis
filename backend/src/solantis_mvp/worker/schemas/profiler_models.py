from pydantic import BaseModel, Field

# semantic source handle generation — LLM structured output


class SourceSemanticHandle(BaseModel):
    """Semantic name and description for one source dataset."""

    original_handle: str = Field(
        description='The exact source_handle from the <source_handle> tag.'
    )
    semantic_handle: str = Field(
        description=(
            'A unique snake_case identifier (at most 4 words) that '
            'describes the real-world content of the source, e.g. '
            'customer_orders, employee_payroll.'
        )
    )
    description: str = Field(
        description=(
            'One sentence describing what the source contains, e.g. '
            '"Customer order records with order dates, amounts, and '
            'product IDs."'
        )
    )


class SourceSemanticHandles(BaseModel):
    """Semantic names and descriptions for all source datasets."""

    sources: list[SourceSemanticHandle]
