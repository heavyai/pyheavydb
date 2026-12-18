"""Offline unit tests for heavydb.exceptions — thrift→DBAPI translation."""
import pytest

from heavydb.thrift.ttypes import TDBException
from heavydb.exceptions import (
    DatabaseError, Error, InterfaceError, OperationalError,
    ProgrammingError, Warning, _translate_exception,
)


class TestHierarchy:
    """DB-API 2.0 inheritance contract."""

    def test_warning_is_exception(self):
        assert issubclass(Warning, Exception)

    def test_error_is_base(self):
        for exc in (InterfaceError, DatabaseError):
            assert issubclass(exc, Error)

    def test_database_branch(self):
        for exc in (OperationalError, ProgrammingError):
            assert issubclass(exc, DatabaseError)
        assert not issubclass(InterfaceError, DatabaseError)


class TestTranslate:
    def test_non_tdb_passthrough(self):
        e = ValueError("x")
        assert _translate_exception(e) is e

    def test_sql_error_becomes_programming(self):
        e = TDBException(error_msg="SQL Error: syntax near foo")
        out = _translate_exception(e)
        assert isinstance(out, ProgrammingError)
        assert "syntax near foo" in str(out)

    def test_other_tdb_becomes_error(self):
        e = TDBException(error_msg="auth failed")
        out = _translate_exception(e)
        assert type(out) is Error
        assert str(out) == "auth failed"

    def test_empty_msg(self):
        e = TDBException(error_msg="")
        out = _translate_exception(e)
        assert type(out) is Error
