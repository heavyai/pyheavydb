# SPDX-FileCopyrightText: Copyright (c) 2026, NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0

"""

Connect to an HeavyDB database.
"""
import ssl
from collections import namedtuple
from sqlalchemy.engine.url import make_url
from thrift.Thrift import TApplicationException
from thrift.protocol import TBinaryProtocol, TJSONProtocol
from thrift.transport import TSocket, TSSLSocket, THttpClient, TTransport
from thrift.transport.TSocket import TTransportException
from thrift.transport.TSSLSocket import TSSLBase
from heavydb.thrift.Heavy import Client
from heavydb.thrift.ttypes import TDBException

from .cursor import Cursor
from .exceptions import (
    _translate_exception,
    OperationalError,
    NotSupportedError,
)

from ._samlutils import get_saml_response

from packaging.version import Version


ConnectionInfo = namedtuple(
    "ConnectionInfo",
    [
        'user',
        'password',
        'host',
        'port',
        'dbname',
        'protocol',
        'bin_cert_validate',
        'bin_ca_certs',
    ],
)


def connect(
    uri=None,
    user=None,
    password=None,
    host=None,
    port=6274,
    dbname=None,
    protocol='binary',
    sessionid=None,
    bin_cert_validate=None,
    bin_ca_certs=None,
    idpurl=None,
    idpformusernamefield='username',
    idpformpasswordfield='password',
    idpsslverify=True,
):
    """
    Create a new Connection.

    Parameters
    ----------
    uri: str
    user: str
    password: str
    host: str
    port: int
    dbname: str
    protocol: {'binary', 'http', 'https'}
    sessionid: str
    bin_cert_validate: bool, optional, binary encrypted connection only
        Whether to continue if there is any certificate error
    bin_ca_certs: str, optional, binary encrypted connection only
        Path to the CA certificate file
    idpurl : str
        EXPERIMENTAL Enable SAML authentication by providing
        the logon page of the SAML Identity Provider.
    idpformusernamefield: str
        The HTML form ID for the username, defaults to 'username'.
    idpformpasswordfield: str
        The HTML form ID for the password, defaults to 'password'.
    idpsslverify: str
        Enable / disable certificate checking, defaults to True.

    Returns
    -------
    conn: Connection

    Examples
    --------
    You can either pass a string ``uri``, all the individual components,
    or an existing sessionid excluding user, password, and database

    >>> connect('heavydb://admin:HyperInteractive@localhost:6274/heavyai?'
    ...         'protocol=binary')
    Connection(mapd://mapd:***@localhost:6274/mapd?protocol=binary)

    >>> connect(user='admin', password='HyperInteractive', host='localhost',
    ...         port=6274, dbname='heavyai')

    >>> connect(user='admin', password='HyperInteractive', host='localhost',
    ...         port=443, idpurl='https://sso.localhost/logon',
                protocol='https')

    >>> connect(sessionid='XihlkjhdasfsadSDoasdllMweieisdpo', host='localhost',
    ...         port=6273, protocol='http')

    """
    return Connection(
        uri=uri,
        user=user,
        password=password,
        host=host,
        port=port,
        dbname=dbname,
        protocol=protocol,
        sessionid=sessionid,
        bin_cert_validate=bin_cert_validate,
        bin_ca_certs=bin_ca_certs,
        idpurl=idpurl,
        idpformusernamefield=idpformusernamefield,
        idpformpasswordfield=idpformpasswordfield,
        idpsslverify=idpsslverify,
    )


def _parse_uri(uri):
    """
    Parse connection string

    Parameters
    ----------
    uri: str
        a URI containing connection information

    Returns
    -------
    info: ConnectionInfo

    Notes
    ------
    The URI may include information on

    - user
    - password
    - host
    - port
    - dbname
    - protocol
    - bin_cert_validate
    - bin_ca_certs
    """
    url = make_url(uri)
    user = url.username
    password = url.password
    host = url.host
    port = url.port
    dbname = url.database
    protocol = url.query.get('protocol', 'binary')
    bin_cert_validate = url.query.get('bin_cert_validate', None)
    bin_ca_certs = url.query.get('bin_ca_certs', None)

    return ConnectionInfo(
        user,
        password,
        host,
        port,
        dbname,
        protocol,
        bin_cert_validate,
        bin_ca_certs,
    )


