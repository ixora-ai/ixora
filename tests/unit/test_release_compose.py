"""deploy/compose.yaml and deploy/example.env hold the facts the install docs rely on."""

from __future__ import annotations

from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
COMPOSE_TEXT = (ROOT / "deploy/compose.yaml").read_text()
COMPOSE = yaml.safe_load(COMPOSE_TEXT)
EXAMPLE_ENV = (ROOT / "deploy/example.env").read_text()
INSTALL_SH = (ROOT / "deploy/install.sh").read_text()
INSTALL_PS1 = (ROOT / "deploy/install.ps1").read_text()
SETUP_MD = (ROOT / "deploy/setup.md").read_text()


def test_project_services_and_volumes() -> None:
    assert COMPOSE["name"] == "ixora"
    assert set(COMPOSE["services"]) == {"db", "api", "ui"}
    # `db-data`, not the 0.7 preview's `pgdata`: a v1 start never mounts the
    # preview database volume (`ixora_pgdata`).
    assert set(COMPOSE["volumes"]) == {"db-data", "ixora-data"}
    assert COMPOSE["services"]["db"]["volumes"] == ["db-data:/var/lib/postgresql"]
    assert COMPOSE["services"]["api"]["volumes"] == ["ixora-data:/data"]
    assert "pgdata" not in COMPOSE_TEXT


def test_images_carry_the_release_tag_placeholder() -> None:
    # docker-images.yml replaces the placeholder with the release tag.
    for service, image in (("api", "ixora-api"), ("ui", "ixora-ui")):
        assert COMPOSE["services"][service]["image"] == (
            f"ghcr.io/ixora-ai/{image}:${{IXORA_VERSION:-__IXORA_VERSION__}}"
        )


def test_db_pass_is_required() -> None:
    required = "${DB_PASS:?Set DB_PASS in .env}"
    assert COMPOSE["services"]["db"]["environment"]["POSTGRES_PASSWORD"] == required
    assert COMPOSE["services"]["api"]["environment"]["DB_PASS"] == required
    assert "\nDB_PASS=\n" in EXAMPLE_ENV


def test_ports_publish_on_loopback_by_default() -> None:
    ports = {name: svc["ports"] for name, svc in COMPOSE["services"].items()}
    assert ports["db"] == ["127.0.0.1:${IXORA_DB_PORT:-15432}:5432"]
    assert ports["api"] == [
        "${IXORA_PUBLISH_ADDRESS:-127.0.0.1}:${IXORA_API_PORT:-18000}:8000"
    ]
    assert ports["ui"] == [
        "${IXORA_PUBLISH_ADDRESS:-127.0.0.1}:${IXORA_UI_PORT:-13000}:3000"
    ]


def test_ui_learns_the_api_host_port() -> None:
    ui_env = COMPOSE["services"]["ui"]["environment"]
    assert ui_env["IXORA_API_PORT"] == "${IXORA_API_PORT:-18000}"


def test_api_wiring() -> None:
    api = COMPOSE["services"]["api"]
    assert api["command"] == "uvicorn app.main:app --host 0.0.0.0 --port 8000"
    assert api["env_file"] == ".env"
    assert api["environment"]["DB_HOST"] == "db"
    assert api["environment"]["IXORA_AUTH"] == "token"
    # Boot migrations run before /health answers; the UI waits for a healthy API.
    assert api["healthcheck"]["start_period"] == "300s"
    assert COMPOSE["services"]["ui"]["depends_on"] == {
        "api": {"condition": "service_healthy"}
    }


def test_example_env_names_only_keys_compose_reads() -> None:
    keys = {
        line.lstrip("# ").split("=", 1)[0]
        for line in EXAMPLE_ENV.splitlines()
        if "=" in line and line.lstrip("# ").split("=", 1)[0].isupper()
    }
    assert keys == {
        "DB_PASS",
        "IXORA_API_PORT",
        "IXORA_UI_PORT",
        "IXORA_DB_PORT",
        "IXORA_PUBLISH_ADDRESS",
        "IXORA_VERSION",
        "IXORA_SCHEDULER",
        "IXORA_DB_IMAGE",
    }
    # Every key but IXORA_SCHEDULER (read by the API through env_file) is a
    # compose variable.
    for key in keys - {"IXORA_SCHEDULER"}:
        assert f"${{{key}" in COMPOSE_TEXT, key


def test_install_scripts_carry_no_release_tag() -> None:
    # One script serves every release: it asks GitHub for the latest stable
    # release, or takes the tag from --version. The workflow uploads it as is.
    for script in (INSTALL_SH, INSTALL_PS1):
        assert "__IXORA_VERSION__" not in script
        assert "/releases/latest" in script
        assert "/releases/download/$" in script


def test_install_scripts_run_nothing_when_cut_off() -> None:
    # All code is in functions and the last line starts it, so a download that
    # stops partway (`curl | sh`, `irm | iex`) runs nothing.
    assert INSTALL_SH.rstrip().splitlines()[-1] == 'main "$@"'
    assert INSTALL_PS1.rstrip().splitlines()[-1] == "Install-Ixora @args"


def test_install_scripts_match_the_compose_file() -> None:
    # The scripts read the installed tag back from the image line, write into
    # the empty DB_PASS line, and name the default ports and the admin command.
    for script in (INSTALL_SH, INSTALL_PS1):
        for port in ("18000", "13000", "15432"):
            assert port in script
        assert "python -m auth invite admin --role admin" in script.replace("', '", " ")
        assert "--wait" in script
    assert r"ixora-api:\${IXORA_VERSION:-" in INSTALL_SH
    assert 'sed "s/^DB_PASS=\\$/' in INSTALL_SH
    assert "$_ -eq 'DB_PASS='" in INSTALL_PS1


def test_setup_instructions_match_the_compose_file() -> None:
    # deploy/setup.md gives a coding agent the same steps as the scripts.
    for port in ("18000", "13000", "15432"):
        assert port in SETUP_MD
    assert "python -m auth invite admin --role admin" in SETUP_MD
    assert "docker compose up -d --wait" in SETUP_MD
    assert 'sed "s/^DB_PASS=$/' in SETUP_MD
    assert "ixora_db-data" in SETUP_MD
    # The CLI range of the scripts and of the instructions is one string.
    assert "'@ibm/ixora@1.0.0-0 - 1'" in SETUP_MD
    assert 'CLI_PACKAGE="@ibm/ixora@1.0.0-0 - 1"' in INSTALL_SH


def test_install_scripts_never_poll_a_port() -> None:
    # Readiness comes from `compose up --wait`. A host health poll of a local
    # port can look like a port scan to endpoint security tools.
    for script in (INSTALL_SH, INSTALL_PS1, SETUP_MD):
        for probe in ("/health", "nc -z", "Test-NetConnection", "/dev/tcp"):
            assert probe not in script


def test_release_workflow_publishes_the_install_assets() -> None:
    workflow = (ROOT / ".github/workflows/docker-images.yml").read_text()
    assert (
        "cp deploy/example.env deploy/install.sh deploy/install.ps1 deploy/setup.md release-assets/"
        in workflow
    )
    assert (
        "sha256sum compose.yaml example.env install.sh install.ps1 setup.md > SHA256SUMS"
        in workflow
    )
