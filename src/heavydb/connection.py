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

    def select_ipc_arrow(self, query, device_type='cpu', first_n=-1):
        """Execute a SQL query and return the result as a pyarrow.Table.

        Uses the ``sql_execute_df`` thrift endpoint with WIRE transport,
        so no shared-memory segment or GPU access is required: the arrow
        IPC stream is transferred inline in the thrift response.

        On servers whose Arrow result sets encode geometry as WKB,
        geometry columns arrive as ``binary`` columns tagged with the
        ``geoarrow.wkb`` Arrow extension (``ARROW:extension:name``
        field metadata); on stock servers they arrive per server
        defaults.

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

        Shorthand for ``select_ipc_arrow(...).to_pandas()``.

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

