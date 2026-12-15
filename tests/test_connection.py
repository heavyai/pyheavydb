# SPDX-FileCopyrightText: Copyright (c) 2026, NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0

import os
import pytest
from heavydb.thrift.ttypes import TColumnType
from heavydb.common.ttypes import TTypeInfo
from heavydb import OperationalError, connect
from heavydb.connection import _parse_uri, ConnectionInfo
from heavydb.exceptions import Error
from heavydb._parsers import ColumnDetails, _extract_column_details

heavydb_host = os.environ.get('HEAVYDB_HOST', 'localhost')

@pytest.mark.usefixtures("heavydb_server")
class TestConnect:
    def test_host_specified(self):
        with pytest.raises(TypeError):
            connect(user='foo')

    def test_raises_right_exception(self):
        with pytest.raises(OperationalError):
            connect(host=heavydb_host, protocol='binary', port=1234)

    def test_close(self):
        conn = connect(
            user='admin',
            password='HyperInteractive',
            host=heavydb_host,
            dbname='heavyai',
        )
        assert conn.closed == 0
        conn.close()
        assert conn.closed == 1

    def test_commit_noop(self, con):
        result = con.commit()  # it worked
        assert result is None

    def test_bad_protocol(self, mock_client):
        with pytest.raises(ValueError) as m:
            connect(
                user='user',
                host=heavydb_host,
                dbname='dbname',
                protocol='fake-proto',
            )
        assert m.match('fake-proto')

    def test_session_logon_success(self):
        conn = connect(
            user='admin',
            password='HyperInteractive',
            host=heavydb_host,
            dbname='heavyai',
        )
        sessionid = conn._session
        connnew = connect(sessionid=sessionid, host=heavydb_host)
        assert connnew._session == sessionid

    def test_session_logon_failure(self):
        sessionid = 'ILoveDancingOnTables'
        with pytest.raises(Error):
            connect(sessionid=sessionid, host=heavydb_host, protocol='binary')

    def test_bad_binary_encryption_params(self):
        with pytest.raises(TypeError):
            connect(
                user='admin',
                host=heavydb_host,
                dbname='heavyai',
                protocol='http',
                validate=False,
            )


