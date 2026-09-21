"""Fetch web text for the rows whose values are missing."""

import string


def template_columns(template: str, available_columns: list[str]) -> list[str]:
    """Return the columns a query or URL template fills in.

    Args:
        template: A search query or URL with `{column}` placeholders,
            e.g. "{compound_name} CAS registry number" or
            "https://restcountries.com/v3.1/name/{country}".
        available_columns: Columns of the rows the template is filled
            from.

    Returns:
        The placeholder column names in order of first use, e.g.
        ["compound_name"].

    Raises:
        ValueError: If the template has no placeholders, a placeholder
            that is not a column name, or a column that is not in
            `available_columns`.
    """
    columns: list[str] = []
    # the parser str.format uses: "{country} capital {year}" gives the
    # placeholders "country" and "year"; literal text after the last
    # placeholder comes back with placeholder None
    for _, placeholder, _, _ in string.Formatter().parse(template):
        if placeholder is None:
            continue
        # "{}" and "{0}" are positional, "{a.b}" and "{a[0]}" are
        # attribute and index access: none of them name a column
        is_positional = placeholder == '' or placeholder.isdigit()
        if is_positional or '.' in placeholder or '[' in placeholder:
            raise ValueError(
                f'placeholder {{{placeholder}}} in template {template!r} '
                'is not a column name'
            )
        if placeholder not in columns:
            columns.append(placeholder)

    if not columns:
        raise ValueError(
            f'template {template!r} must reference at least one column '
            'with a {column} placeholder'
        )

    missing_columns = [col for col in columns if col not in available_columns]
    if missing_columns:
        raise ValueError(
            f'template {template!r} references columns {missing_columns} '
            f'that are not in the rows; available: {available_columns}'
        )
    return columns
