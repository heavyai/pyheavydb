"""Offline unit tests for heavydb.connection.

All transports and the thrift Client are mocked — no server, no
sockets. Covers URI parsing, constructor validation, protocol
branches, version gating, session/close semantics, and delegation.
"""
import pytest
from unittest.mock import MagicMock

import heavydb.common.ttypes as C
import heavydb.thrift.ttypes as T

import heavydb.connection as hc
from heavydb import OperationalError
from heavydb.connection import Connection, _parse_uri
from heavydb.exceptions import ProgrammingError


def _make_connection(mocker, **overrides):
    """A Connection with transports/Client fully mocked."""
    mocker.patch.object(hc, "TSocket")
    mocker.patch.object(hc, "TSSLSocket")
    mocker.patch.object(hc, "THttpClient")
    mocker.patch.object(hc, "TTransport")
    mocker.patch.object(hc, "TBinaryProtocol")
    mocker.patch.object(hc, "TJSONProtocol")
    client = mocker.patch.object(hc, "Client").return_value
    client.connect.return_value = "SESSION"
    client.get_version.return_value = "8.0.0"
    client.get_tables.return_value = []
    kw = dict(user="u", password="p", host="h", dbname="d")
    kw.update(overrides)
    return Connection(**kw), client


def _raw_conn(client=None):
    """Bypass __init__ — a Connection shell with a stubbed client."""
    con = object.__new__(Connection)
    con._client = client or MagicMock()
    con._session = "sess"
    con.sessionid = None
    con._closed = 0
    con._user, con._password = "u", "p"
    con._host, con._port, con._dbname = "h", 1, "d"
    con._protocol = "binary"
    con._rbc = None
    con._tdf = None
    return con


# ---------------------------------------------------------------- _parse_uri


class TestParseUri:
    def test_full(self):
        info = _parse_uri(
            "heavydb://admin:pw@host.com:6274/mydb?protocol=binary")
        assert info.user == "admin"
        assert info.password == "pw"
        assert info.host == "host.com"
        assert info.port == 6274
        assert info.dbname == "mydb"
        assert info.protocol == "binary"

    def test_defaults(self):
        info = _parse_uri("heavydb://u:p@h/db")
        assert info.protocol == "binary"
        assert info.bin_cert_validate is None

    def test_ssl_params(self):
        info = _parse_uri(
            "heavydb://u:p@h/db?protocol=binary&bin_cert_validate=false"
            "&bin_ca_certs=/ca.pem")
        assert info.bin_cert_validate == "false"
        assert info.bin_ca_certs == "/ca.pem"

    def test_missing_port(self):
        info = _parse_uri("heavydb://u:p@h/db")
        assert info.port is None


# ---------------------------------------------------------------- ctor


class TestConstructor:
    def test_uri_exclusive(self):
        with pytest.raises(TypeError):
            Connection(uri="heavydb://u:p@h/d", user="x")

    def test_uri_with_nondefault_arg(self):
        with pytest.raises(TypeError):
            Connection(uri="heavydb://u:p@h/d", port=1234)

    def test_sessionid_exclusive(self):
        for extra in ({"user": "u"}, {"password": "p"},
                      {"uri": "x"}, {"dbname": "d"}, {"idpurl": "x"}):
            with pytest.raises(TypeError):
                Connection(sessionid="s", host="h", **extra)

    def test_host_required(self):
        with pytest.raises(TypeError):
            Connection(user="u", password="p", dbname="d")

    def test_bad_protocol(self, mocker):
        with pytest.raises(ValueError):
            _make_connection(mocker, protocol="carrier-pigeon")

    def test_ssl_params_binary_only(self, mocker):
        with pytest.raises(TypeError):
            _make_connection(mocker, protocol="http",
                             bin_cert_validate=True)

    def test_binary_socket_default(self, mocker):
        hc.TSocket = mocker.patch.object(hc, "TSocket")
        mocker.patch.object(hc, "TTransport")
        mocker.patch.object(hc, "TBinaryProtocol")
        client = mocker.patch.object(hc, "Client").return_value
        client.connect.return_value = "s"
        client.get_version.return_value = "8.0"
        Connection(user="u", password="p", host="h", dbname="d")
        hc.TSocket.TSocket.assert_called_once_with("h", 6274)

    def test_ssl_socket_when_requested(self, mocker):
        ssl = mocker.patch.object(hc, "TSSLSocket")
        mocker.patch.object(hc, "TTransport")
        mocker.patch.object(hc, "TBinaryProtocol")
        mocker.patch.object(hc, "TSocket")
        mocker.patch.object(hc.ssl, "create_default_context")
        client = mocker.patch.object(hc, "Client").return_value
        client.connect.return_value = "s"
        client.get_version.return_value = "8.0"
        Connection(user="u", password="p", host="h", dbname="d",
                   bin_cert_validate=True, bin_ca_certs="/ca")
        assert ssl.TSSLSocket.called

    def test_http_host_prefix(self, mocker):
        http = mocker.patch.object(hc, "THttpClient")
        mocker.patch.object(hc, "TJSONProtocol")
        mocker.patch.object(hc, "TSocket")
        client = mocker.patch.object(hc, "Client").return_value
        client.connect.return_value = "s"
        client.get_version.return_value = "8.0"
        con = Connection(user="u", password="p", host="h", port=6273,
                         dbname="d", protocol="http")
        http.THttpClient.assert_called_once_with("http://h:6273")
        assert con._host == "http://h"

    def test_http_host_already_prefixed(self, mocker):
        http = mocker.patch.object(hc, "THttpClient")
        mocker.patch.object(hc, "TJSONProtocol")
        client = mocker.patch.object(hc, "Client").return_value
        client.connect.return_value = "s"
        client.get_version.return_value = "8.0"
        Connection(user="u", password="p", host="https://h",
                   port=443, dbname="d", protocol="https")
        http.THttpClient.assert_called_once_with("https://h:443")

    def test_transport_failure_is_operational(self, mocker):
        from thrift.transport.TSocket import TTransportException
        mocker.patch.object(hc, "TTransport")
        mocker.patch.object(hc, "TBinaryProtocol")
        mocker.patch.object(hc, "TSocket")
        tr = hc.TTransport.TBufferedTransport.return_value
        tr.open.side_effect = TTransportException(
            type=TTransportException.NOT_OPEN)
        with pytest.raises(OperationalError):
            Connection(user="u", password="p", host="h", dbname="d")

    def test_version_gate(self, mocker):
        mocker.patch.object(hc, "TSocket")
        mocker.patch.object(hc, "TTransport")
        mocker.patch.object(hc, "TBinaryProtocol")
        client = mocker.patch.object(hc, "Client").return_value
        client.connect.return_value = "s"
        client.get_version.return_value = "4.5.9"
        with pytest.raises(RuntimeError, match="4.5"):
            Connection(user="u", password="p", host="h", dbname="d")

    def test_sessionid_validation_calls_get_tables(self, mocker):
        con, client = _make_connection(mocker, user=None,
                                       password=None, dbname=None,
                                       sessionid="S1")
        client.get_tables.assert_called_with("S1")
        assert con.sessionid == "S1"
        client.connect.assert_not_called()

    def test_connect_exception_translated(self, mocker):
        mocker.patch.object(hc, "TSocket")
        mocker.patch.object(hc, "TTransport")
        mocker.patch.object(hc, "TBinaryProtocol")
        client = mocker.patch.object(hc, "Client").return_value
        client.connect.side_effect = T.TDBException(
            error_msg="SQL Error: bad auth")
        with pytest.raises(ProgrammingError):
            Connection(user="u", password="p", host="h", dbname="d")

    def test_repr_masks_password(self, mocker):
        con, _ = _make_connection(mocker)
        r = repr(con)
        assert "***" in r
        assert "u:***@h" in r
        assert ":p@" not in r