class TestConvenienceApi:
    """Server-free tests for the metadata/render convenience methods."""

    def _connect(self, mocker, mock_client):
        mocker.patch('heavydb.connection.TSocket')
        mock_client.return_value.get_version.return_value = '5.0'
        return connect(
            user='user',
            password='pass',
            host=heavydb_host,
            dbname='heavyai',
        )

    def test_get_tables(self, mocker, mock_client):
        mock_client.return_value.get_tables.return_value = ['t1', 't2']
        conn = self._connect(mocker, mock_client)
        assert conn.get_tables() == ['t1', 't2']
        mock_client.return_value.get_tables.assert_called_once_with(
            conn._session
        )

    def test_get_table_details(self, mocker, mock_client):
        from heavydb.thrift.ttypes import TTableDetails, TColumnType
        from heavydb.common.ttypes import (
            TTypeInfo,
            TDatumType,
            TEncodingType,
        )

        mock_client.return_value.get_table_details.return_value = (
            TTableDetails(
                row_desc=[
                    TColumnType(
                        col_name='x',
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
                ]
            )
        )
        conn = self._connect(mocker, mock_client)
        details = conn.get_table_details('my_table')
        mock_client.return_value.get_table_details.assert_called_once_with(
            conn._session, 'my_table'
        )
        assert details[0].name == 'x'
        assert details[0].type == 'INT'
        assert details[0].nullable is True

    def test_render_vega(self, mocker, mock_client):
        sentinel = object()
        mock_client.return_value.render_vega.return_value = sentinel
        conn = self._connect(mocker, mock_client)
        result = conn.render_vega({'width': 256, 'height': 256})
        assert result is sentinel
        args = mock_client.return_value.render_vega.call_args[0]
        assert args[0] is conn._session
        # dict input is serialized to a JSON string
        assert '"width": 256' in args[2]
        assert args[3] == 1  # default compression level


class TestURI:
    def test_parse_uri(self):
        uri = (
            'heavydb://admin:HyperInteractive@{0}:6274/heavyai?'
            'protocol=binary'.format(heavydb_host)
        )
        result = _parse_uri(uri)
        expected = ConnectionInfo(
            "admin",
            "HyperInteractive",
            heavydb_host,
            6274,
            "heavyai",
            "binary",
            None,
            None,
        )
        assert result == expected

    def test_both_raises(self):
        uri = (
            'heavydb://admin:HyperInteractive@{0}:6274/heavyai?'
            'protocol=binary'.format(heavydb_host)
        )
        with pytest.raises(TypeError):
            connect(uri=uri, user='my user')


class TestExtras:
    def test_extract_row_details_pre_ver8(self):
        data = [
            TColumnType(
                col_name='date_',
                col_type=TTypeInfo(
                    type=6,
                    encoding=4,
                    nullable=True,
                    is_array=False,
                    precision=0,
                    scale=0,
                    comp_param=32,
                ),
                comment='remove this attr',
                is_reserved_keyword=False,
                src_name='',
            ),
        ]
        delattr(data[0], 'comment')
        result = _extract_column_details(data)
        expected = [
            ColumnDetails(
                name='date_',
                type='STR',
                nullable=True,
                precision=0,
                scale=0,
                comp_param=32,
                encoding='DICT',
                is_array=False,
                comment= None
            ),
        ]
        assert result == expected

    def test_extract_row_details(self):
        data = [
            TColumnType(
                col_name='date_',
                col_type=TTypeInfo(
                    type=6,
                    encoding=4,
                    nullable=True,
                    is_array=False,
                    precision=0,
                    scale=0,
                    comp_param=32,
                ),
                comment='comment_date_',
                is_reserved_keyword=False,
                src_name='',
            ),
            TColumnType(
                col_name='trans',
                col_type=TTypeInfo(
                    type=6,
                    encoding=4,
                    nullable=True,
                    is_array=False,
                    precision=0,
                    scale=0,
                    comp_param=32,
                ),
                comment=None,
                is_reserved_keyword=False,
                src_name='',
            ),
            TColumnType(
                col_name='symbol',
                col_type=TTypeInfo(
                    type=6,
                    encoding=4,
                    nullable=True,
                    is_array=False,
                    precision=0,
                    scale=0,
                    comp_param=32,
                ),
                comment=None,
                is_reserved_keyword=False,
                src_name='',
            ),
            TColumnType(
                col_name='qty',
                col_type=TTypeInfo(
                    type=1,
                    encoding=0,
                    nullable=True,
                    is_array=False,
                    precision=0,
                    scale=0,
                    comp_param=0,
                ),
                comment=None,
                is_reserved_keyword=False,
                src_name='',
            ),
            TColumnType(
                col_name='price',
                col_type=TTypeInfo(
                    type=3,
                    encoding=0,
                    nullable=True,
                    is_array=False,
                    precision=0,
                    scale=0,
                    comp_param=0,
                ),
                comment=None,
                is_reserved_keyword=False,
                src_name='',
            ),
            TColumnType(
                col_name='vol',
                col_type=TTypeInfo(
                    type=3,
                    encoding=0,
                    nullable=True,
                    is_array=False,
                    precision=0,
                    scale=0,
                    comp_param=0,
                ),
                comment=None,
                is_reserved_keyword=False,
                src_name='',
            ),
        ]
        result = _extract_column_details(data)

        expected = [
            ColumnDetails(
                name='date_',
                type='STR',
                nullable=True,
                precision=0,
                scale=0,
                comp_param=32,
                encoding='DICT',
                is_array=False,
                comment='comment_date_',
            ),
            ColumnDetails(
                name='trans',
                type='STR',
                nullable=True,
                precision=0,
                scale=0,
                comp_param=32,
                encoding='DICT',
                is_array=False,
                comment=None,
            ),
            ColumnDetails(
                name='symbol',
                type='STR',
                nullable=True,
                precision=0,
                scale=0,
                comp_param=32,
                encoding='DICT',
                is_array=False,
                comment=None,
            ),
            ColumnDetails(
                name='qty',
                type='INT',
                nullable=True,
                precision=0,
                scale=0,
                comp_param=0,
                encoding='NONE',
                is_array=False,
                comment=None,
            ),
            ColumnDetails(
                name='price',
                type='FLOAT',
                nullable=True,
                precision=0,
                scale=0,
                comp_param=0,
                encoding='NONE',
                is_array=False,
                comment=None,
            ),
            ColumnDetails(
                name='vol',
                type='FLOAT',
                nullable=True,
                precision=0,
                scale=0,
                comp_param=0,
                encoding='NONE',
                is_array=False,
                comment=None,
            ),
        ]
        assert result == expected
