"""Скрипты выкладки и юнит ссылаются на единую схему путей VPS: код /opt/volley, env /etc/volley/env, данные /var/lib/volley."""
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FILES = [ROOT / "deploy" / n for n in ("volley.service", "remote_setup.sh", "selftest.sh", "deploy.sh")] + [
    ROOT / "scripts" / "check_rights.sh", ROOT / "README.md"]
OLD = ("/opt/volley/.env", "/var/volley", "/var/$NAME", "$CODE/.env")


def test_no_old_layout_left():
    for f in FILES:
        text = f.read_text()
        for old in OLD:
            assert old not in text, f"{f.name}: {old}"


def test_unit_uses_system_scheme_paths():
    unit = (ROOT / "deploy" / "volley.service").read_text()
    assert "EnvironmentFile=/etc/volley/env" in unit
    assert "ReadWritePaths=/var/lib/volley" in unit
    assert "WorkingDirectory=/opt/volley" in unit and "ExecStart=/opt/volley/.venv/bin/python -m volley" in unit


def test_setup_and_selftest_use_the_same_env_and_data_paths():
    for name in ("remote_setup.sh", "selftest.sh"):
        text = (ROOT / "deploy" / name).read_text()
        assert "DATA=/var/lib/$NAME" in text, name
        assert "/etc/$NAME" in text and "/env" in text, name


def test_setup_closes_env_to_other_users_and_keeps_code_owned_by_root():
    text = (ROOT / "deploy" / "remote_setup.sh").read_text()
    assert "chmod 640" in text and "root:$NAME" in text           # env читает группа volley, остальным закрыт
    assert 'chown -R "$NAME:$NAME" "$CODE"' not in text           # код принадлежит root, как на VPS


def guard_block():
    text = (ROOT / "deploy" / "remote_setup.sh").read_text()
    start = text.index("# --- проверка VOLLEY_DB ---")
    end = text.index("# --- конец проверки VOLLEY_DB ---")
    return text[start:end]


def run_guard(tmp_path, env_text):
    env = tmp_path / "env"
    env.write_text(env_text)
    script = f'set -euo pipefail\nDATA=/var/lib/volley\nENV_FILE={env}\n{guard_block()}\necho passed\n'
    return subprocess.run(["bash", "-c", script], capture_output=True, text=True)


def test_guard_passes_only_the_data_dir_database(tmp_path):
    for ok in ("VOLLEY_DB=/var/lib/volley/state.db\n", 'VOLLEY_DB="/var/lib/volley/state.db"\n',
               "VOLLEY_BOT_TOKEN=\n  VOLLEY_DB='/var/lib/volley/state.db'\n"):
        r = run_guard(tmp_path, ok)
        assert r.returncode == 0 and "passed" in r.stdout, (ok, r.stderr)


def test_guard_refuses_old_empty_missing_or_indented_old_database(tmp_path):
    for bad in ("VOLLEY_DB=/var/volley/state.db\n", "VOLLEY_DB=\n", "VOLLEY_BOT_TOKEN=x\n",
                "  VOLLEY_DB=/var/volley/state.db\n", 'VOLLEY_DB="/var/volley/state.db"\n'):
        r = run_guard(tmp_path, bad)
        assert r.returncode != 0 and "passed" not in r.stdout, bad


def test_guard_runs_before_the_unit_is_installed_and_the_service_restarted():
    text = (ROOT / "deploy" / "remote_setup.sh").read_text()
    end = text.index("# --- конец проверки VOLLEY_DB ---")
    assert end < text.index("install -m 644") < text.index("systemctl daemon-reload") < text.index("systemctl restart")


def test_setup_does_not_hand_existing_backups_to_the_service_user():
    text = (ROOT / "deploy" / "remote_setup.sh").read_text()
    assert not re.search(r"chown[^\n]*BACKUPS", text)               # ни рекурсивно, ни отдельной строкой
    assert 'chown -R "$NAME:$NAME" "$DATA"' in text


def test_rights_script_and_readme_point_to_new_paths():
    assert "/etc/volley/env" in (ROOT / "scripts" / "check_rights.sh").read_text()
    assert "/var/lib/volley/state.db" in (ROOT / "scripts" / "check_rights.sh").read_text()
    readme = (ROOT / "README.md").read_text()
    assert "/var/lib/volley/state.db" in readme and "/etc/volley/env" in readme


def test_shell_syntax():
    for f in FILES:
        if f.suffix == ".sh":
            assert subprocess.run(["bash", "-n", str(f)]).returncode == 0, f


def _run_deploy(tmp_path, host):
    # ssh и scp подменены заглушками: пишут свои аргументы в файл, на сервер не ходят
    stubs = tmp_path / "bin"
    stubs.mkdir()
    log = tmp_path / "calls.log"
    for name in ("ssh", "scp"):
        stub = stubs / name
        stub.write_text(f'#!/bin/sh\necho "{name} $*" >> {log}\n')
        stub.chmod(0o755)
    env = {"PATH": f"{stubs}:/usr/bin:/bin", "VOLLEY_SSH_HOST": host}
    # копия без target.env: локальный deploy/target.env разработчика перезаписал бы VOLLEY_SSH_HOST
    deploy = tmp_path / "deploy"
    deploy.mkdir()
    for name in ("deploy.sh", "remote_setup.sh"):
        (deploy / name).write_text((ROOT / "deploy" / name).read_text())
    r = subprocess.run(["bash", str(deploy / "deploy.sh")], capture_output=True, text=True, env=env)
    assert r.returncode == 0, r.stderr
    return log.read_text()


def test_deploy_uses_sudo_when_not_root(tmp_path):
    # на VPS 1 вход root закрыт: ssh-пользователь обычный, remote_setup.sh (он ставит юнит и пишет в /etc) идёт через sudo
    assert "ssh vps-dev sudo -n bash /tmp/volley_setup.sh" in _run_deploy(tmp_path, "vps-dev")


def test_deploy_no_sudo_when_root(tmp_path):
    calls = _run_deploy(tmp_path, "root@1.2.3.4")
    assert "ssh root@1.2.3.4 bash /tmp/volley_setup.sh" in calls and "sudo -n" not in calls
