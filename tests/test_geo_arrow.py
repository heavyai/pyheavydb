# SPDX-FileCopyrightText: Copyright (c) 2026, NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0

"""
Tests for Arrow result transport and WKB geo round-trips.

Requires a HeavyDB server running (the heavydb_server fixture) plus the
``arrow`` and ``geo`` extras (pyarrow, geopandas, shapely).
"""
import os

import pytest
from heavydb import connect

heavydb_host = os.environ.get('HEAVYDB_HOST', 'localhost')

pa = pytest.importorskip("pyarrow")
shapely = pytest.importorskip("shapely")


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


@pytest.mark.usefixtures("heavydb_server")
class TestGeoRoundTrip:
    """WKB round-trip: GeoDataFrame -> binary load -> WKB query back."""

    def test_geodataframe_round_trip(self, con):
        geopandas = pytest.importorskip("geopandas")

        gdf = geopandas.GeoDataFrame(
            {
                'name': ['a', 'b', 'c'],
                'geom': geopandas.GeoSeries.from_wkt(
                    [
                        'POINT (1 2)',
                        'POINT (3 4)',
                        'POINT (5 6)',
                    ]
                ),
            },
            geometry='geom',
            crs='EPSG:4326',
        )
        table = 'pyheavydb_geo_rt'
        con.execute('DROP TABLE IF EXISTS {}'.format(table))
        try:
            con.load_geodataframe(table, gdf, create=True)

            # GeoArrow column comes back as binary WKB with
            # geoarrow.wkb extension metadata.
            arrow = con.select_ipc_arrow(
                'SELECT name, geom FROM {} ORDER BY name'.format(table)
            )
            field = arrow.schema.field('geom')
            assert field.metadata[b'ARROW:extension:name'] == b'geoarrow.wkb'
            assert pa.types.is_binary(field.type)

            out = con.query_geo(
                'SELECT name, geom FROM {} ORDER BY name'.format(table)
            )
            assert list(out.columns) == ['name', 'geom']
            assert out['name'].tolist() == ['a', 'b', 'c']
            assert out.geometry.tolist() == gdf.geometry.tolist()
        finally:
            con.execute('DROP TABLE IF EXISTS {}'.format(table))

    def test_geo_null_round_trip(self, con):
        geopandas = pytest.importorskip("geopandas")

        gdf = geopandas.GeoDataFrame(
            {
                'name': ['a', 'b'],
                'geom': geopandas.GeoSeries.from_wkt(
                    ['POINT (1 2)', None]
                ),
            },
            geometry='geom',
            crs='EPSG:4326',
        )
        table = 'pyheavydb_geo_null_rt'
        con.execute('DROP TABLE IF EXISTS {}'.format(table))
        try:
            con.load_geodataframe(table, gdf, create=True)
            out = con.query_geo(
                'SELECT name, geom FROM {} ORDER BY name'.format(table)
            )
            assert out['geom'].tolist()[1] is None
        finally:
            con.execute('DROP TABLE IF EXISTS {}'.format(table))
