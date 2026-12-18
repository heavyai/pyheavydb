"""Offline unit tests for heavydb.cursor.

Uses fake connection objects with mocked thrift clients — no server.
Covers execute plumbing, result-set transposition, fetch semantics,
and executemany's per-row execution.
"""
import datetime
from unittest.mock import MagicMock

import pytest

import heavydb.common.ttypes as C
import heavydb.thrift.ttypes as T
from heavydb.cursor import Cursor, make_row_results_set
from heavydb.exceptions import ProgrammingError


def _typeinfo(type_name, precision=0):
    return C.TTypeInfo(
        type=C.TDatumType._NAMES_TO_VALUES[type_name],
        precision=precision)


def _desc(name, type_name, precision=0):
    return T.TColumnType(col_name=name,
                         col_type=_typeinfo(type_name, precision))


def _col(vals, slot, nulls=None):
    n = len(vals) if vals is not None else 0
    return T.TColumn(
        data=T.TColumnData(**{slot: vals}),
        nulls=nulls if nulls is not None else [False] * n,
    )


def _result(columns):
    """columns: list of (name, type, slot, vals, nulls|None)"""
    row_desc, cols = [], []
    for name, typ, slot, vals, nulls in columns:
        row_desc.append(_desc(name, typ))
        cols.append(_col(vals, slot, nulls))
    return T.TQueryResult(
        row_set=T.TRowSet(row_desc=row_desc, columns=cols,
                          is_columnar=True),
        success=True,
    )


def _conn(result=None, exc=None):
    con = MagicMock()
    con._session = "sess"
    if exc is not None:
        con._client.sql_execute.side_effect = exc
    else:
        con._client.sql_execute.return_value = result
    return con


class TestExecute:
    def test_returns_self(self):
        con = _conn(result=_result([]))
        c = Cursor(con)
        assert c.execute("SELECT 1") is c

    def test_thrift_call_shape(self):
        con = _conn(result=_result([]))
        c = Cursor(con)
        c.execute("SELECT 1")
        con._client.sql_execute.assert_called_once_with(
            "sess", "SELECT 1", column_format=True, nonce=None,
            first_n=-1, at_most_n=-1)

    def test_strips_operation(self):
        con = _conn(result=_result([]))
        Cursor(con).execute("  SELECT 1  \n")
        assert con._client.sql_execute.call_args[0][1] == "SELECT 1"

    def test_parameters_bound(self):
        con = _conn(result=_result([]))
        Cursor(con).execute("SELECT * FROM t WHERE a = :a",
                            parameters={"a": 7})
        assert "a = 7" in con._client.sql_execute.call_args[0][1]

    def test_description_populated(self):
        res = _result([("a", "INT", "int_col", [1], None),
                       ("s", "STR", "str_col", ["x"], None)])
        c = Cursor(_conn(result=res)).execute("SELECT a, s FROM t")
        desc = c.description
        assert [d.name for d in desc] == ["a", "s"]
        assert desc[0].type_code == C.TDatumType.INT
        assert desc[1].type_code == C.TDatumType.STR

    def test_rowcount(self):
        res = _result([("a", "INT", "int_col", [1, 2, 3], None)])
        c = Cursor(_conn(result=res)).execute("SELECT a FROM t")
        assert c.rowcount == 3

    def test_rowcount_empty(self):
        res = _result([("a", "INT", "int_col", [], None)])
        c = Cursor(_conn(result=res)).execute("SELECT a FROM t")
        assert c.rowcount == 0

    def test_rowcount_no_columns(self):
        res = T.TQueryResult(
            row_set=T.TRowSet(row_desc=[], columns=[],
                              is_columnar=True),
            success=True)
        c = Cursor(_conn(result=res)).execute("DROP TABLE t")
        assert c.rowcount == -1

    def test_db_exception_translated(self):
        exc = T.TDBException(error_msg="SQL Error: syntax")
        c = Cursor(_conn(exc=exc))
        with pytest.raises(ProgrammingError):
            c.execute("BAD SQL")


