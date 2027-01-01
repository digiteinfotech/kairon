"""`import polars as pl` for Monty scripts: real polars on the host, in-memory data only, no file or network I/O.

Polars objects reach the script wrapped in a `ClassInstance` that exposes only the methods listed below. Nothing
that reads, writes, scans, serializes to a file, converts to another library or runs a script callback is listed,
and the module exposes no `read_*` / `scan_*` function, so a script cannot reach the host file system or network
through it. Add a name to an allowlist only after checking that it takes plain data and touches nothing outside memory.

Monty cannot dispatch operators on host objects: write `pl.col("a").gt(1)`, not `pl.col("a") > 1`
(likewise add, sub, mul, truediv, and_, or_, not_), and use `df.height` instead of `len(df)`.
"""
import os

import polars as pl
import pydantic_monty as monty

MAX_ROWS = int(os.environ.get("SCRIPT_MAX_DF_ROWS", 1_000_000))
# ponytail: polars work is not interruptible from the host (a cross join of two big frames can eat memory);
# SCRIPT_MAX_DF_ROWS only caps what a script can put in. Add per-op limits if that ever matters.

_COMPARE = {"gt", "lt", "ge", "le", "eq", "ne", "eq_missing", "ne_missing", "is_between", "is_in"}
_MATH = {"add", "sub", "mul", "truediv", "floordiv", "mod", "pow", "and_", "or_", "xor", "not_", "abs", "round",
         "floor", "ceil", "sqrt", "clip", "sign"}
_COLUMN = {"alias", "cast", "sum", "mean", "min", "max", "median", "std", "var", "count", "len", "n_unique",
           "null_count", "first", "last", "unique", "sort", "reverse", "head", "tail", "slice", "filter", "is_null",
           "is_not_null", "is_nan", "fill_null", "fill_nan", "drop_nulls", "shift", "cum_sum", "cum_max", "cum_min",
           "cum_count", "rank", "explode", "is_duplicated", "is_unique", "arg_sort", "arg_max", "arg_min", "any",
           "all", "forward_fill", "backward_fill", "product", "quantile", "mode", "top_k", "bottom_k", "item",
           "is_empty", "equals", "value_counts", "over", "implode", "flatten", "sample", "shuffle",
           "approx_n_unique", "diff", "pct_change", "round_sig_figs", "log", "log10", "exp"}
_EXPR = frozenset(_COLUMN | _COMPARE | _MATH | {"when", "then", "otherwise", "is_first_distinct",
                                                 "is_last_distinct", "repeat_by"})
_SERIES = frozenset(_COLUMN | _COMPARE | _MATH | {"to_list", "to_frame", "rename", "is_sorted"})
_DATAFRAME = frozenset({
    "select", "filter", "with_columns", "with_row_index", "sort", "join", "unique", "head", "tail", "limit",
    "slice", "drop", "drop_nulls", "fill_null", "fill_nan", "rename", "reverse", "group_by", "rows", "to_dicts",
    "to_dict", "get_column", "get_columns", "row", "item", "is_empty", "null_count", "n_unique", "describe",
    "clone", "unpivot", "pivot", "explode", "unnest", "cast", "equals", "hstack", "vstack", "top_k", "bottom_k",
    "sample", "shuffle", "sum", "mean", "min", "max", "median", "std", "var", "quantile", "is_duplicated",
    "is_unique", "to_series", "partition_by", "transpose", "drop_in_place", "insert_column", "replace_column",
    "with_columns_seq", "select_seq", "count", "max_horizontal", "min_horizontal", "sum_horizontal",
    "mean_horizontal", "fold"} - {"fold"})  # fold takes a callback, which a script cannot pass anyway
_GROUPBY = frozenset({"agg", "len", "head", "tail", "first", "last", "sum", "mean", "min", "max", "count",
                      "n_unique", "median", "all", "map_groups"} - {"map_groups"})
_WHEN = frozenset({"then", "when", "otherwise"})
_STR = frozenset({"contains", "starts_with", "ends_with", "to_lowercase", "to_uppercase", "to_titlecase",
                  "strip_chars", "strip_chars_start", "strip_chars_end", "strip_prefix", "strip_suffix", "replace",
                  "replace_all", "slice", "head", "tail", "len_chars", "len_bytes", "split", "extract",
                  "extract_all", "count_matches", "to_datetime", "to_date", "to_time", "to_integer", "to_decimal",
                  "zfill", "pad_start", "pad_end", "reverse", "find", "contains_any", "replace_many", "join",
                  "concat", "json_decode"})
_DT = frozenset({"year", "month", "day", "hour", "minute", "second", "millisecond", "microsecond", "weekday",
                 "week", "quarter", "ordinal_day", "strftime", "to_string", "date", "time", "timestamp", "epoch",
                 "offset_by", "truncate", "round", "total_days", "total_hours", "total_minutes", "total_seconds",
                 "total_milliseconds", "replace_time_zone", "convert_time_zone", "month_start", "month_end",
                 "days_in_month", "is_leap_year", "combine"})

_LAZY = {pl.DataFrame: frozenset({"columns", "height", "width", "shape"}),
         pl.Series: frozenset({"name", "str", "dt"}),
         pl.Expr: frozenset({"str", "dt"})}


def _policy(value):
    """(allowed methods, lazy attrs) for a polars object, or None when it must not cross."""
    kind = type(value)
    if kind is pl.DataFrame:
        return _DATAFRAME, _LAZY[kind]
    if kind is pl.Series:
        return _SERIES, _LAZY[kind]
    if kind is pl.Expr:
        return _EXPR, _LAZY[kind]
    name = kind.__name__
    if name == "GroupBy":
        return _GROUPBY, frozenset()
    if name in ("When", "Then", "ChainedWhen", "ChainedThen"):
        return _WHEN, frozenset()
    if name.endswith("StringNameSpace"):
        return _STR, frozenset()
    if name.endswith("DateTimeNameSpace"):
        return _DT, frozenset()
    return None


