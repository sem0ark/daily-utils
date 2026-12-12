import os
from pathlib import Path

import pytest
from backend.tests.audioreader.sample_pdf import build_sample_pdf


def pytest_configure(config: pytest.Config) -> None:
    config.addinivalue_line(
        "markers",
        "kokoro: needs the `tts` uv group and model weights (set RUN_KOKORO=1)",
    )


def pytest_collection_modifyitems(
    config: pytest.Config, items: list[pytest.Item]
) -> None:
    if os.environ.get("RUN_KOKORO") == "1":
        return
    skip = pytest.mark.skip(reason="real Kokoro; set RUN_KOKORO=1")
    for item in items:
        if "kokoro" in item.keywords:
            item.add_marker(skip)


@pytest.fixture(scope="session")
def sample_pdf_path(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return build_sample_pdf(tmp_path_factory.mktemp("sample") / "sample-document.pdf")
