# SPDX-FileCopyrightText: Copyright (c) 2026, NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0

"""
https://www.python.org/dev/peps/pep-0249/#type-objects
"""
import datetime
import time
from heavydb.common.ttypes import TDatumType

T = TDatumType


class DataType:
    def __init__(self, matches):
        self._matches = set(matches)

    def __eq__(self, other):
        if isinstance(other, str):
            # accept canonical names ('INT', 'TIMESTAMP', ...) in
            # addition to the raw TDatumType int
            other = T._NAMES_TO_VALUES.get(other, other)
        return other in self._matches

    def __ne__(self, other):
        return not (self == other)

    def __hash__(self):
        return hash(tuple(self._matches))


class TypeCode(str):
    """A column type code: the canonical TDatumType name ('INT',
    'TIMESTAMP', 'POLYGON', ...).

    ``str``-based so ``cursor.description`` entries print and serialize
    readably. Equality is widened so all of these hold::

        desc.type_code == 'INT'            # the name itself
        desc.type_code == TDatumType.INT   # raw thrift enum value
        desc.type_code == heavydb.NUMBER   # module type objects
        heavydb.NUMBER == desc.type_code   # (via DataType.__eq__)
    """

    def __eq__(self, other):
        if isinstance(other, int) and not isinstance(other, bool):
            return T._NAMES_TO_VALUES.get(str(self)) == other
        return str.__eq__(self, other)

    def __ne__(self, other):
        return not (self == other)

    __hash__ = str.__hash__


Binary = memoryview
Date = datetime.date
Time = datetime.time
Timestamp = datetime.datetime

BINARY = DataType([])
STRING = DataType(
    [
        T.STR,
        T.POINT,
        T.MULTIPOINT,
        T.LINESTRING,
        T.MULTILINESTRING,
        T.POLYGON,
        T.MULTIPOLYGON,
        T.GEOMETRY,
        T.GEOGRAPHY,
    ]
)
NUMBER = DataType(
    [
        T.SMALLINT,
        T.INT,
        T.BIGINT,
        T.FLOAT,
        T.DECIMAL,
        T.DOUBLE,
        T.BOOL,
        T.TINYINT,
    ]
)
DATETIME = DataType([T.DATE, T.TIME, T.TIMESTAMP])
ROWID = DataType([])


def DateFromTicks(ticks):
    return Date(*time.localtime(ticks)[:3])


def TimeFromTicks(ticks):
    return Time(*time.localtime(ticks)[3:6])


def TimestampFromTicks(ticks):
    return Timestamp(*time.localtime(ticks)[:6])