class TestResultSet:
    def test_rows_transposed(self):
        res = _result([("a", "INT", "int_col", [1, 2], None),
                       ("s", "STR", "str_col", ["x", "y"], None)])
        c = Cursor(_conn(result=res)).execute("SELECT a, s FROM t")
        assert list(c) == [(1, "x"), (2, "y")]

    def test_nulls(self):
        res = _result([("a", "INT", "int_col", [1, 0],
                        [False, True])])
        c = Cursor(_conn(result=res)).execute("SELECT a FROM t")
        assert list(c) == [(1,), (None,)]

    def test_temporal_types(self):
        res = _result([
            ("ts", "TIMESTAMP", "int_col", [0, 86400], None),
            ("d", "DATE", "int_col", [86400, 86400], None),
            ("t", "TIME", "int_col", [3723, 3723], None),
        ])
        c = Cursor(_conn(result=res)).execute("SELECT ts, d, t FROM x")
        rows = list(c)
        assert rows[0] == (datetime.datetime(1970, 1, 1),
                           datetime.date(1970, 1, 2),
                           datetime.time(1, 2, 3))

    def test_iter_before_execute(self):
        c = Cursor(_conn(result=_result([])))
        assert list(c) == []

    def test_make_row_results_set_no_desc(self):
        res = T.TQueryResult(
            row_set=T.TRowSet(
                row_desc=[],
                columns=[T.TColumn(data=T.TColumnData(int_col=[1, 2]),
                                   nulls=[False, False])],
                is_columnar=True),
            success=True)
        rows = list(make_row_results_set(res))
        assert rows == [tuple(), tuple()]


class TestFetch:
    def _cursor(self):
        res = _result([("a", "INT", "int_col", [1, 2, 3], None)])
        return Cursor(_conn(result=res)).execute("SELECT a FROM t")

    def test_fetchone(self):
        c = self._cursor()
        assert c.fetchone() == (1,)
        assert c.fetchone() == (2,)
        assert c.fetchone() == (3,)
        assert c.fetchone() is None
        assert c.fetchone() is None  # stays None past the end

    def test_fetchall(self):
        c = self._cursor()
        assert c.fetchall() == [(1,), (2,), (3,)]
        assert c.fetchall() == []

    def test_fetchmany_default_arraysize(self):
        c = self._cursor()
        assert c.fetchmany() == [(1,)]

    def test_fetchmany_size(self):
        c = self._cursor()
        assert c.fetchmany(2) == [(1,), (2,)]
        assert c.fetchmany(5) == [(3,)]  # clamps at end
        assert c.fetchmany(1) == []

    def test_fetchmany_arraysize(self):
        c = self._cursor()
        c.arraysize = 2
        assert c.fetchmany() == [(1,), (2,)]

    def test_arraysize_validation(self):
        c = self._cursor()
        with pytest.raises(TypeError):
            c.arraysize = "x"
        c.arraysize = 10
        assert c.arraysize == 10


class TestContextManager:
    def test_enter_exit(self):
        c = Cursor(_conn(result=_result([])))
        with c as cur:
            assert cur is c
        # close is a noop but must not raise
        c.close()


class TestExecutemany:
    def test_per_row_execution(self):
        con = _conn(result=_result([]))
        c = Cursor(con)
        out = c.executemany(
            "INSERT INTO t (a, b) VALUES (:a, :b)",
            [{"a": 1, "b": "x"}, {"a": 2, "b": "y"}])
        assert out == [[], []]
        assert con._client.sql_execute.call_count == 2
        sqls = [a[0][1] for a in
                con._client.sql_execute.call_args_list]
        assert "(1, 'x')" in sqls[0]
        assert "(2, 'y')" in sqls[1]

    def test_non_dict_params_raise(self):
        con = _conn(result=_result([]))
        c = Cursor(con)
        with pytest.raises(Exception):
            c.executemany("INSERT INTO t VALUES (:a)", [(1,), (2,)])

    def test_empty_params(self):
        con = _conn(result=_result([]))
        c = Cursor(con)
        assert c.executemany("INSERT INTO t VALUES (:a)", []) == []
        assert con._client.sql_execute.call_count == 0

    def test_select_executemany(self):
        res = _result([("a", "INT", "int_col", [1], None)])
        con = _conn(result=res)
        c = Cursor(con)
        out = c.executemany("SELECT :a", [{"a": 1}, {"a": 2}])
        assert len(out) == 2
        assert con._client.sql_execute.call_count == 2
