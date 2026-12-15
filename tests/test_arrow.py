# SPDX-FileCopyrightText: Copyright (c) 2026, NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0

"""
Tests for Arrow result transport.

Requires a HeavyDB server running (the heavydb_server fixture) plus the
``arrow`` extra (pyarrow).
"""
import os

import pytest
from heavydb import connect

heavydb_host = os.environ.get('HEAVYDB_HOST', 'localhost')

pa = pytest.importorskip("pyarrow")


@pytest.fixture(scope='module')
def con():
    return connect(
        user="admin",
        password='HyperInteractive',
        host=heavydb_host,
        port=6274,
        protocol='binary',
        dbname='heavyai',
    )


@pytest.mark.usefixtures("heavydb_server")
class TestArrowResults:
    def test_select_ipc_arrow(self, con):
        table = con.select_ipc_arrow('SELECT 42 AS answer')
        assert isinstance(table, pa.Table)
        assert table.column('answer')[0].as_py() == 42

    def test_query(self, con):
        df = con.query('SELECT 1 AS n')
        assert df['n'].tolist() == [1]

    def test_load_table_arrow(self, con):
        table_name = 'pyheavydb_arrow_load'
        con.execute('DROP TABLE IF EXISTS {}'.format(table_name))
        try:
            con.execute(
                'CREATE TABLE {} (n BIGINT, s TEXT)'.format(table_name)
            )
            con.load_table_arrow(
                table_name,
                pa.table({'n': [1, 2], 's': ['a', 'b']}),
            )
            df = con.query(
                'SELECT n, s FROM {} ORDER BY n'.format(table_name)
            )
            assert df['n'].tolist() == [1, 2]
            assert df['s'].tolist() == ['a', 'b']
        finally:
            con.execute('DROP TABLE IF EXISTS {}'.format(table_name))
