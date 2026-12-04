# SPDX-FileCopyrightText: Copyright (c) 2026, NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0

"""
Helpers for moving data between pyarrow objects and the HeavyDB
thrift wire format.

Used by :meth:`heavydb.connection.Connection.select_ipc_arrow`,
:meth:`heavydb.connection.Connection.query`,
:meth:`heavydb.connection.Connection.query_geo`,
:meth:`heavydb.connection.Connection.load_table_arrow` and
:meth:`heavydb.connection.Connection.load_geodataframe`.
"""


def _require_pyarrow():
    try:
        import pyarrow
    except ImportError as e:
        raise ImportError(
            "The 'pyarrow' package is required for arrow-based data "
            "transfer. Install it with `pip install pyarrow`."
        ) from e
    return pyarrow


def as_arrow_table(data):
    """Coerce ``data`` into a ``pyarrow.Table``.

    Accepts a ``pyarrow.Table``, a ``pyarrow.RecordBatch``, an iterable
    of ``pyarrow.RecordBatch`` (e.g. a ``RecordBatchReader``), or a
    pandas ``DataFrame``.
    """
    pa = _require_pyarrow()

    if isinstance(data, pa.Table):
        return data
    if isinstance(data, pa.RecordBatch):
        return pa.Table.from_batches([data])
    if isinstance(data, pa.RecordBatchReader) or (
        not isinstance(data, (str, bytes))
        and hasattr(data, "__iter__")
    ):
        try:
            batches = list(data)
        except TypeError:
            batches = None
        if batches and all(isinstance(b, pa.RecordBatch) for b in batches):
            return pa.Table.from_batches(batches)
    # pandas DataFrame (checked late so pandas is not a hard dep here)
    try:
        import pandas as pd
    except ImportError:
        pd = None
    if pd is not None and isinstance(data, pd.DataFrame):
        return pa.Table.from_pandas(data, preserve_index=False)
    raise TypeError(
        "Expected a pyarrow.Table, pyarrow.RecordBatch, iterable of "
        "pyarrow.RecordBatch or pandas.DataFrame, got "
        "{}".format(type(data))
    )


def table_to_ipc_stream(data):
    """Serialize ``data`` to a single-record-batch Arrow IPC stream.

    The HeavyDB server parses the payload with
    ``arrow::ipc::RecordBatchStreamReader`` and requires *exactly one*
    record batch (see ``loadArrowStream`` in DBHandler.cpp), so chunks
    are combined before serialization.

    Parameters
    ----------
    data : pyarrow.Table, pyarrow.RecordBatch, iterable of RecordBatch,
           or pandas.DataFrame

    Returns
    -------
    bytes
        The serialized IPC stream.
    """
    pa = _require_pyarrow()
    table = as_arrow_table(data)
    table = table.combine_chunks()
    batch = table.to_batches(max_chunksize=None)
    if len(batch) != 1:
        # An empty table yields zero batches; write it as-is and let
        # the server report the error, matching server-side semantics.
        batches = table.to_batches()
    else:
        batches = batch

    sink = pa.BufferOutputStream()
    with pa.ipc.new_stream(sink, table.schema) as writer:
        for b in batches:
            writer.write_batch(b)
    return sink.getvalue().to_pybytes()


def ipc_stream_to_table(buf):
    """Parse an Arrow IPC stream (as returned in ``TDataFrame.df_buffer``
    for WIRE transport) into a ``pyarrow.Table``.

    The server writes schema (+ optional dictionaries) followed by the
    serialized record batch with no end-of-stream marker, which
    ``pyarrow.ipc.open_stream`` tolerates.
    """
    pa = _require_pyarrow()
    if isinstance(buf, str):
        buf = buf.encode("latin1")
    if not buf:
        raise ValueError(
            "Server returned an empty arrow buffer. This usually means "
            "the query produced no arrow-convertible result."
        )
    reader = pa.ipc.open_stream(pa.py_buffer(buf))
    return reader.read_all()
