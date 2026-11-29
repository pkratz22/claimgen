"""Shared test setup."""
import pytest

import table_sets


@pytest.fixture(scope="session", autouse=True)
def no_local_tables(tmp_path_factory):
    """Test the bundled tables, whatever this computer's local_tables/ folder holds."""
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(table_sets, "LOCAL", tmp_path_factory.mktemp("local_tables"))
        yield
