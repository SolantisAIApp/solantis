"""Catalog of the operators that exist and the params each one takes."""

from typing import Annotated, Literal, Union

from pydantic import Field

from solantis_operators import (
    source_join,
    target_compute,
    target_inference,
    target_lookup,
    web_lookup,
)

OperatorName = Literal[
    'source_join',
    'web_lookup',
    'target_lookup',
    'target_compute',
    'target_inference',
]

# discriminated on `operator`, so the value of that field decides
# which params model a step is validated against
OperatorParams = Annotated[
    Union[
        source_join.Params,
        web_lookup.Params,
        target_lookup.Params,
        target_compute.Params,
        target_inference.Params,
    ],
    Field(discriminator='operator'),
]

__all__ = ['OperatorName', 'OperatorParams']
