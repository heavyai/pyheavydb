# SPDX-FileCopyrightText: Copyright (c) 2026, NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0

import pytest
from heavydb.cursor import Cursor, _bind_parameters
from heavydb import connect, InterfaceError


@pytest.fixture
def mock_connection(mock_client):
    """Connection with mocked transport layer, and

    - username='user'
    - password='password'
    - host='localhost'
    - dbname='dbname'
    """
    return connect(
        user='user', password='password', host='localhost', dbname='dbname'
    )


class TestCursor:
    def test_empty_iterable(self):
        c = Cursor(None)
        result = list(c)
        assert result == []

    def test_escape_basic(self):
        query = "select * from foo where bar > :baz"
        result = str(_bind_parameters(query, {"baz": 10}))
        expected = 'select * from foo where bar > 10'
        assert result == expected

    def test_escape_malicious(self):
        query = "select * from foo where bar > :baz"
        result = str(_bind_parameters(query, {"baz": '1; drop table foo'}))
        # note the inner quotes
        expected = "select * from foo where bar > '1; drop table foo'"
        assert result == expected

    def test_fetch_before_execute(self):
        c = Cursor(None)
        with pytest.raises(InterfaceError):
            c.fetchone()

    def test_fetchmany_slicing(self):
        c = Cursor(None)
        c._result_set = iter((i,) for i in range(5))
        assert c.fetchmany(2) == [(0,), (1,)]
        assert c.fetchmany(10) == [(2,), (3,), (4,)]
        assert c.fetchmany(1) == []

    def test_close_releases_results_and_rejects_use(self):
        c = Cursor(None)
        c._result_set = iter([(1,), (2,)])
        c._result = object()
        assert c.fetchone() == (1,)
        c.close()
        assert c._result_set is None
        assert c._result is None
        with pytest.raises(InterfaceError):
            c.fetchone()
        with pytest.raises(InterfaceError):
            c.fetchall()
        with pytest.raises(InterfaceError):
            c.execute("select 1")

    def test_description_type_code(self):
        """type_code reads as the canonical name and compares equal to
        the name, the raw TDatumType int, and the module type objects."""
        import heavydb
        from heavydb.common.ttypes import (
            TDatumType,
            TTypeInfo,
            TEncodingType,
        )
        from heavydb.thrift.ttypes import TColumnType
        from heavydb._parsers import _extract_description

        row_desc = [
            TColumnType(
                col_name='n',
                col_type=TTypeInfo(
                    type=TDatumType.INT,
                    encoding=TEncodingType.NONE,
                    nullable=True,
                    is_array=False,
                    precision=10,
                    scale=0,
                    comp_param=0,
                ),
            ),
            TColumnType(
                col_name='d',
                col_type=TTypeInfo(
                    type=TDatumType.DECIMAL,
                    encoding=TEncodingType.NONE,
                    nullable=False,
                    is_array=False,
                    precision=18,
                    scale=4,
                    comp_param=0,
                ),
            ),
            TColumnType(
                col_name='s',
                col_type=TTypeInfo(
                    type=TDatumType.STR,
                    encoding=TEncodingType.DICT,
                    nullable=True,
                    is_array=False,
                    precision=0,
                    scale=0,
                    comp_param=0,
                ),
            ),
        ]
        desc = _extract_description(row_desc)

        n, d, s = desc
        assert n.type_code == 'INT'
        assert str(n.type_code) == 'INT'
        assert n.type_code == TDatumType.INT        # backwards compat
        assert TDatumType.INT == n.type_code
        assert n.type_code == heavydb.NUMBER
        assert heavydb.NUMBER == n.type_code
        assert n.type_code != heavydb.STRING

        assert d.type_code == 'DECIMAL'
        assert d.type_code == heavydb.NUMBER
        assert d.precision == 18   # populated from TTypeInfo
        assert d.scale == 4
        assert d.null_ok is False

        assert s.type_code == 'STR'
        assert s.type_code == heavydb.STRING
        assert heavydb.STRING == s.type_code

    def test_arraysize(self):
        c = Cursor(None)
        assert c.arraysize == 1
        c.arraysize = 10
        assert c.arraysize == 10

        with pytest.raises(TypeError):
            c.arraysize = 'a'