# ---------------------------------------------------------------- lifecycle


class TestLifecycle:
    def test_close_disconnects(self):
        client = MagicMock()
        con = _raw_conn(client)
        con.close()
        client.disconnect.assert_called_once_with("sess")
        assert con.closed == 1

    def test_close_idempotent(self):
        client = MagicMock()
        con = _raw_conn(client)
        con.close()
        con.close()
        assert client.disconnect.call_count == 1

    def test_close_swallows_disconnect_errors(self):
        client = MagicMock()
        client.disconnect.side_effect = T.TDBException(error_msg="x")
        con = _raw_conn(client)
        con.close()  # must not raise
        assert con.closed == 1

    def test_sessionid_conn_does_not_disconnect(self):
        client = MagicMock()
        con = _raw_conn(client)
        con.sessionid = "S1"  # borrowed session — close is local only
        con.close()
        client.disconnect.assert_not_called()
        assert con.closed == 1

    def test_context_manager(self):
        client = MagicMock()
        con = _raw_conn(client)
        with con as c:
            assert c is con
        assert con.closed == 1

    def test_commit_noop(self):
        assert _raw_conn().commit() is None


# ---------------------------------------------------------------- delegation


class TestDelegation:
    def test_execute_returns_cursor(self):
        con = _raw_conn()
        res = T.TQueryResult(row_set=T.TRowSet(
            row_desc=[], columns=[], is_columnar=True), success=True)
        con._client.sql_execute.return_value = res
        cur = con.execute("SELECT 1")
        assert list(cur) == []

    def test_execute_binds_parameters(self):
        con = _raw_conn()
        res = T.TQueryResult(row_set=T.TRowSet(
            row_desc=[], columns=[], is_columnar=True), success=True)
        con._client.sql_execute.return_value = res
        con.execute("SELECT * FROM t WHERE a = :a",
                    parameters={"a": 42})
        assert "a = 42" in con._client.sql_execute.call_args[0][1]


# ---------------------------------------------------------------- runtime udf


class TestRuntimeUdf:
    def test_no_rbc_noop(self):
        _raw_conn().register_runtime_udfs()

    def test_registers_when_rbc_set(self):
        con = _raw_conn()
        con._rbc = MagicMock()
        con.register_runtime_udfs()
        con._rbc.register.assert_called_once()

    def test_call_requires_rbc(self):
        import sys
        con = _raw_conn()
        sys.modules.pop("rbc", None)
        sys.modules.pop("rbc.heavydb", None)
        import builtins
        real_import = builtins.__import__
        def fake(name, *a, **k):
            if name.startswith("rbc"):
                raise ImportError("no rbc")
            return real_import(name, *a, **k)
        try:
            builtins.__import__ = fake
            with pytest.raises(ImportError):
                con(lambda x: x)
        finally:
            builtins.__import__ = real_import
