"""What a web_lookup step declares: which web source to read and how."""

from typing import Literal, Optional

from pydantic import BaseModel, Field

# how a web address is read; shared with the novel-step web source
WebAccessMethod = Literal['download', 'api_query', 'page']


class WebLookupParams(BaseModel):
    """A step that reads missing values from the public web.

    Use it when the values are published on a page or API that can be
    named up front. Rows that need the same lookup are fetched once
    together, so prefer a source that covers many entities per fetch
    over one that has to be queried per row.

    For example, a target is missing a postcode column and holds
    address_line. With access_method 'api_query', url_template
    'https://api.postcodes.io/postcodes?q={address_line}' and
    result_selector 'result[0].postcode', every distinct address is
    fetched once and its postcode fills all the rows that share it.
    """

    operator: Literal['web_lookup'] = 'web_lookup'
    access_method: WebAccessMethod = Field(
        description=(
            'How the source is read. download fetches a file and loads '
            'it as a table, for example a published csv of every region '
            'and its population. api_query fetches a URL that answers '
            'with json. page fetches a web page and reads the value out '
            'of its text, for example the founding year stated in a '
            "company's encyclopedia article. Prefer download or "
            'api_query whenever a source offers structured data, '
            'because reading text is the least precise of the three.'
        )
    )
    urls: list[str] = Field(
        default_factory=list,
        description=(
            'Fixed addresses to fetch, each one fetched in full so that '
            'everything it returns is available to every row. List one '
            'when a single file or page holds the values for every row '
            'this step fills, for example a csv of every region. List '
            'several when those values sit at a few fixed addresses, '
            'for example one file per year. Nothing is substituted per '
            'row here, which is what url_template does instead. Set '
            'either urls or url_template, never both.'
        ),
    )
    url_template: Optional[str] = Field(
        default=None,
        description=(
            'A URL with placeholders in braces, used when each entity '
            'has its own address, for example '
            "'https://api.postcodes.io/postcodes?q={address_line}'. The "
            'placeholders name query_key_columns, and one URL is built '
            'per distinct combination of their values. Write {api_key} '
            'where the API expects its key, which is replaced with the '
            'value of the variable named in api_key_env. Set either '
            'url_template or urls, never both.'
        ),
    )
    query_key_columns: list[str] = Field(
        min_length=1,
        description=(
            'The target columns whose values say what to look up. One '
            'lookup happens per distinct combination of their values, '
            'and their names are what the url_template placeholders '
            'refer to. For example, address_line holds the address '
            'whose postcode is wanted.'
        ),
    )
    value_description: str = Field(
        description=(
            'What to take from the source, in one line, for example the '
            'postcode of the address or the year a company was founded. '
            'It is the instruction used to find the value in the page '
            'text when access_method is page, and it documents the step '
            'for the other two methods. The value it describes is what '
            'fills the target column.'
        )
    )
    result_selector: Optional[str] = Field(
        default=None,
        description=(
            'Where the value sits in a structured response. For '
            'download it is the column name in the fetched table, for '
            "example 'population'. For api_query it is a path into the "
            "json, for example 'result[0].postcode' for the postcode of "
            'the first result. Leave it empty for page, where the value '
            'is read from the text instead.'
        ),
    )
    api_key_env: Optional[str] = Field(
        default=None,
        description=(
            'Prefer sources that need no key at all. When one does, '
            'give the name of the environment variable holding it, for '
            "example 'OPENCAGE_API_KEY', never the key itself, and only "
            'a name the run provides. Write {api_key} into url_template '
            'where the key belongs. When no provided key fits a source, '
            'look for another source or another strategy rather than '
            'planning a lookup that cannot run.'
        ),
    )
    max_pages: int = Field(
        default=50,
        ge=1,
        description=(
            'The most fetches this step may make. Count the distinct '
            'combinations of query_key_columns among the rows missing '
            'the value to know how many that will be, and prefer a '
            'source that answers for many entities at once when that '
            'count is large.'
        ),
    )
