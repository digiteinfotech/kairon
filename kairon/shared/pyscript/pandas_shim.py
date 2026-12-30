"""`import pandas as pd` and `import bs4` for Monty scripts. The DataFrame is a real polars DataFrame on the host.

pd.DataFrame / pd.Series are sandbox-side classes. Polars (the in-memory-only `polars_host` module scripts get as
`polars`) builds and normalizes every frame and does isin() and to_datetime(). Monty cannot call the host from
inside operators like `df["col"]` or `df[mask]`, so those work on the frame's cached rows. No file or network I/O.
Supported surface, what callback pipelines use:
  pd.DataFrame(list_of_dicts | dict_of_lists | None, columns=None), .empty, .columns, .iterrows(), df["col"],
  df[mask], df[["a", "b"]], .to_dict("records"); Series .isin() .to_list() .tolist(); pd.to_datetime(str | datetime)
  bs4.BeautifulSoup(markup, parser)(names) -> tags with .decompose(), .get_text(separator, strip)
Differences from pandas: a column mixing types (int and str) becomes strings; missing values are None, not NaN.
Not supported (Monty limits): len(df), df.col attribute access, in-place assignment, merge/groupby. Use `import polars`
for the full (named-method) polars API.
"""
from datetime import datetime

from dateutil.parser import parse as _parse_date


def _to_datetime(value):
    if isinstance(value, datetime):
        return value
    if not isinstance(value, str):
        raise TypeError("to_datetime() takes a string or datetime")
    try:
        import polars as pl
        return pl.Series("v", [value]).str.to_datetime().to_list()[0]
    except Exception:
        return _parse_date(value)


def _html_text(markup, drop, separator, strip):
    from bs4 import BeautifulSoup
    soup = BeautifulSoup(markup, "html.parser")
    for tag in soup(list(drop)):
        tag.decompose()
    return soup.get_text(separator=separator, strip=bool(strip))


HOST = {"to_datetime": _to_datetime, "html_text": _html_text}

# Runs in the sandbox, after the prelude's `_Ns`. Names start with `_` so they are not handed back as script results.
SOURCE = '''
import _pl
import html
import polars as _plm

class _Series:
    def __init__(self, values, name=None):
        self._v = values
        self.name = name

    def __getitem__(self, i):
        return self._v[i]

    def __iter__(self):
        return iter(self._v)

    def __contains__(self, item):
        return item in self._v

    def to_list(self):
        return list(self._v)

    def tolist(self):
        return list(self._v)

    def isin(self, other):
        values = other.to_list() if isinstance(other, _Series) else list(other)
        try:
            flags = _plm.Series("v", self._v).is_in(_plm.Series("v", values).implode()).fill_null(False).to_list()
        except Exception:  # polars is strict about mixed types; pandas is not
            flags = [v in values for v in self._v]
        return _Series(flags, self.name)

class _Row:
    def __init__(self, data):
        self._d = data

    def __getitem__(self, key):
        return self._d[key]

    def __contains__(self, key):
        return key in self._d

    def get(self, key, default=None):
        return self._d.get(key, default)

    def keys(self):
        return list(self._d.keys())

    def items(self):
        return list(self._d.items())

    def to_dict(self):
        return dict(self._d)

class _DataFrame:
    # Polars builds the frame and normalizes its rows (one schema, None for gaps). Monty cannot call the host from
    # inside `df[...]`, so indexing works on those cached rows and never calls polars.
    def __init__(self, data=None, columns=None, _rows=None, _columns=None):
        if _rows is None:
            if isinstance(data, _DataFrame):
                source = data._rows
            elif data is None:
                source = []
            elif isinstance(data, dict):
                source = data
            else:
                source = [r.to_dict() if isinstance(r, _Row) else r for r in data]
            frame = _plm.DataFrame(source, infer_schema_length=None)
            if columns:
                frame = frame.select(list(columns)) if len(frame.columns) > 0 else _plm.DataFrame({c: [] for c in columns})
            _rows = frame.to_dicts()
            _columns = list(frame.columns)
        self._rows = _rows
        self.columns = _columns
        self.empty = len(_rows) == 0

    def iterrows(self):
        return [(i, _Row(dict(r))) for i, r in enumerate(self._rows)]

    def __iter__(self):
        return iter(self.columns)

    def __getitem__(self, key):
        if isinstance(key, _Series):
            return _DataFrame(_rows=[r for r, keep in zip(self._rows, key._v) if keep], _columns=self.columns)
        if isinstance(key, list):
            for k in key:
                if k not in self.columns:
                    raise KeyError(k)
            return _DataFrame(_rows=[{k: r[k] for k in key} for r in self._rows], _columns=list(key))
        if key not in self.columns:
            raise KeyError(key)
        return _Series([r[key] for r in self._rows], key)

    def to_dict(self, orient="records"):
        if orient != "records":
            raise ValueError("only orient='records' is supported")
        return [dict(r) for r in self._rows]

def _to_datetime(value):
    return _pl.to_datetime(value)

_pd = _Ns({"DataFrame": _DataFrame, "Series": _Series, "to_datetime": _to_datetime})

class _Tag:
    def __init__(self, soup, name):
        self._soup = soup
        self._name = name

    def decompose(self):
        self._soup._drop.append(self._name)

class _Soup:
    def __init__(self, markup="", features=None, **kwargs):
        self._html = markup if isinstance(markup, str) else str(markup)
        self._drop = []

    def __call__(self, names=None, **kwargs):
        if names is None:
            return []
        if isinstance(names, str):
            names = [names]
        return [_Tag(self, n) for n in names]

    def get_text(self, separator="", strip=False):
        return _pl.html_text(self._html, self._drop, separator, strip)

_bs4 = _Ns({"BeautifulSoup": _Soup})
bs4 = _bs4  # analytics scripts use bs4 and html as globals, without importing them
'''
