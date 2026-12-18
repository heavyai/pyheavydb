"""Offline unit tests for heavydb._parsers.

Covers thrift-rowset → python value extraction (timestamp/date/time
formatting, null handling, array columns) and the
description/details/bind-params helpers. No server required.
"""
import datetime

import pytest

import heavydb.common.ttypes as C
import heavydb.thrift.ttypes as T
from heavydb._parsers import (
    ColumnDetails, Description, _bind_parameters, _extract_col_vals,
    _extract_column_details, _extract_description, _format_result_date,
    _format_result_time, _format_result_timestamp,
)

EPOCH = datetime.datetime(1970, 1, 1)


def _desc(type_name, *, precision=0, nullable=True, is_array=False,
          encoding="NONE"):
    return T.TColumnType(
        col_name="c",
        col_type=C.TTypeInfo(
            type=C.TDatumType._NAMES_TO_VALUES[type_name],
            nullable=nullable,
            is_array=is_array,
            encoding=C.TEncodingType._NAMES_TO_VALUES[encoding],
            precision=precision,
            scale=0,
            comp_param=0,
            size=0,
        ),
    )


def _col(vals, slot, nulls=None):
    """Build a TColumn for scalar data."""
    n = len(vals) if vals is not None else 0
    return T.TColumn(
        data=T.TColumnData(**{slot: vals}),
        nulls=nulls if nulls is not None else [False] * n,
    )


class TestFormatTimestamp:
    @pytest.mark.parametrize("precision,raw,expect", [
        (0, 0, EPOCH),
        (0, 1, EPOCH + datetime.timedelta(seconds=1)),
        (3, 1500, EPOCH + datetime.timedelta(milliseconds=1500)),
        (6, 1500, EPOCH + datetime.timedelta(microseconds=1500)),
        (0, -1, EPOCH - datetime.timedelta(seconds=1)),
    ])
    def test_precisions(self, precision, raw, expect):
        d = _desc("TIMESTAMP", precision=precision)
        assert _format_result_timestamp(d, [raw]) == [expect]

    def test_none_passthrough(self):
        d = _desc("TIMESTAMP", precision=0)
        out = _format_result_timestamp(d, [None, 10])
        assert out[0] is None
        assert out[1] == EPOCH + datetime.timedelta(seconds=10)

    def test_bad_precision(self):
        d = _desc("TIMESTAMP", precision=4)
        with pytest.raises(TypeError):
            _format_result_timestamp(d, [0])


class TestFormatDate:
    def test_epoch(self):
        assert _format_result_date([0]) == [datetime.date(1970, 1, 1)]

    def test_day(self):
        assert _format_result_date([86400]) == \
            [datetime.date(1970, 1, 2)]

    def test_negative(self):
        # -1 s is 1969-12-31, not 1970-01-01 (epoch+timedelta, floored)
        assert _format_result_date([-1]) == [datetime.date(1969, 12, 31)]
        assert _format_result_date([-86400]) == \
            [datetime.date(1969, 12, 31)]
        assert _format_result_date([-86401]) == \
            [datetime.date(1969, 12, 30)]

    def test_nulls(self):
        out = _format_result_date([None, 86400])
        assert out[0] is None
        assert out[1] == datetime.date(1970, 1, 2)


class TestFormatTime:
    @pytest.mark.parametrize("raw,expect", [
        (0, datetime.time(0, 0, 0)),
        (3723, datetime.time(1, 2, 3)),
        (86399, datetime.time(23, 59, 59)),
    ])
    def test_values(self, raw, expect):
        assert _format_result_time([raw]) == [expect]

    def test_nulls(self):
        out = _format_result_time([None, 3600])
        assert out[0] is None
        assert out[1] == datetime.time(1, 0, 0)