def _check_unknown_method(e, endpoint):
    """Re-raise thrift UNKNOWN_METHOD errors as NotSupportedError.

    Older servers do not implement every endpoint in heavy.thrift;
    translate the generic thrift failure into actionable guidance.
    """
    if isinstance(e, TApplicationException) and (
        e.type == TApplicationException.UNKNOWN_METHOD
    ):
        raise NotSupportedError(
            "The server does not implement the '{}' endpoint. "
            "Upgrade the HeavyDB server to a version shipping this "
            "endpoint (see heavy.thrift).".format(endpoint)
        ) from e
    if isinstance(e, TDBException):
        raise _translate_exception(e) from e
    raise e


class Connection:
    """Connect to your HeavyDB database."""

    def __init__(
        self,
        uri=None,
        user=None,
        password=None,
        host=None,
        port=6274,
        dbname=None,
        protocol='binary',
        sessionid=None,
        bin_cert_validate=None,
        bin_ca_certs=None,
        idpurl=None,
        idpformusernamefield='username',
        idpformpasswordfield='password',
        idpsslverify=True,
    ):

        self.sessionid = None
        self._closed = 0
        if sessionid is not None:
            if any([user, password, uri, dbname, idpurl]):
                raise TypeError(
                    "Cannot specify sessionid with user, password,"
                    " dbname, uri, or idpurl"
                )
        if uri is not None:
            if not all(
                [
                    user is None,
                    password is None,
                    host is None,
                    port == 6274,
                    dbname is None,
                    protocol == 'binary',
                    bin_cert_validate is None,
                    bin_ca_certs is None,
                    idpurl is None,
                ]
            ):
                raise TypeError("Cannot specify both URI and other arguments")
            (
                user,
                password,
                host,
                port,
                dbname,
                protocol,
                bin_cert_validate,
                bin_ca_certs,
            ) = _parse_uri(uri)
        if host is None:
            raise TypeError("`host` parameter is required.")
        if protocol != 'binary' and not all(
            [bin_cert_validate is None, bin_ca_certs is None]
        ):
            raise TypeError(
                "Cannot specify bin_cert_validate or bin_ca_certs,"
                " without binary protocol"
            )
        if protocol in ("http", "https"):
            if not host.startswith(protocol):
                # the THttpClient expects http[s]://localhost
                host = '{0}://{1}'.format(protocol, host)
            transport = THttpClient.THttpClient("{}:{}".format(host, port))
            proto = TJSONProtocol.TJSONProtocol(transport)
            socket = None
        elif protocol == "binary":
            if any([bin_cert_validate is not None, bin_ca_certs]):
                if TSSLBase._has_ssl_context: # Check version of Python is 
                                              # recent enough and compatible
                    ssl_context = ssl.create_default_context(
                            purpose=ssl.Purpose.SERVER_AUTH,cafile=bin_ca_certs)

                    # Only disable certificate validation if it is explicitly marked
                    if bin_cert_validate is not None and bin_cert_validate == False:
                        ssl_context.check_hostname = False
                        ssl_context.verify_mode = ssl.CERT_NONE

                    socket = TSSLSocket.TSSLSocket(
                        host,
                        port,
                        ssl_context=ssl_context,
                    )
                else:
                    socket = TSSLSocket.TSSLSocket(
                        host,
                        port,
                        validate=(bin_cert_validate),
                        ca_certs=bin_ca_certs,
                    )
            else:
                socket = TSocket.TSocket(host, port)
            transport = TTransport.TBufferedTransport(socket)
            proto = TBinaryProtocol.TBinaryProtocolAccelerated(transport)
        else:
            raise ValueError(
                "`protocol` should be one of"
                " ['http', 'https', 'binary'],"
                " got {} instead".format(protocol),
            )
        self._user = user
        self._password = password
        self._host = host
        self._port = port
        self._dbname = dbname
        self._transport = transport
        self._protocol = protocol
        self._socket = socket
        self._tdf = None
        self._rbc = None
        try:
            self._transport.open()
        except TTransportException as e:
            if e.NOT_OPEN:
                err = OperationalError("Could not connect to database")
                raise err from e
            else:
                raise
        self._client = Client(proto)
        try:
            # If a sessionid was passed, we should validate it
            if sessionid:
                self._session = sessionid
                self._client.get_tables(self._session)
                self.sessionid = sessionid
            else:
                if idpurl:
                    self._user = ''
                    self._password = get_saml_response(
                        username=user,
                        password=password,
                        idpurl=idpurl,
                        userformfield=idpformusernamefield,
                        passwordformfield=idpformpasswordfield,
                        sslverify=idpsslverify,
                    )
                    self._dbname = ''
                    self._idpsslverify = idpsslverify
                    user = self._user
                    password = self._password
                    dbname = self._dbname

                self._session = self._client.connect(user, password, dbname)
        except TDBException as e:
            raise _translate_exception(e) from e
        except TTransportException as e:
            raise ValueError(
                f"Connection failed with port {port} and "
                f"protocol '{protocol}'. Try port 6274 for "
                "protocol == binary or 6273, 6278 or 443 for "
                f"http[s]. Error encountered: " + str(e)
            )

        # if HeavyDB version <4.6, raise RuntimeError, as data import can be
        # incorrect for columnar date loads
        # Caused by https://github.com/omnisci/pymapd/pull/188
        semver = self._client.get_version()
        if Version(semver.split("-")[0]) < Version("4.6"):
            raise RuntimeError(
                f"Version {semver} of HeavyDB detected. "
                "Please use pymapd <0.11. See release notes "
                "for more details."
            )

    def __repr__(self):
        tpl = (
            'Connection(heavydb://{user}:***@{host}:{port}/{dbname}?'
            'protocol={protocol})'
        )
        return tpl.format(
            user=self._user,
            host=self._host,
            port=self._port,
            dbname=self._dbname,
            protocol=self._protocol,
        )

    def __del__(self):
        self.close()

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        self.close()

    @property
    def closed(self):
        return self._closed

    def close(self):
        """Disconnect from the database unless created with sessionid"""
        if not self.sessionid and not self._closed:
            try:
                self._client.disconnect(self._session)
            except (TDBException, AttributeError, TypeError):
                pass
        self._closed = 1
        self._rbc = None

    def commit(self):
        """This is a noop, as HeavyDB does not provide transactions.

        Implemented to comply with the DBI specification.
        """
        return None

    def execute(self, operation, parameters=None):
        """Execute a SQL statement

        Parameters
        ----------
        operation: str
            A SQL statement to exucute

        Returns
        -------
        c: Cursor
        """
        c = Cursor(self)
        return c.execute(operation, parameters=parameters)

    def cursor(self):
        """Create a new :class:`Cursor` object attached to this connection."""
        return Cursor(self)

    def __call__(self, *args, **kwargs):
        """Runtime UDF decorator.

        The connection object can be applied to a Python function as
        decorator that will add the function to bending registration
        list.
        """
        try:
            from rbc.heavydb import RemoteHeavyDB
        except ImportError:
            raise ImportError("The 'rbc' package is required for `__call__`")
        if self._rbc is None:
            self._rbc = RemoteHeavyDB(
                user=self._user,
                password=self._password,
                host=self._host,
                port=self._port,
                dbname=self._dbname,
            )
            self._rbc._session_id = self.sessionid
        return self._rbc(*args, **kwargs)

    def register_runtime_udfs(self):
        """Register any bending Runtime UDF functions in HeavyDB server.

        If no Runtime UDFs have been defined, the call to this method
        is noop.
        """
        if self._rbc is not None:
            self._rbc.register()

    _PANDAS_TO_SQL_TYPES = {
        'int64': 'BIGINT',
        'int32': 'INTEGER',
        'int16': 'SMALLINT',
        'int8': 'TINYINT',
        'Int64': 'BIGINT',
        'Int32': 'INTEGER',
        'Int16': 'SMALLINT',
        'Int8': 'TINYINT',
        'float64': 'DOUBLE',
        'float32': 'FLOAT',
        'bool': 'BOOLEAN',
        'boolean': 'BOOLEAN',
        'datetime64[ns]': 'TIMESTAMP',
        'datetime64[us]': 'TIMESTAMP',
        'date32[day][pyarrow]': 'DATE',
        'str': 'TEXT',
        'string': 'TEXT',
    }

    _SHAPETYPE_TO_GEO_SQL = {
        'Point': 'POINT',
        'MultiPoint': 'MULTIPOINT',
        'LineString': 'LINESTRING',
        'MultiLineString': 'MULTILINESTRING',
        'Polygon': 'POLYGON',
        'MultiPolygon': 'MULTIPOLYGON',
    }

    def select_ipc_arrow(self, query, device_type='cpu', first_n=-1):
        """Execute a SQL query and return the result as a pyarrow.Table.

        Uses the ``sql_execute_df`` thrift endpoint with WIRE transport,
        so no shared-memory segment or GPU access is required: the arrow
        IPC stream is transferred inline in the thrift response.

        Geometry columns are returned as ``binary`` columns of WKB
        tagged with the ``geoarrow.wkb`` Arrow extension
        (``ARROW:extension:name`` field metadata). Requires a server
        build that supports geo Arrow results.

        Parameters
        ----------
        query: str
            A SQL SELECT statement
        device_type: {'cpu', 'gpu'}
            Where the server materializes the arrow result. ``'gpu'``
            requires a GPU-enabled server build; geometry columns are
            only materialized on CPU, so ``'cpu'`` is the safe default.
        first_n: int
            If positive, limit the result to this many rows
            (-1 = no limit)

        Returns
        -------
        table: pyarrow.Table

        Examples
        --------
        >>> con.select_ipc_arrow('SELECT * FROM my_table LIMIT 10')
        pyarrow.Table
        ...
        """
        from heavydb.common.ttypes import TDeviceType
        from heavydb.thrift.ttypes import TArrowTransport
        from ._arrow import ipc_stream_to_table

        try:
            device = TDeviceType._NAMES_TO_VALUES[device_type.upper()]
        except KeyError:
            raise ValueError(
                "device_type must be 'cpu' or 'gpu', got "
                "{!r}".format(device_type)
            )
        try:
            result = self._client.sql_execute_df(
                self._session,
                query,
                device,
                0,
                first_n,
                TArrowTransport.WIRE,
            )
        except (TDBException, TApplicationException) as e:
            _check_unknown_method(e, 'sql_execute_df')
        return ipc_stream_to_table(result.df_buffer)

    def query(self, sql, device_type='cpu', first_n=-1):
        """Execute a SELECT and return the result as a pandas.DataFrame.

        Shorthand for ``select_ipc_arrow(...).to_pandas()``. Geometry
        columns come back as WKB ``bytes`` tagged with the
        ``geoarrow.wkb`` Arrow extension — use :meth:`query_geo` to get
        them decoded into a GeoDataFrame.

        Parameters
        ----------
        sql: str
            A SQL SELECT statement
        device_type: {'cpu', 'gpu'}
            Where the server materializes the arrow result.
        first_n: int
            If positive, limit the result to this many rows.

        Returns
        -------
        pandas.DataFrame
        """
        return self.select_ipc_arrow(
            sql, device_type=device_type, first_n=first_n
        ).to_pandas()

    def query_geo(self, operation, geometry=None, device_type='cpu'):
        """Execute a SELECT and return the result as a GeoDataFrame.

        Geometry columns arrive in the Arrow result as WKB-encoded
        binary tagged with the ``geoarrow.wkb`` extension, and are
        converted to a shapely-backed GeoSeries.

        Parameters
        ----------
        operation: str
            A SQL SELECT statement
        geometry: str, optional
            Name of the column to use as the GeoDataFrame's active
            geometry. Inferred automatically when the result has exactly
            one geometry column; required when it has several.
        device_type: {'cpu'}
            Geometry columns are only materialized on CPU.

        Returns
        -------
        gdf: geopandas.GeoDataFrame

        Examples
        --------
        >>> con.query_geo('SELECT name, geom FROM cities LIMIT 10')
        """
        try:
            import geopandas
        except ImportError:
            raise ImportError(
                "The 'geopandas' package is required for `query_geo`"
            )

        table = self.select_ipc_arrow(operation, device_type=device_type)
        geo_col_names = [
            f.name
            for f in table.schema
            if f.metadata and f.metadata.get(b'ARROW:extension:name')
            == b'geoarrow.wkb'
        ]
        if geometry is None:
            if len(geo_col_names) != 1:
                raise ValueError(
                    "Expected exactly one geometry column in the result, "
                    "got {!r}; pass geometry= to pick one".format(geo_col_names)
                )
            geometry = geo_col_names[0]
        elif geometry not in geo_col_names:
            raise ValueError(
                "{!r} is not a geometry column in the result {!r}".format(
                    geometry, geo_col_names
                )
            )

        df = table.to_pandas()
        df[geometry] = geopandas.GeoSeries.from_wkb(
            df[geometry].map(
                lambda v: bytes(v) if isinstance(v, (bytearray, memoryview))
                else v
            )
        )
        return geopandas.GeoDataFrame(df, geometry=geometry)

    def load_table_arrow(self, table_name, data):
        """Load arrow data into an existing table.

        Serializes ``data`` to an in-memory Arrow IPC stream and passes
        it to the ``load_table_binary_arrow`` endpoint. Column order (or
        column names) must match the target table.

        Parameters
        ----------
        table_name: str
            Name of an existing table
        data: pyarrow.Table, pyarrow.RecordBatch, iterable of
            RecordBatch, or pandas.DataFrame
            Rows to append. Two server-side constraints apply:

            - the stream must contain exactly one record batch, so
              chunks are combined client-side; very large inputs may
              hit memory or thrift message size limits.
            - arrow column types must match the table types exactly
              (``int32`` for INTEGER, ``int64`` for BIGINT, ``float``
              for FLOAT, ``double`` for DOUBLE, ``string`` for TEXT,
              ``timestamp`` for TIMESTAMP, ...). pandas integer columns
              become ``int64`` and therefore only load into BIGINT
              columns; use ``table.cast()`` to convert.
            - geometry columns accept a ``binary`` column of raw WKB
              (the ``geoarrow.wkb`` encoding), requiring a server build
              with WKB geo import support.

        Examples
        --------
        >>> import pyarrow as pa
        >>> table = pa.table({'a': [1, 2, 3], 'b': ['x', 'y', 'z']})
        >>> con.load_table_arrow('my_table', table)
        """
        from ._arrow import table_to_ipc_stream

        stream = table_to_ipc_stream(data)
        try:
            self._client.load_table_binary_arrow(
                self._session, table_name, stream, False
            )
        except (TDBException, TApplicationException) as e:
            _check_unknown_method(e, 'load_table_binary_arrow')

    def load_geodataframe(self, table_name, gdf, geometry=None, create=False):
        """Load a GeoDataFrame into a table.

        The geometry column is serialized as a binary Arrow column of
        WKB tagged with the ``geoarrow.wkb`` extension; the server
        decodes it directly into physical geo columns, so no precision
        is lost to a WKT text round-trip.

        Parameters
        ----------
        table_name: str
            Target table. With ``create=False`` (default) it must exist
            and its column order must match the frame's — the same
            contract as :meth:`load_table_arrow`.
        gdf: geopandas.GeoDataFrame
            Rows to append. The geometry should already be in the
            table column's declared SRID; WKB carries no CRS.
        geometry: str, optional
            Name of the geometry column. Defaults to the GeoDataFrame's
            active geometry column.
        create: bool
            When True, create the table first via
            :meth:`create_geotable` (inferred schema, SRID from
            ``gdf.crs``).

        Examples
        --------
        >>> con.load_geodataframe('cities', gdf, create=True)
        """
        try:
            import shapely
        except ImportError:
            raise ImportError(
                "The 'shapely' package is required for `load_geodataframe`"
            )
        import pyarrow as pa

        geom_name = geometry if geometry is not None else gdf.geometry.name
        if create:
            self.create_geotable(table_name, gdf, geometry=geom_name)
        wkb = shapely.to_wkb(gdf[geom_name], hex=False, include_srid=False)
        wkb_arr = pa.array(
            [bytes(v) if v is not None else None for v in wkb],
            type=pa.binary(),
        )
        field = pa.field(
            geom_name,
            pa.binary(),
            nullable=True,
            metadata={b'ARROW:extension:name': b'geoarrow.wkb'},
        )

        frame = gdf.drop(columns=[geom_name])
        table = pa.Table.from_pandas(frame, preserve_index=False)
        pos = list(gdf.columns).index(geom_name)
        table = table.add_column(pos, field, wkb_arr)
        self.load_table_arrow(table_name, table)

    def create_geotable(self,
                        table_name,
                        gdf,
                        geometry=None,
                        srid=None,
                        if_not_exists=True):
        """Create a table with a schema inferred from a GeoDataFrame.

        Pandas dtypes map to SQL types (int64 → BIGINT, float64 →
        DOUBLE, object → TEXT, datetime64 → TIMESTAMP, ...). The
        geometry column becomes ``GEOMETRY(<type>,<srid>) ENCODING
        COMPRESSED(32)``, with the geo type inferred from the frame's
        ``geom_type`` and the SRID from ``gdf.crs`` or ``srid=``.

        Parameters
        ----------
        table_name: str
            Table to create.
        gdf: geopandas.GeoDataFrame (or DataFrame + ``geometry=``)
            Source of the column schema; no rows are loaded.
        geometry: str, optional
            Name of the geometry column. Defaults to the frame's
            active geometry column.
        srid: int, optional
            SRID for the geometry column. Defaults to ``gdf.crs``
            (converted to EPSG) or 4326.
        if_not_exists: bool
            Emit ``IF NOT EXISTS``. Default True.
        """
        geom_name = geometry if geometry is not None else gdf.geometry.name
        if srid is None:
            crs = getattr(gdf, 'crs', None)
            srid = crs.to_epsg() if crs is not None else 4326

        geom_types = {
            g.geom_type for g in gdf[geom_name] if g is not None
        }
        if len(geom_types) != 1:
            raise ValueError(
                "create_geotable needs a single geometry type, found "
                "{!r}; split the frame or cast geometries first".format(
                    sorted(geom_types)
                )
            )
        geo_sql_type = self._SHAPETYPE_TO_GEO_SQL[geom_types.pop()]

        def quote_ident(name):
            return '"{}"'.format(str(name).replace('"', '""'))

        col_defs = []
        for col in gdf.columns:
            if col == geom_name:
                col_defs.append(
                    '{} GEOMETRY({},{}) ENCODING COMPRESSED(32)'.format(
                        quote_ident(col), geo_sql_type, srid
                    )
                )
                continue
            dtype = str(gdf[col].dtype)
            sql_type = self._PANDAS_TO_SQL_TYPES.get(dtype)
            if sql_type is None:
                if gdf[col].dtype == object:
                    sql_type = 'TEXT'
                else:
                    raise TypeError(
                        "Cannot map pandas dtype {!r} of column {!r} "
                        "to a SQL type".format(dtype, col)
                    )
            col_defs.append('{} {}'.format(quote_ident(col), sql_type))

        ine = 'IF NOT EXISTS ' if if_not_exists else ''
        self.execute(
            'CREATE TABLE {}{} ({})'.format(
                ine, quote_ident(table_name), ', '.join(col_defs)
            )
        )
