from app.dosql import MAX_PARAMETERS, positional


def test_named_and_quoted_placeholders():
    sql, params = positional("SELECT ':a', '$.b', :a, :a -- :c", {"a": 1})
    assert sql == "SELECT ':a', '$.b', ?, ? -- :c" and params == [1, 1]


def test_parameters_over_the_limit_become_literals():
    values = list(range(MAX_PARAMETERS)) + ["O'ktam", None]
    sql, params = positional(f"SELECT {', '.join('?' * len(values))}", values)
    assert len(params) == MAX_PARAMETERS and sql.endswith("?, 'O''ktam', NULL")
