"""The Streamlit UI, driven headless with Streamlit's AppTest: the privacy banner, the
experimental CL001 checkbox, the Benefit text, and what the public deployment turns off."""

from importlib.resources import files

import pytest

pytest.importorskip("streamlit")
from streamlit.testing.v1 import AppTest  # noqa: E402

APP = str(files("costlint").joinpath("app.py"))


@pytest.fixture
def local(monkeypatch):
    monkeypatch.delenv("COSTLINT_CLOUD_MODE", raising=False)
    monkeypatch.delenv("STREAMLIT_SHARING_MODE", raising=False)
    at = AppTest.from_file(APP, default_timeout=60)
    at.run()
    return at


@pytest.fixture
def cloud(monkeypatch):
    monkeypatch.setenv("COSTLINT_CLOUD_MODE", "1")
    at = AppTest.from_file(APP, default_timeout=60)
    at.run()
    return at


def _info_text(at):
    return " ".join(str(i.value) for i in at.info)


def _scan(at):
    next(b for b in at.button if b.key == "scan_code").click().run()
    return sorted({e.label.split(" ")[0] for e in at.expander if e.label.startswith("CL0")})


def test_local_banner_says_code_stays_local(local):
    text = _info_text(local)
    assert "Running locally" in text
    assert "public demo sandbox" not in text


def test_cloud_banner_says_public_sandbox(cloud):
    text = _info_text(cloud)
    assert "public demo sandbox" in text
    assert "Running locally" not in text


def test_cl001_is_off_until_the_checkbox_is_ticked(local):
    box = next(c for c in local.sidebar.checkbox if "CL001" in c.label)
    assert box.value is False
    assert _scan(local) == ["CL002", "CL003", "CL004"]
    next(c for c in local.sidebar.checkbox if "CL001" in c.label).check().run()
    assert _scan(local) == ["CL001", "CL002", "CL003", "CL004"]


def test_findings_show_their_benefit(local):
    _scan(local)
    findings = [e for e in local.expander if e.label.startswith("CL0")]
    assert findings
    for exp in findings:
        assert any("Benefit of fixing" in str(m.value) for m in exp.markdown), exp.label


def test_cloud_turns_off_folder_scan_and_live_patching(cloud):
    assert not [b for b in cloud.button if b.key == "scan_folder"]
    assert not [c for c in cloud.sidebar.checkbox if "Dry-Run" in c.label]
    assert not cloud.exception
