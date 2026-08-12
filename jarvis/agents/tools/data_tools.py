"""
Data Tools — Polars + DuckDB for the Data Agent.

Lazy-loaded: Polars (~100MB), DuckDB (~30MB) only when first called.
"""
import logging
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

_pl = None
_duckdb = None


def _ensure_polars():
    global _pl
    if _pl is None:
        try:
            import polars as pl
            _pl = pl
        except ImportError:
            raise ImportError("polars not installed. Run: pip install polars")
    return _pl


def _ensure_duckdb():
    global _duckdb
    if _duckdb is None:
        try:
            import duckdb
            _duckdb = duckdb
        except ImportError:
            raise ImportError("duckdb not installed. Run: pip install duckdb")
    return _duckdb


def _read_data(path: str):
    """Read CSV or Parquet file, detecting format by extension (case-insensitive)."""
    pl = _ensure_polars()
    lower = path.lower()
    if lower.endswith((".csv", ".tsv", ".txt")):
        return pl.read_csv(path)
    elif lower.endswith((".parquet", ".pq")):
        return pl.read_parquet(path)
    else:
        # Try CSV as default
        return pl.read_csv(path)


def load_csv(path: str, **kwargs) -> Any:
    """Load CSV into Polars DataFrame (7x less RAM than pandas)."""
    pl = _ensure_polars()
    return pl.read_csv(path, **kwargs)


def load_parquet(path: str) -> Any:
    """Load Parquet into Polars DataFrame."""
    pl = _ensure_polars()
    return pl.read_parquet(path)


def profile_data(path: str) -> dict:
    """Profile a data file: dtypes, nulls, shape, memory, sample."""
    df = _read_data(path)

    return {
        "shape": {"rows": len(df), "columns": len(df.columns)},
        "columns": [
            {
                "name": col,
                "dtype": str(df[col].dtype),
                "nulls": df[col].null_count(),
                "unique": df[col].n_unique(),
            }
            for col in df.columns
        ],
        "memory_mb": round(df.estimated_size("mb"), 2),
        "sample": df.head(5).to_dicts(),
    }


def query_sql(sql: str, **tables: Any) -> Any:
    """
    Run SQL on data using DuckDB.
    Pass DataFrames as keyword args: query_sql("SELECT * FROM df", df=my_df)
    """
    db = _ensure_duckdb()
    conn = db.connect(":memory:")
    try:
        for name, df in tables.items():
            conn.register(name, df)
        return conn.execute(sql).fetchdf()
    finally:
        conn.close()


def aggregate(path: str, group_by: list[str], metrics: dict[str, str]) -> dict:
    """
    Aggregate data: group by columns and compute metrics.
    metrics: {"column_name": "sum|mean|count|min|max"}
    """
    pl = _ensure_polars()
    df = _read_data(path)

    agg_exprs = []
    for col, func in metrics.items():
        if func == "sum":
            agg_exprs.append(pl.col(col).sum())
        elif func == "mean":
            agg_exprs.append(pl.col(col).mean())
        elif func == "count":
            agg_exprs.append(pl.col(col).count())
        elif func == "min":
            agg_exprs.append(pl.col(col).min())
        elif func == "max":
            agg_exprs.append(pl.col(col).max())

    result = df.group_by(group_by).agg(agg_exprs)
    return {
        "grouped_by": group_by,
        "metrics": metrics,
        "result": result.to_dicts(),
    }


def describe(path: str) -> dict:
    """Get descriptive statistics for a data file."""
    pl = _ensure_polars()
    df = _read_data(path)
    desc = df.describe()
    return {
        "statistics": desc.to_dicts(),
        "shape": {"rows": len(df), "columns": len(df.columns)},
    }