class TestExtractColVals:
    def test_int(self):
        d = _desc("INT")
        c = _col([1, 2, 3], "int_col")
        assert _extract_col_vals(d, c) == [1, 2, 3]

    def test_int_nulls(self):
        d = _desc("INT")
        c = _col([1, -2147483648, 3], "int_col", [False, True, False])
        assert _extract_col_vals(d, c) == [1, None, 3]

    def test_real(self):
        d = _desc("DOUBLE")
        c = _col([1.5, 2.5], "real_col")
        assert _extract_col_vals(d, c) == [1.5, 2.5]

    def test_str(self):
        d = _desc("STR")
        c = _col(["a", "", "c"], "str_col")
        assert _extract_col_vals(d, c) == ["a", "", "c"]

    def test_geo_types_are_str(self):
        for t in ("POINT", "POLYGON", "GEOMETRY"):
            d = _desc(t)
            c = _col(["POINT(0 0)"], "str_col")
            assert _extract_col_vals(d, c) == ["POINT(0 0)"]

    def test_timestamp_scalar(self):
        d = _desc("TIMESTAMP", precision=0)
        c = _col([0, 60], "int_col")
        assert _extract_col_vals(d, c) == [
            EPOCH, EPOCH + datetime.timedelta(minutes=1)]

    def test_timestamp_nulls(self):
        d = _desc("TIMESTAMP", precision=0)
        c = _col([0, 60], "int_col", [True, False])
        assert _extract_col_vals(d, c) == \
            [None, EPOCH + datetime.timedelta(minutes=1)]

    def test_array_int(self):
        d = _desc("INT", is_array=True)
        arr = [T.TColumn(data=T.TColumnData(int_col=[1, 2])),
               T.TColumn(data=T.TColumnData(int_col=[3]))]
        c = T.TColumn(data=T.TColumnData(arr_col=arr),
                      nulls=[False, False])
        assert _extract_col_vals(d, c) == [[1, 2], [3]]

    def test_array_null_element(self):
        d = _desc("INT", is_array=True)
        arr = [T.TColumn(data=T.TColumnData(int_col=[1])),
               T.TColumn(data=T.TColumnData(int_col=[2]))]
        c = T.TColumn(data=T.TColumnData(arr_col=arr),
                      nulls=[False, True])
        assert _extract_col_vals(d, c) == [[1], None]

    def test_array_str(self):
        d = _desc("STR", is_array=True)
        arr = [T.TColumn(data=T.TColumnData(str_col=["a", "b"]))]
        c = T.TColumn(data=T.TColumnData(arr_col=arr), nulls=[False])
        assert _extract_col_vals(d, c) == [["a", "b"]]


class TestDescriptions:
    def _row_desc(self):
        return [
            T.TColumnType(col_name="a", col_type=C.TTypeInfo(
                type=C.TDatumType.INT, nullable=True)),
            T.TColumnType(col_name="b", col_type=C.TTypeInfo(
                type=C.TDatumType.STR, nullable=False)),
        ]

    def test_extract_description(self):
        out = _extract_description(self._row_desc())
        assert out == [
            Description("a", C.TDatumType.INT, None, None, None, None,
                        True),
            Description("b", C.TDatumType.STR, None, None, None, None,
                        False),
        ]

    def test_extract_column_details(self):
        rd = [
            T.TColumnType(col_name="a", col_type=C.TTypeInfo(
                type=C.TDatumType.INT, nullable=True, precision=0,
                scale=0, comp_param=0,
                encoding=C.TEncodingType.NONE, is_array=False)),
            T.TColumnType(col_name="g", col_type=C.TTypeInfo(
                type=C.TDatumType.POINT, nullable=False, precision=0,
                scale=0, comp_param=32,
                encoding=C.TEncodingType.GEOINT, is_array=False)),
        ]
        out = _extract_column_details(rd)
        assert out == [
            ColumnDetails("a", "INT", True, 0, 0, 0, "NONE", False),
            ColumnDetails("g", "POINT", False, 0, 0, 32, "GEOINT",
                          False),
        ]


class TestBindParameters:
    def test_basic_int(self):
        out = str(_bind_parameters(
            "SELECT * FROM t WHERE a = :a", {"a": 5}))
        assert out == "SELECT * FROM t WHERE a = 5"

    def test_string_quoted(self):
        out = str(_bind_parameters(
            "SELECT * FROM t WHERE s = :s", {"s": "x'y"}))
        assert out == "SELECT * FROM t WHERE s = 'x''y'"

    def test_multiple(self):
        out = str(_bind_parameters(
            "SELECT * FROM t WHERE a=:a AND b=:b", {"a": 1, "b": "z"}))
        assert out == "SELECT * FROM t WHERE a=1 AND b='z'"

    def test_none(self):
        out = str(_bind_parameters(
            "SELECT * FROM t WHERE a IS :a", {"a": None}))
        assert "NULL" in out
