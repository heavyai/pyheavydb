"""Offline unit tests for heavydb.dtypes and heavydb._utils.

No server required — pure type-object and conversion coverage.
"""
import datetime

import numpy as np
import pytest

from heavydb.common.ttypes import TDatumType
from heavydb.dtypes import (
    BINARY, DATETIME, NUMBER, ROWID, STRING, Binary, DataType, Date,
    DateFromTicks, Time, TimeFromTicks, Timestamp, TimestampFromTicks,
)
from heavydb._utils import (
    datetime_in_precisions, mapd_to_na, mapd_to_slot, seconds_to_time,
    time_to_seconds,
)


class TestDataType:
    def test_eq_member(self):
        assert STRING == TDatumType.STR
        assert STRING == TDatumType.POINT
        assert NUMBER == TDatumType.INT
        assert NUMBER == TDatumType.DOUBLE
        assert NUMBER == TDatumType.BOOL
        assert DATETIME == TDatumType.TIMESTAMP
        assert DATETIME == TDatumType.DATE
        assert DATETIME == TDatumType.TIME

    def test_eq_nonmember(self):
        assert STRING != TDatumType.INT
        assert NUMBER != TDatumType.STR
        assert DATETIME != TDatumType.STR
        # ROWID/BINARY match nothing in TDatumType
        assert ROWID != TDatumType.INT
        assert BINARY != TDatumType.STR

    def test_eq_unknown_value(self):
        assert STRING != "not-a-datum"

    def test_ne_consistent_with_eq(self):
        assert (STRING != TDatumType.STR) is False
        assert (STRING != TDatumType.INT) is True

    def test_hash_stable(self):
        assert hash(STRING) == hash(STRING)
        # usable in sets
        assert len({STRING, STRING}) == 1

    def test_empty_matches(self):
        dt = DataType([])
        assert dt != TDatumType.INT

    def test_groups_partition_expected(self):
        # every geo type belongs to STRING, none to NUMBER/DATETIME
        for t in ("POINT", "MULTIPOINT", "LINESTRING", "MULTILINESTRING",
                  "POLYGON", "MULTIPOLYGON", "GEOMETRY", "GEOGRAPHY"):
            v = getattr(TDatumType, t)
            assert STRING == v
            assert NUMBER != v
            assert DATETIME != v


class TestTypeAliases:
    def test_aliases(self):
        assert Binary is memoryview
        assert Date is datetime.date
        assert Time is datetime.time
        assert Timestamp is datetime.datetime

    def test_ticks(self):
        ticks = 1_700_000_000
        assert isinstance(DateFromTicks(ticks), datetime.date)
        assert isinstance(TimeFromTicks(ticks), datetime.time)
        assert isinstance(TimestampFromTicks(ticks), datetime.datetime)
        # ticks are local-time based — internal consistency check
        ts = TimestampFromTicks(ticks)
        assert DateFromTicks(ticks) == ts.date()


class TestTimeConversions:
    @pytest.mark.parametrize("seconds,expect", [
        (0, datetime.time(0, 0, 0)),
        (59, datetime.time(0, 0, 59)),
        (61, datetime.time(0, 1, 1)),
        (3599, datetime.time(0, 59, 59)),
        (3600, datetime.time(1, 0, 0)),
        (86399, datetime.time(23, 59, 59)),
    ])
    def test_seconds_to_time(self, seconds, expect):
        assert seconds_to_time(seconds) == expect

    def test_time_to_seconds_none(self):
        assert time_to_seconds(None) is None

    @pytest.mark.parametrize("t,expect", [
        (datetime.time(0, 0, 0), 0),
        (datetime.time(0, 0, 59), 59),
        (datetime.time(1, 2, 3), 3723),
        (datetime.time(23, 59, 59), 86399),
    ])
    def test_time_to_seconds(self, t, expect):
        assert time_to_seconds(t) == expect

    def test_round_trip(self):
        for s in (0, 12345, 86399):
            assert time_to_seconds(seconds_to_time(s)) == s


class TestDatetimePrecisions:
    base = datetime.datetime(1970, 1, 1)

    def test_seconds(self):
        assert datetime_in_precisions(90, 0) == self.base + \
            datetime.timedelta(seconds=90)
        assert datetime_in_precisions(-10, 0) == self.base - \
            datetime.timedelta(seconds=10)

    def test_millis(self):
        out = datetime_in_precisions(1234, 3)
        assert out == self.base + datetime.timedelta(seconds=1,
                                                     milliseconds=234)

    def test_micros(self):
        out = datetime_in_precisions(1_234_567, 6)
        assert out == self.base + datetime.timedelta(
            seconds=1, microseconds=234_567)

    def test_nanos_returns_np(self):
        out = datetime_in_precisions(1_000_000_000, 9)
        assert isinstance(out, np.datetime64)
        assert out == np.datetime64("1970-01-01T00:00:01", "ns")

    def test_invalid_precision(self):
        with pytest.raises(TypeError):
            datetime_in_precisions(0, 1)
        with pytest.raises(TypeError):
            datetime_in_precisions(0, 7)


class TestMaps:
    def test_slot_coverage(self):
        # every scalar type we know about maps to exactly one slot
        assert set(mapd_to_slot.values()) <= {
            "int_col", "real_col", "str_col"}
        for t in ("INT", "BIGINT", "SMALLINT", "TINYINT", "BOOL",
                  "DATE", "TIME", "TIMESTAMP"):
            assert mapd_to_slot[t] == "int_col"
        for t in ("FLOAT", "DOUBLE"):
            assert mapd_to_slot[t] == "real_col"
        assert mapd_to_slot["DECIMAL"] == "int_col"
        for t in ("STR", "POINT", "POLYGON", "GEOMETRY", "GEOGRAPHY"):
            assert mapd_to_slot[t] == "str_col"

    def test_na_sentinels(self):
        # null sentinels match heavydb's on-wire conventions
        assert mapd_to_na["INT"] == -2147483648
        assert mapd_to_na["BIGINT"] == -9223372036854775808
        assert mapd_to_na["STR"] == ""
        assert mapd_to_na["FLOAT"] == 0
        # both maps cover the same keys
        assert set(mapd_to_slot) == set(mapd_to_na)
