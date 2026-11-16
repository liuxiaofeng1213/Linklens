import subprocess
import sys

import pytest
from pydantic import ValidationError

from app.applications.linklens.infra.apk_config import APKSettings, PROJECT_ROOT


def test_relative_workspace_is_anchored_to_project(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    settings = APKSettings(_env_file=None, workspace_root="workspace/apks")
    assert settings.workspace_root == PROJECT_ROOT / "workspace" / "apks"


@pytest.mark.parametrize("kwargs", [
    {"mcp_host": "0.0.0.0"}, {"max_concurrent": 0},
    {"mcp_port": 0}, {"mcp_port": 65536},
])
def test_invalid_configuration(kwargs):
    with pytest.raises(ValidationError):
        APKSettings(_env_file=None, **kwargs)


def test_custom_service_port_and_timeout():
    settings = APKSettings(_env_file=None, mcp_port=8766, total_timeout=120)
    assert settings.mcp_host == "127.0.0.1"
    assert settings.mcp_port == 8766
    assert settings.total_timeout == 120


def test_apk_import_does_not_load_model_settings():
    result = subprocess.run(
        [sys.executable, "-c", "import sys; import app.applications.linklens.tools.mcp_server; assert 'app.applications.linklens.infra.config' not in sys.modules"],
        capture_output=True, text=True, timeout=20,
    )
    assert result.returncode == 0, result.stderr
