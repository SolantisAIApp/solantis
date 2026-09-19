"""What a web_lookup step declares: which web source to read and how."""

from typing import Literal, Optional

from pydantic import BaseModel, Field

# how a web address is read; shared with the novel-step web source
WebAccessMethod = Literal['download', 'api_query', 'page']


class WebValue(BaseModel):
    """How to find the value for one target column in a fetched response.

    The description says in plain words which value to look for. When
    the response is structured, result_selector points to where the
    value sits, which is the column name in a downloaded table or the
    path to the value in a JSON response. A page of text has no fixed
    place for a value, so there the description alone is used to find
    it.
    """

    description: str = Field(
        description=(
            'The value to take from the source, described in one line. '
            'Every access method needs it. When access_method is page, '
            'it is the instruction used to find the value in the page '
            'text. For download and api_query, it documents what '
            'result_selector points to.'
        )
    )
    result_selector: Optional[str] = Field(
        default=None,
        description=(
            'Where the value sits in a structured response. For '
            'download it is the column name in the fetched table, for '
            "example 'population'. For api_query it is a path into the "
            "json, for example 'result[0].postcode'. Leave it empty when "
            'access_method is page, since here the value is then read '
            'from the page text using the description instead.'
        ),
    )


class WebLookupParams(BaseModel):
    """A step that reads missing values from the public web.

    Use it when the values are published on a page or API that can be
    named up front. Rows that need the same lookup are fetched once
    together, so prefer a source that covers many entities per fetch
    over one that has to be queried per row.

    The access method says what kind of response a source returns and
    how values are read from it. There are three. With download, a URL
    returns a whole file such as a csv table, and values are read from
    its columns. With api_query, a URL built for each lookup returns
    json, and values are read from a path in it. With page, a URL
    returns a web page as plain text, and values are read from that
    text.

    Download example: the target has missing values in population and
    a region column. A published csv at 'https://example.org/regions.csv'
    lists the population of every region. The step sets access_method
    to 'download', urls to ['https://example.org/regions.csv'],
    query_key_columns to ['region'], and values to {'population':
    {'description': 'the population of the region', 'result_selector':
    'population'}}.

    Api_query example: the target has missing values in postcode and
    an address_line column. postcodes.io answers a query for an address
    with json that contains its postcode. The step sets access_method
    to 'api_query', url_template to
    'https://api.postcodes.io/postcodes?q={address_line}',
    query_key_columns to ['address_line'], and values to {'postcode':
    {'description': 'the postcode of the address', 'result_selector':
    'result[0].postcode'}}.

    Page example: the target has missing values in founded_year and a
    company_name column. Each company in the target has an encyclopedia
    article whose text states when it was founded. The step sets
    access_method to 'page', url_template to
    'https://en.wikipedia.org/wiki/{company_name}', query_key_columns
    to ['company_name'], and values to {'founded_year': {'description':
    'the year the company was founded'}}.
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
            'The target columns whose values identify what to look up '
            'in a source to fill the missing values of a target column. '
            'They define the mapping through which values retrieved '
            'from a web source reach the target rows. One lookup happens '
            'per distinct combination of their values. For example, an '
            'isin column identifies the stock whose missing currency is '
            'looked up. Use several columns when one alone does not '
            'identify the value: a city column together with a year '
            'column identify the city and year whose missing average '
            'rent is looked up.'
        ),
    )
    values: dict[str, WebValue] = Field(
        min_length=1,
        description=(
            'Maps each target column this step fills to how its value is '
            'found in a fetched response. There is one entry for each '
            'target column. '
            "Use the column names exactly as they appear in the step's "
            'target_columns. For example, one company page may hold the '
            "values for two of the step's target columns, the founding "
            'year and the headquarters city. Their entries are then '
            "{'founded_year': {'description': 'the year the company was "
            "founded'}, 'hq_city': {'description': 'the city of the "
            "headquarters'}}, and the page is fetched once for both."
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
