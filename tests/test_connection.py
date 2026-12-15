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


class TestConnectionLifecycle:
    """Server-free lifecycle tests (mocked client + socket)."""

    def test_close_broken_transport(self, mocker, mock_client):
        """close() must not raise when the transport is already dead."""
        from thrift.transport.TSocket import TTransportException

        mocker.patch('heavydb.connection.TSocket')
        mock_client.return_value.get_version.return_value = '5.0'
        mock_client.return_value.disconnect.side_effect = (
            TTransportException
        )
        conn = connect(
            user='user',
            password='pass',
            host=heavydb_host,
            dbname='heavyai',
        )
        conn._transport.close()  # sever the socket underneath us
        conn.close()             # must not raise
        assert conn.closed == 1
        conn.close()             # idempotent second call
        assert conn.closed == 1

    def test_close_value_error(self, mocker, mock_client):
        """close() must not raise on 'I/O operation on closed file'."""
        mocker.patch('heavydb.connection.TSocket')
        mock_client.return_value.get_version.return_value = '5.0'
        mock_client.return_value.disconnect.side_effect = ValueError(
            'I/O operation on closed file'
        )
        conn = connect(
            user='user',
            password='pass',
            host=heavydb_host,
            dbname='heavyai',
        )
        conn.close()
        assert conn.closed == 1

    def test_socket_timeout_binary(self, mocker, mock_client):
        """socket_timeout kwarg is applied to the thrift socket (ms)."""
        mock_socket = mocker.patch('heavydb.connection.TSocket')
        mock_client.return_value.get_version.return_value = '5.0'
        connect(
            user='user',
            password='pass',
            host=heavydb_host,
            dbname='heavyai',
            socket_timeout=5000,
        )
        mock_socket.TSocket.return_value.setTimeout.assert_called_once_with(
            5000
        )

    def test_socket_timeout_default_unset(self, mocker, mock_client):
        """No timeout is applied unless requested."""
        mock_socket = mocker.patch('heavydb.connection.TSocket')
        mock_client.return_value.get_version.return_value = '5.0'
        connect(
            user='user',
            password='pass',
            host=heavydb_host,
            dbname='heavyai',
        )
        mock_socket.TSocket.return_value.setTimeout.assert_not_called()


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