def wrap(value):
    """Make a polars result safe for the script: wrapped objects, plain containers, scalars as they are.

    Rechecked here, not just at DataFrame()/Series() construction: every method result (join, concat,
    vstack, explode, unnest, pivot, repeat_by's materialised column, ...) crosses through this function,
    so a result that grew past the cap through an allowed op is caught the same way as an oversized input.
    """
    if isinstance(value, (list, tuple)):
        return [wrap(v) for v in value]
    if isinstance(value, dict):
        return {k: wrap(v) for k, v in value.items()}
    if isinstance(value, pl.DataFrame) and value.height > MAX_ROWS:
        raise ValueError(f"DataFrame is limited to {MAX_ROWS} rows in callback scripts")
    if isinstance(value, pl.Series) and len(value) > MAX_ROWS:
        raise ValueError(f"Series is limited to {MAX_ROWS} rows in callback scripts")
    policy = _policy(value)
    if policy is None:
        return value
    return _Guarded(value, allowed_methods=policy[0], lazy_attrs=policy[1])


class _Guarded(monty.ClassInstance):
    def convert_value(self, name, value):
        return wrap(value)

    def call_method(self, name, args, kwargs):
        # join (esp. how="cross") can allocate its full result before wrap() ever sees it, so this is
        # checked before the real call runs, not just after: a row-count recheck on the result alone is
        # too late for a single allocation already big enough to hurt the host process.
        if name == "join" and isinstance(self.value, pl.DataFrame):
            other = kwargs.get("other", args[0] if args else None)
            other_height = getattr(other, "height", None)
            if other_height is not None and self.value.height * other_height > MAX_ROWS:
                raise ValueError(f"Join result is limited to {MAX_ROWS} rows in callback scripts")
        return super().call_method(name, args, kwargs)


def _rows(data):
    if data is None:
        return 0
    if isinstance(data, dict):
        return max((len(v) for v in data.values() if isinstance(v, (list, tuple))), default=0)
    if isinstance(data, (list, tuple)):
        return len(data)
    raise TypeError("data must be a list, a dict of lists or None")


def _data_frame(data=None, schema=None, **kwargs):
    if _rows(data) > MAX_ROWS:
        raise ValueError(f"DataFrame is limited to {MAX_ROWS} rows in callback scripts")
    return wrap(pl.DataFrame(data, schema=schema, **kwargs))


def _series(name=None, values=None, dtype=None):
    if name is not None and not isinstance(name, str):  # pl.Series([1, 2]) form
        name, values = "", name
    if _rows(values) > MAX_ROWS:
        raise ValueError(f"Series is limited to {MAX_ROWS} rows in callback scripts")
    return wrap(pl.Series(name or "", values, dtype=dtype))


def _concat(items, how="vertical", **kwargs):
    if how not in ("vertical", "vertical_relaxed", "horizontal", "diagonal", "diagonal_relaxed"):
        raise ValueError(f"concat how={how!r} is not supported")
    items = list(items)
    # horizontal keeps the longest input's row count (already capped); the others sum row counts,
    # so that sum is checked before pl.concat allocates the combined frame.
    if how != "horizontal":
        total = sum(getattr(item, "height", len(item) if isinstance(item, pl.Series) else 0) for item in items)
        if total > MAX_ROWS:
            raise ValueError(f"concat result is limited to {MAX_ROWS} rows in callback scripts")
    return wrap(pl.concat(items, how=how, **kwargs))


def _int_range(start, end=None, step=1, **kwargs):
    low, high = (0, start) if end is None else (start, end)
    # Expressions are refused: their size is unknown until polars has already allocated it.
    if not all(isinstance(v, int) for v in (low, high, step)) or not step or len(range(low, high, step)) > MAX_ROWS:
        raise ValueError(f"int_range needs integer bounds covering at most {MAX_ROWS} rows")
    return wrap(pl.int_range(low, high, step, **kwargs))


def _repeat(value, n, **kwargs):
    if not isinstance(n, int) or n > MAX_ROWS:
        raise ValueError(f"repeat needs an integer count of at most {MAX_ROWS}")
    return wrap(pl.repeat(value, n, **kwargs))


def _function(name):
    fn = getattr(pl, name)
    return lambda *args, **kwargs: wrap(fn(*args, **kwargs))


# Expression builders and aggregations. No readers, writers, scanners or callback-taking functions.
_FUNCTIONS = ("col", "lit", "when", "all", "any", "len", "sum", "mean", "min", "max", "median", "count", "first",
              "last", "n_unique", "coalesce", "concat_str", "concat_list", "struct", "max_horizontal",
              "min_horizontal", "sum_horizontal", "all_horizontal", "any_horizontal", "int_range", "repeat", "format")
_DTYPES = ("Int8", "Int16", "Int32", "Int64", "UInt8", "UInt16", "UInt32", "UInt64", "Float32", "Float64",
           "Boolean", "String", "Utf8", "Date", "Datetime", "Duration", "Time", "List", "Object")


def module():
    """The `polars` ExternalModule contents: one fresh dict per run."""
    items = {"DataFrame": _data_frame, "Series": _series, "concat": _concat}
    items.update({n: _function(n) for n in _FUNCTIONS})
    items.update({"int_range": _int_range, "repeat": _repeat})
    items.update({n: monty.ClassType(getattr(pl, n)) for n in _DTYPES if hasattr(pl, n)})
    return items
