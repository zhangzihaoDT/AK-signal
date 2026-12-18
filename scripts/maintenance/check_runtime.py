"""Exercise production imports and Parquet in memory without starting any job."""
from importlib import import_module
from io import BytesIO
import sys

import pandas as pd


def main():
    if sys.version_info[:3] != (3, 13, 5):
        raise RuntimeError(sys.version)
    for name in ("akshare", "longbridge.openapi", "plotly", "requests", "yaml",
                 "src.research.etf_watchlist_scheduler"):
        import_module(name)
    frame = pd.DataFrame({"symbol": ["510300"], "close": [1.0]})
    stream = BytesIO()
    frame.to_parquet(stream, index=False)
    stream.seek(0)
    pd.testing.assert_frame_equal(frame, pd.read_parquet(stream))
    print("Runtime imports and Parquet round trip OK")


if __name__ == "__main__":
    main()
