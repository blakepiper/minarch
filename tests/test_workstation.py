#!/usr/bin/env python3
"""Isolated integration checks; never installs packages or touches the live home."""
import fcntl
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import tomllib
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "lib/blix-settings"))
import core


def run(args, **kwargs):
    return subprocess.run(args, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=True, **kwargs)


class Sandbox(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="minarch-test-")
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.home = self.base / "home"
        self.home.mkdir()
        self.commands = self.base / "bin"
        self.commands.mkdir()
        self.env = dict(os.environ, HOME=str(self.home), XDG_CONFIG_HOME=str(self.home / ".config"),
                        XDG_STATE_HOME=str(self.home / ".local/state"), XDG_RUNTIME_DIR=str(self.base),
                        XDG_DATA_HOME=str(self.home / ".local/share"), XDG_CACHE_HOME=str(self.home / ".cache"),
                        PATH=str(self.commands) + ":" + os.environ["PATH"])

    def command(self, name, body):
        path = self.commands / name
        path.write_text("#!/usr/bin/env bash\nset -euo pipefail\n" + body)
        path.chmod(0o755)


class TerminalShell(Sandbox):
    def test_preserved_bashrc_and_existing_blesh(self):
        ble = self.base / "ble.sh"
        ble.write_text('BLE_VERSION=test\nprintf "loaded\\n"\n'
                       'ble-attach() { printf "attached\\n"; }\n')
        rc = self.base / "terminal.bashrc"
        rc.write_text((ROOT / "config/bash/terminal.bashrc").read_text().replace(
            "/usr/share/blesh/ble.sh", str(ble)))
        for existing in (False, True):
            with self.subTest(existing_blesh=existing):
                user_rc = 'PS1="custom> "\nalias retained="echo retained"\n'
                if existing:
                    user_rc += f'source "{ble}"\nble-attach\n'
                (self.home / ".bashrc").write_text(user_rc)
                result = run(["bash", "--noprofile", "--rcfile", str(rc), "-ic",
                              'printf "%s\\n" "$PS1"; retained'], env=self.env)
                self.assertEqual(result.stdout.splitlines(),
                                 ["loaded", "attached", "custom> ", "retained"])
                self.assertEqual((self.home / ".bashrc").read_text(), user_rc)

    def test_missing_user_bashrc_and_noninteractive_guard(self):
        ble = self.base / "ble.sh"
        ble.write_text('BLE_VERSION=test\nble-attach() { echo attached; }\n')
        rc = self.base / "terminal.bashrc"
        rc.write_text((ROOT / "config/bash/terminal.bashrc").read_text().replace(
            "/usr/share/blesh/ble.sh", str(ble)))
        result = run(["bash", "--noprofile", "--rcfile", str(rc), "-ic", ":"], env=self.env)
        self.assertEqual(result.stdout.strip(), "attached")
        result = run(["bash", "-c", 'source "$1"', "test", str(rc)], env=self.env)
        self.assertEqual(result.stdout, "")


class AurManifestInput(Sandbox):
    def test_child_prompts_cannot_consume_manifest_entries(self):
        repo = self.base / "repo"
        (repo / "install").mkdir(parents=True)
        (repo / "install/packages-aur").write_text(
            "# reviewed recipes\n\nfirst-package recipe-a source-a\n"
            "second-package recipe-b - # inline comment\n")
        calls = self.base / "calls"
        self.env["TEST_CALLS"] = str(calls)
        self.command("build-prompt", '''
read -r answer
printf '%s|%s|%s|%s\\n' "$1" "$2" "${3:--}" "$answer" >> "$TEST_CALLS"
''')
        run(["bash", "-euo", "pipefail", "-c", '''
source "$1/install/common.sh"
source "$1/install/packages.sh"
ROOT=$2
build_package() { build-prompt "$@"; }
install_local_packages
''', "test", str(ROOT), str(repo)], env=self.env,
            input="first-answer\nsecond-answer\n")
        self.assertEqual(calls.read_text().splitlines(),
                         ["first-package|recipe-a|source-a|first-answer",
                          "second-package|recipe-b|-|second-answer"])


class ConfigSafety(Sandbox):
    def install(self, source, target, replace=False):
        return run(["bash", "-c", 'source "$1"; install_config "$2" "$3"', "test",
                    str(ROOT / "install/common.sh"), str(source), str(target)],
                   env=dict(self.env, REPLACE_CONFIG=str(replace).lower()))

    def test_copy_preserve_backup_and_rerun(self):
        source = self.base / "source"
        source.mkdir()
        (source / ".hidden").write_text("dotfile")
        (source / "settings.conf").write_text("upstream")
        target = self.home / "config with spaces/example"
        self.install(source, target)
        self.assertEqual((target / ".hidden").read_text(), "dotfile")
        (target / "settings.conf").write_text("user")
        self.install(source, target)
        self.assertEqual((target / "settings.conf").read_text(), "user")
        self.install(source, target, replace=True)
        backups = list(target.parent.glob("example.backup.*/original/settings.conf"))
        self.assertEqual(len(backups), 1)
        self.assertEqual(backups[0].read_text(), "user")
        self.install(source, target, replace=True)
        self.assertEqual(len(list(target.parent.glob("example.backup.*"))), 1)
        self.assertFalse(list(target.parent.glob(".minarch-stage.*")))

    def test_dangling_symlink_and_file(self):
        source = self.base / "source"
        source.write_text("new")
        target = self.home / "config"
        target.symlink_to(self.home / "absent")
        self.install(source, target)
        self.assertTrue(target.is_symlink())
        self.install(source, target, replace=True)
        backup = next(self.home.glob("config.backup.*/original"))
        self.assertTrue(backup.is_symlink())
        self.assertEqual(target.read_text(), "new")

    def test_matching_helper_contents_with_wrong_mode(self):
        source = ROOT / "bin/minarch-lock"
        target = self.home / "minarch-lock"
        target.write_bytes(source.read_bytes())
        target.chmod(0o644)
        self.assertIn("Preserved:", self.install(source, target).stdout)
        self.install(source, target, replace=True)
        self.assertEqual(target.stat().st_mode, source.stat().st_mode)
        backup = next(self.home.glob("minarch-lock.backup.*/original"))
        self.assertEqual(backup.stat().st_mode & 0o777, 0o644)
        self.assertIn("Unchanged:", self.install(source, target, replace=True).stdout)

    def test_upgrade_stock_oxwm_config_preserves_custom_files(self):
        target = self.home / ".config/oxwm/config.lua"
        target.parent.mkdir(parents=True)
        current = (ROOT / "config/oxwm/config.lua").read_text()
        before_tan = (ROOT / "tests/fixtures/oxwm-before-tan.lua").read_text()
        previous_stock = "".join(line for line in before_tan.splitlines(keepends=True)
                                 if line.strip() not in {
                                     "oxwm.gaps.disable()",
                                     "oxwm.border.set_width(1)",
                                     "oxwm.border.set_focused_color(0xffffff)",
                                 })
        previous_stock = previous_stock.replace(
            "-- Use the status-block palette from the stock OXWM configuration.",
            "-- OXWM requires a color for custom status blocks. Use its default bar foreground.\n"
            "local block_foreground = 0xbbbbbb",
        )
        for color in ("0x9ece6a", "0xf7768e", "0x7aa2f7", "0x0db9d7"):
            previous_stock = previous_stock.replace(f"color = {color},", "color = block_foreground,")
        previous = "".join(line for line in previous_stock.splitlines(keepends=True)
                           if line.strip() not in {
                               "underline = true,",
                               'oxwm.key.bind({ "Mod4", "Shift" }, "Q", oxwm.quit())',
                               'oxwm.key.bind({ mod }, "T", oxwm.toggle_bar())',
                           } and '"minarch-window-zoom ' not in line)
        previous = previous.replace('set_terminal("alacritty")', 'set_terminal("st")')
        previous = previous.replace('-terminal alacritty"', '-terminal st"')
        previous = previous.replace('{ mod, "Control", "Shift" }, "minus"', '{ mod, "Shift" }, "minus"')
        previous = previous.replace('{ mod, "Control", "Shift" }, "equal"', '{ mod, "Shift" }, "equal"')
        custom = target.with_name("custom.lua")
        custom.write_text("-- user file\n")
        for stock_config in (before_tan, previous_stock, previous):
            target.write_text(stock_config)
            run([str(ROOT / "install.sh"), "--config-only"], env=self.env)
            self.assertEqual(target.read_text(), current)
            self.assertEqual(custom.read_text(), "-- user file\n")
            backups = [backup.read_text() for backup in target.parent.glob("config.lua.backup.*/original")]
            self.assertIn(stock_config, backups)

    def test_rerun_upgrades_stock_update_alias_and_keeps_gtk_preferences(self):
        bashrc = self.home / ".bashrc"
        current = (ROOT / "config/bash/bashrc").read_text()
        previous = current.replace(
            "# The terminal launcher handles ble.sh after reading this file.",
            "# Attach ble.sh after the prompt is configured, when the AUR package exists.",
        ).replace('${BASH_SOURCE[1]-} != */minarch/bashrc && ', "").replace(
            '${BASH_SOURCE[1]-} == */minarch/bashrc || ', ""
        )
        start = previous.index("if command -v yay")
        end = previous.index("if [[ -r /usr/share/bash-completion", start)
        previous = previous[:start] + "alias update='yay -Syu --noconfirm'\n" + previous[end:]
        bashrc.write_text(previous)
        gtk = self.home / ".config/gtk-3.0/settings.ini"
        gtk.parent.mkdir(parents=True)
        custom = "[Settings]\ngtk-application-prefer-dark-theme=false\n"
        gtk.write_text(custom)
        for _ in range(2):
            run([str(ROOT / "install.sh"), "--config-only"], env=self.env)
            self.assertEqual(bashrc.read_text(), current)
            self.assertEqual(gtk.read_text(), custom)
        backups = list(self.home.glob(".bashrc.backup.*/original"))
        self.assertEqual(len(backups), 1)
        self.assertEqual(backups[0].read_text(), previous)

    def test_complete_user_seed(self):
        data_home = self.home / "data with spaces"
        self.env["XDG_DATA_HOME"] = str(data_home)
        run([str(ROOT / "install.sh"), "--config-only"], env=self.env)
        run([str(ROOT / "install.sh"), "--config-only"], env=self.env)
        theme = "retrosmart-xcursor-win-ish-classic"
        icons = data_home / "icons"
        self.assertIn(f"Inherits={theme}", (icons / "default/index.theme").read_text())
        resources = (self.home / ".Xresources").read_text().splitlines()
        self.assertIn(f"Xcursor.theme: {theme}", resources)
        self.assertIn("Xcursor.size: 32", resources)
        cursors = icons / theme / "cursors"
        self.assertEqual((cursors / "left_ptr").read_bytes()[:4], b"Xcur")
        self.assertTrue(all(path.is_file() for path in cursors.iterdir()))
        self.assertTrue((self.home / ".xinitrc").is_file())
        self.assertEqual((self.home / ".config/gtk-3.0/settings.ini").read_bytes(),
                         (ROOT / "config/gtk-3.0/settings.ini").read_bytes())
        self.assertTrue((self.home / ".local/bin/minarch-hardware-hotplug").stat().st_mode & 0o111)
        self.assertTrue((self.home / ".local/bin/xsecurelock-without-picom").stat().st_mode & 0o111)
        self.assertTrue((self.home / ".local/lib/clipmenu-text-probe/xsel").stat().st_mode & 0o111)
        self.assertTrue((self.home / ".config/picom/picom.conf").is_file())
        self.assertTrue((self.home / ".config/minarch/hardware.conf").is_file())
        self.assertIn("inode/directory=thunar.desktop", (self.home / ".config/mimeapps.list").read_text())
        dunst = self.home / ".config/systemd/user/dunst.service.d/50-minarch-session.conf"
        self.assertIn("PartOf=minarch-session.target", dunst.read_text())
        self.assertTrue((self.home / ".config/fastfetch/config.jsonc").is_file())
        launcher = self.home / ".local/bin/blix-settings"
        self.assertTrue((data_home / "minarch/blix-settings/main.py").is_file())
        self.assertIn("--demo", run([str(launcher), "--help"], env=self.env).stdout)
        runtime = self.home / ".local/bin/blix-settings-apply"
        env = dict(self.env, PATH=str(runtime.parent) + ":" + self.env["PATH"])
        generated = Path(run([str(runtime), "prepare-picom"], env=env).stdout.strip())
        self.assertIn("opacity-override = true", generated.read_text())
        result = run(["bash", "--noprofile", "--rcfile", str(self.home / ".bashrc"), "-ic",
                      'printenv EDITOR VISUAL'], env=self.env)
        self.assertEqual(result.stdout.splitlines(), ["vim", "vim"])
        self.assertFalse(list(self.home.rglob("*.backup.*")))


class OfficialPackageDownloads(Sandbox):
    def test_full_upgrade_targets_only_missing_packages_and_keeps_stdin(self):
        (self.base / "install").mkdir()
        (self.base / "install/packages").write_text("xorg-server\nfirefox\nfeh\n")
        self.command("sudo", 'exec "$@"\n')
        self.command("pacman", """
if [[ $1 == -Qq ]]; then
    printf '%s' "$INSTALLED"
    exit 0
fi
read -r answer
[[ $answer == confirm ]]
echo "transaction $*"
""")
        for installed, targets in [
            ("base", "xorg-server firefox feh mesa"),
            ("xorg-server\nfirefox", "feh mesa"),
            ("xorg-server\nfirefox\nfeh\nmesa", ""),
        ]:
            with self.subTest(installed=installed):
                result = run(["bash", "-euo", "pipefail", "-c", """
source "$1/install/common.sh"
source "$1/install/packages.sh"
ROOT=$2
hardware_packages() { echo mesa; echo mesa; }
install_packages
""", "test", str(ROOT), str(self.base)], input="confirm\n",
                    env=dict(self.env, INSTALLED=installed))
                self.assertIn(("transaction -Syu --needed --color never -- " + targets).strip(),
                              result.stdout.splitlines())

    def test_unreadable_manifests_stop_before_package_changes(self):
        for stage in ("install_packages", "install_local_packages"):
            with self.subTest(stage=stage):
                result = subprocess.run(["bash", "-euo", "pipefail", "-c", """
source "$1/install/common.sh"
source "$1/install/packages.sh"
ROOT=$2
hardware_packages() { :; }
pacman() { echo base; }
install_official_packages() { echo unexpected; }
build_package() { echo unexpected; }
"$3"
""", "test", str(ROOT), str(self.base), stage], text=True, capture_output=True, env=self.env)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("Cannot read", result.stderr)
                self.assertNotIn("unexpected", result.stdout)

    def test_retry_only_retrieval_failures_and_preserve_prompts(self):
        self.command("sudo", 'exec "$@"\n')
        self.command("sleep", '[[ $1 == 5 ]]\n')
        self.command("pacman", '''
printf '%s\\n' "$*" >> "$TEST_CALLS"
echo 'Total Installed Size: 1.03 MiB'
printf 'Proceed with installation? [Y/n] ' >&2
read -r answer
[[ $answer == yes ]] || exit 9
[[ $LC_ALL == C ]] || exit 9
n=$(wc -l < "$TEST_CALLS")
case $TEST_CASE in
  ok) exit 0 ;;
  recover|sync) (( n < 2 )) || exit 0 ;;
  slow) (( n < 3 )) || exit 0
    echo 'error: Operation too slow. Less than 1 bytes/sec transferred the last 10 seconds' >&2 ;;
  conflict) echo 'error: failed to commit transaction (conflicting files)' >&2; exit 1 ;;
  signature) echo 'error: failed to commit transaction (invalid or corrupted package (PGP signature))' >&2; exit 1 ;;
  cancel) exit 130 ;;
esac
if [[ $TEST_CASE == sync ]]; then
  echo 'error: failed to synchronize all databases (failed to retrieve some files)' >&2
else
  echo 'error: failed to commit transaction (failed to retrieve some files)' >&2
fi
exit 1
''')
        for case, count, status, slow in [
            ("ok", 1, 0, False), ("recover", 2, 0, False),
            ("sync", 2, 0, False), ("slow", 3, 0, True),
            ("fail", 3, 1, False), ("conflict", 1, 1, False),
            ("signature", 1, 1, False), ("cancel", 1, 130, False),
        ]:
            with self.subTest(case=case):
                calls = self.base / case
                result = subprocess.run(["bash", "-euo", "pipefail", "-c", '''
source "$1/install/common.sh"
source "$1/install/packages.sh"
install_official_packages firefox mesa
''', "test", str(ROOT)], text=True, capture_output=True,
                    input="yes\n" * 3,
                    env=dict(self.env, TEST_CALLS=str(calls), TEST_CASE=case))
                self.assertEqual(result.returncode, status, result.stderr)
                self.assertEqual(result.stdout.count(
                    "Total Installed Size: 1.03 MiB\nProceed with installation? [Y/n] "), count)
                rows = calls.read_text().splitlines()
                self.assertEqual(len(rows), count, rows)
                normal = "-Syu --needed --color never -- firefox mesa"
                fallback = "-Syu --needed --color never --disable-download-timeout -- firefox mesa"
                self.assertEqual(rows, [normal] * (count - 1) + [fallback if slow else normal])
                if case == "fail":
                    self.assertIn("/etc/pacman.d/mirrorlist", result.stderr)


class LocalBuildCache(Sandbox):
    def setUp(self):
        super().setUp()
        self.calls = self.base / "build-calls"
        self.env["TEST_CALLS"] = str(self.calls)
        self.state = self.base / "state"
        self.stamp = self.state / "builds/xorg-server"
        self.command("sudo", 'exec "$@"\n')
        self.command("makepkg", '''
if [[ $1 == --packagelist ]]; then
  printf '%s/package.pkg.tar.zst\\n' "$PWD"
  printf '%s/xorg-server-debug-0.9.3-4-x86_64.pkg.tar.zst\\n' "$PWD"
else
  echo build >> "$TEST_CALLS"
  touch package.pkg.tar.zst
fi
''')
        self.command("pacman", '''
case $1 in
  -Q) echo 'xorg-server 0.9.3-4' ;;
  -U)
    printf '%s\\n' "$*" >> "$TEST_CALLS"
    [[ ${FAIL_INSTALL:-0} == 0 ]] || exit 1
    shift 2
    for archive; do
      [[ -f $archive ]] || exit 1
    done
    ;;
  *) exit 2 ;;
esac
''')

    def build(self, identity, fail=False):
        return subprocess.run(["bash", "-euo", "pipefail", "-c", '''
ROOT=$1 STATE=$2
source "$ROOT/install/common.sh"
source "$ROOT/install/packages.sh"
build_package xorg-server "$3"
''', "test", str(ROOT), str(self.state), identity],
            env=dict(self.env, FAIL_INSTALL=str(int(fail))), text=True, capture_output=True)

    def test_changed_same_version_reinstalls_and_legacy_stamp_expires(self):
        self.stamp.parent.mkdir(parents=True)
        self.stamp.write_text('recipe-a:- xorg-server 0.9.3-4\n')
        for identity in ['recipe-a', 'recipe-a', 'recipe-b']:
            result = self.build(identity)
            self.assertEqual(result.returncode, 0, result.stderr)
        rows = self.calls.read_text().splitlines()
        self.assertEqual(rows.count('build'), 2)
        installs = [row for row in rows if row.startswith('-U ')]
        self.assertEqual(len(installs), 2)
        self.assertTrue(all(row.startswith('-U -- ') for row in installs))
        self.assertNotIn('--needed', '\n'.join(installs))
        self.assertIn('recipe-b', self.stamp.read_text())

    def test_failed_install_keeps_stamp_and_retries(self):
        self.assertEqual(self.build('recipe-a').returncode, 0)
        previous = self.stamp.read_text()
        self.assertNotEqual(self.build('recipe-b', fail=True).returncode, 0)
        self.assertEqual(self.stamp.read_text(), previous)
        self.assertEqual(self.build('recipe-b').returncode, 0)
        self.assertIn('recipe-b', self.stamp.read_text())
        self.assertEqual(self.calls.read_text().splitlines().count('build'), 3)


class XorgTearFreeInstall(Sandbox):
    def test_only_matching_arch_release_gets_rebuilt(self):
        self.command("pacman", '''
case $1 in
  -Spdd) printf '%s\\n' "$TEST_REPO_VERSION" ;;
  -Q) printf 'xorg-server %s\\n' "$TEST_INSTALLED_VERSION" ;;
  *) exit 2 ;;
esac
''')
        for repo, installed, expect_build in [
            ("21.1.26-1", "21.1.26-1", True),
            ("21.1.26-1", "21.1.26-1.2", True),
            ("21.1.26-1", "21.1.25-2", False),
            ("21.1.26-1", "21.1.26-2", False),
            ("21.1.26-2", "21.1.26-2", False),
        ]:
            with self.subTest(repo=repo, installed=installed):
                result = run(["bash", "-euo", "pipefail", "-c", '''
ROOT=$1
source "$ROOT/install/common.sh"
source "$ROOT/install/packages.sh"
build_package() { printf 'build %s\\n' "$1"; }
install_xorg_tearfree
''', "test", str(ROOT)], env=dict(self.env, TEST_REPO_VERSION=repo,
                                  TEST_INSTALLED_VERSION=installed))
                self.assertEqual("build xorg-server" in result.stdout.splitlines(), expect_build)


class ConfigPaths(Sandbox):
    def test_installed_picom_launcher_uses_config_home_with_spaces(self):
        custom = self.home / 'custom config'
        self.env['XDG_CONFIG_HOME'] = str(custom)
        run([str(ROOT / 'install.sh'), '--config-only'], env=self.env)
        unit = (custom / 'systemd/user/minarch-picom.service').read_text()
        launcher = next(line.removeprefix('ExecStart=') for line in unit.splitlines()
                        if line.startswith('ExecStart=')).replace('%h', str(self.home))
        self.command('picom', 'printf "%s\\n" "$@"\n')
        source = custom / 'picom/picom.conf'
        source.write_text(source.read_text() + '\n# custom XDG configuration\n')
        generated = self.base / f'blix-settings-{os.getuid()}' / 'picom.conf'
        result = run([launcher], env=self.env)
        self.assertEqual(result.stdout.splitlines(), ['--config', str(generated)])
        self.assertEqual(generated.read_text(), source.read_text())
        env = dict(self.env)
        env.pop('XDG_CONFIG_HOME')
        result = run([launcher], env=env)
        self.assertEqual(result.stdout.splitlines(), ['--config', str(self.home / '.config/picom/picom.conf')])


class RetiredFiles(Sandbox):
    def setUp(self):
        super().setUp()
        self.repo = self.base / 'repo'
        (self.repo / 'install').mkdir(parents=True)
        self.original = b'old managed helper\n'
        digest = hashlib.sha256(self.original).hexdigest()
        (self.repo / 'install/retired-files').write_text(f'home .local/bin/dev {digest}\n')
        self.target = self.home / '.local/bin/dev'
        self.target.parent.mkdir(parents=True)

    def migrate(self):
        return run(['bash', '-euo', 'pipefail', '-c', '''
source "$1/install/common.sh"
source "$1/install/migrations.sh"
ROOT=$2
cleanup_retired
''', 'test', str(ROOT), str(self.repo)], env=self.env)

    def test_matching_file_retired_with_backup_and_idempotent_rerun(self):
        self.target.write_bytes(self.original)
        self.migrate()
        self.assertFalse(self.target.exists())
        backups = list(self.target.parent.glob('dev.retired.*/original'))
        self.assertEqual(len(backups), 1)
        self.assertEqual(backups[0].read_bytes(), self.original)
        self.migrate()
        self.assertEqual(len(list(self.target.parent.glob('dev.retired.*'))), 1)

    def test_modified_files_directories_and_symlinks_are_preserved(self):
        self.target.write_text('my own helper\n')
        self.assertIn('modified or unknown', self.migrate().stdout)
        self.assertEqual(self.target.read_text(), 'my own helper\n')
        self.target.unlink()
        self.target.mkdir()
        self.migrate()
        self.assertTrue(self.target.is_dir())
        self.target.rmdir()
        outside = self.base / 'outside'
        outside.write_bytes(self.original)
        self.target.symlink_to(outside)
        self.migrate()
        self.assertTrue(self.target.is_symlink())
        self.assertEqual(outside.read_bytes(), self.original)
        self.target.unlink()
        self.target.parent.rmdir()
        external_dir = self.base / 'external bin'
        external_dir.mkdir()
        (external_dir / 'dev').write_bytes(self.original)
        self.target.parent.symlink_to(external_dir, target_is_directory=True)
        self.migrate()
        self.assertEqual(self.target.read_bytes(), self.original)
        self.assertFalse(list(self.home.rglob('*.retired.*')))

    def test_cleanup_requires_explicit_installer_flag(self):
        old_config = self.home / '.config/tmux/tmux.conf'
        old_config.parent.mkdir(parents=True)
        old_config.write_text('set -g mouse on\n')
        run([str(ROOT / 'install.sh'), '--config-only'], env=self.env)
        self.assertTrue(old_config.exists())
        run([str(ROOT / 'install.sh'), '--config-only', '--cleanup-retired'], env=self.env)
        self.assertFalse(old_config.exists())
        backup = next(old_config.parent.glob('tmux.conf.retired.*/original'))
        self.assertEqual(backup.read_text(), 'set -g mouse on\n')


class HardwareProfile(Sandbox):
    def setUp(self):
        super().setUp()
        self.env.update(DISPLAY=':88', XDG_DATA_HOME=str(self.base / 'data'))
        self.calls = self.base / 'hardware-calls'
        self.outputs = self.base / 'outputs'
        self.env.update(TEST_CALLS=str(self.calls), TEST_OUTPUTS=str(self.outputs))
        self.profile = self.home / '.config/minarch/hardware.conf'
        self.profile.parent.mkdir(parents=True)
        self.profile.write_text('''keyboard_name='Board [rev.2]'
keyboard_vendor=abcd
keyboard_product=1234
keyboard_layout=gb
keyboard_options=(altwin:swap_alt_win)
keyboard_interfaces=1
mirror_output=DP-3
mirror_source=eDP-2
mirror_mode=2560x1440
mirror_rate=75
''')
        log = self.base / 'data/xorg/Xorg.88.log'
        log.parent.mkdir(parents=True)
        log.write_text('''XINPUT: Adding extended input device "Board [rev.2]" (type: KEYBOARD, id 21)
XINPUT: Adding extended input device "Board [rev.2]" (type: KEYBOARD, id 22)
XINPUT: Adding extended input device "Board revX2" (type: KEYBOARD, id 99)
''')
        self.outputs.write_text('DP-3 connected\neDP-2 connected primary\n')
        self.command('xrandr', '''
if [[ $1 == --query ]]; then cat "$TEST_OUTPUTS"; else echo "xrandr $*" >> "$TEST_CALLS"; fi
''')
        self.command('setxkbmap', 'echo "setxkbmap $*" >> "$TEST_CALLS"\n')
        self.command('xkbcomp', 'cat >/dev/null\n')
        self.command('sleep', 'exit 0\n')
        self.command('systemctl', 'echo "systemctl $*" >> "$TEST_CALLS"\n')
        self.command('udevadm', '''
if [[ $* == *subsystem-match=input* ]]; then
  printf 'SUBSYSTEM=input\nACTION=add\nID_VENDOR_ID=abcd\nID_MODEL_ID=1234\n\n'
  printf 'SUBSYSTEM=input\nACTION=add\nID_VENDOR_ID=ffff\nID_MODEL_ID=1234\n\n'
fi
if [[ $* == *subsystem-match=drm* ]]; then
  printf 'SUBSYSTEM=drm\nACTION=change\nHOTPLUG=1\n\n'
fi
''')

    def test_custom_keyboard_and_monitor_settings_on_startup_and_hotplug(self):
        run([str(ROOT / 'bin/minarch-hardware-hotplug')], env=self.env)
        rows = self.calls.read_text().splitlines()
        keyboard = 'setxkbmap -device 22 -option  -option altwin:swap_alt_win gb -print'
        monitor = 'xrandr --output DP-3 --mode 2560x1440 --rate 75 --same-as eDP-2'
        self.assertEqual(rows.count(keyboard), 2)
        self.assertEqual(rows.count(monitor), 2)
        self.assertEqual(rows, [keyboard, monitor, keyboard, monitor,
                                'systemctl --user try-reload-or-restart minarch-nightlight.service'])

    def test_missing_source_monitor_and_disabled_features(self):
        self.outputs.write_text('DP-3 connected\neDP-2 disconnected\n')
        run([str(ROOT / 'bin/minarch-hardware-hotplug'), '--once'], env=self.env)
        self.assertNotIn('xrandr', self.calls.read_text())
        self.calls.unlink()
        self.profile.write_text("keyboard_name=''\nmirror_output=''\n")
        run([str(ROOT / 'bin/minarch-hardware-hotplug')], env=self.env)
        self.assertEqual(self.calls.read_text().splitlines(), [
            'systemctl --user try-reload-or-restart minarch-nightlight.service',
        ])
        self.calls.unlink()
        self.profile.unlink()
        run([str(ROOT / 'bin/minarch-hardware-hotplug'), '--once'], env=self.env)
        self.assertFalse(self.calls.exists())

    def test_one_watcher_dispatches_input_and_brightness_events(self):
        self.command('blix-settings-apply', '''
echo "settings $*" >> "$TEST_CALLS"
if [[ $1 == display-hotplug ]]; then exit 2; fi
''')
        self.command('xprop', 'echo "xprop $*" >> "$TEST_CALLS"\n')
        self.command('udevadm', '''
echo "udevadm $*" >> "$TEST_CALLS"
printf 'SUBSYSTEM=input\nACTION=add\nDEVNAME=/dev/input/event12\n\n'
printf 'SUBSYSTEM=backlight\nACTION=change\n\n'
''')
        run([str(ROOT / 'bin/minarch-hardware-hotplug')],
            env=dict(self.env, MINARCH_BRIGHTNESS='backlight'))
        rows = self.calls.read_text().splitlines()
        watchers = [row for row in rows if row.startswith('udevadm ')]
        self.assertEqual(len(watchers), 1)
        self.assertIn('--subsystem-match=input', watchers[0])
        self.assertIn('--subsystem-match=backlight', watchers[0])
        self.assertEqual(rows.count('settings apply-input'), 1)
        self.assertTrue(any('-set _MINARCH_BRIGHTNESS refresh' in row for row in rows))

    def test_startup_forces_saved_display_and_preserves_profile_fallback(self):
        self.command("blix-settings-apply", 'echo "settings $*" >> "$TEST_CALLS"\nexit 2\n')
        run([str(ROOT / "bin/minarch-hardware-hotplug"), "--once"], env=self.env)
        rows = self.calls.read_text().splitlines()
        self.assertIn("settings display-hotplug --fresh-session", rows)
        self.assertIn("xrandr --output DP-3 --mode 2560x1440 --rate 75 --same-as eDP-2", rows)


class SavedDisplays(Sandbox):
    @staticmethod
    def display(name):
        return {"name": name, "connected": True, "modes": {"1920x1080": ["60"]},
                "preferred": "1920x1080"}

    def test_screen_size_bad_match_retries_with_room_for_native_modes(self):
        plan = {"layout": "extend", "outputs": [
            {"name": "DP-1-4-4", "enabled": True, "primary": False, "mode": "2560x1440",
             "rate": "144.00", "rotation": "normal", "scale": 1.5, "x": 0, "y": 0},
            {"name": "eDP-1", "enabled": True, "primary": True, "mode": "1920x1200",
             "rate": "60.00", "rotation": "normal", "scale": 1.5, "x": 2560, "y": 0},
        ]}
        args = core.display_args(plan)
        with patch.object(core, "command", side_effect=[
            core.SettingsError("BadMatch (RRSetScreenSize)"),
            "Screen 0: minimum 320 x 200, current 1920 x 1600, maximum 16384 x 16384",
            "",
        ]) as command:
            core.apply_display_layout(plan, args)
        self.assertEqual(command.call_count, 3)
        self.assertEqual(command.call_args_list[0].args, ("xrandr", *args))
        self.assertEqual(command.call_args_list[1].args, ("xrandr", "--current"))
        self.assertEqual(command.call_args_list[2].args, ("xrandr", "--fb", "4480x1600", *args))

    def test_portrait_scale_from_uses_unrotated_mode_dimensions(self):
        output = self.display("HDMI-1")
        plan = core.default_display([output], {"layout": "extend", "primaryRotation": "left"})
        args = core.display_args(plan)
        self.assertEqual(args[args.index("--scale-from") + 1], "1280x720")
        self.assertEqual(core.mode_size(output["preferred"], "left", 1.5), (720, 1280))

    def test_hotplug_skips_an_active_display_transaction(self):
        with patch.dict(os.environ, self.env), patch.object(core, "outputs") as outputs:
            with (core.runtime_root() / "display.lock").open("a") as lock:
                fcntl.flock(lock, fcntl.LOCK_EX)
                self.assertEqual(core.apply_saved_display(), 3)
            outputs.assert_not_called()

    def test_internal_panel_mode_preserves_scaled_desktop_geometry(self):
        output = self.display("eDP-1")
        output.update(modes={"1920x1200": ["60.00"], "1280x800": ["59.91"]}, preferred="1920x1200")
        plan = core.default_display([output], {"layout": "extend"})
        self.assertEqual(core.display_args(plan), [
            "--output", "eDP-1", "--mode", "1280x800", "--rate", "59.91",
            "--rotate", "normal", "--transform", "none", "--pos", "0x0", "--primary",
        ])

    def test_new_outputs_follow_saved_extent_in_any_connector_order(self):
        saved_output = self.display("HDMI-1")
        saved = core.default_display([saved_output], {"layout": "extend"})
        saved["outputs"][0].update(x=200, scale=1.5)
        available = [self.display("DP-1"), saved_output, self.display("DP-2")]
        restored = core.saved_display(available, saved)
        self.assertEqual({item["name"]: item["x"] for item in restored["outputs"]},
                         {"HDMI-1": 200, "DP-1": 1480, "DP-2": 2760})

    def test_fresh_session_defaults_to_150_percent_zoom(self):
        available = [self.display("HDMI-1"), self.display("DP-1")]
        with (patch.dict(os.environ, self.env),
              patch.object(core, "outputs", return_value=available),
              patch.object(core, "command") as command):
            self.assertEqual(core.apply_saved_display(fresh_session=True), 0)
            self.assertEqual(core.apply_saved_display(), 0)
            command.assert_called_once()
            args = command.call_args.args
            self.assertEqual(args.count("1280x720"), 2)
            self.assertIn("1280x0", args)

    def test_disconnect_retires_active_crtc_and_reconnect_restores_saved_layout(self):
        panel, external = self.display("eDP-1"), self.display("HDMI-1")
        saved = core.default_display([external, panel], {"layout": "extend"})
        unplugged = [dict(panel, enabled=True), dict(external, connected=False, enabled=True)]
        settled = [dict(panel, enabled=True, primary=True), dict(external, connected=False, enabled=False)]
        with (patch.dict(os.environ, self.env),
              patch.object(core, "outputs", side_effect=[unplugged, settled, settled, [external, panel]]),
              patch.object(core, "command") as command):
            core.Preferences().update("display", saved)
            self.assertEqual(core.apply_saved_display(), 0)
            args = command.call_args.args
            self.assertEqual(args[:4], ("xrandr", "--output", "HDMI-1", "--off"))
            self.assertIn("0x0", args)
            self.assertEqual(args[-1], "--primary")
            self.assertEqual(core.apply_saved_display(), 0)
            command.assert_called_once()
            self.assertEqual(core.apply_saved_display(), 0)
            self.assertEqual(command.call_count, 2)
            self.assertNotIn("--off", command.call_args.args)
            self.assertIn("1280x0", command.call_args.args)
            self.assertEqual(core.Preferences().read()["display"], saved)

    def test_disconnect_does_not_cache_a_crtc_that_remains_active(self):
        live = core.parse_outputs("""eDP-1 connected primary 1280x800+0+0
   1280x800 59.97*+
HDMI-1 disconnected 2560x1440+1280+0
""")
        with (patch.dict(os.environ, self.env), patch.object(core, "outputs", return_value=live),
              patch.object(core, "command") as command):
            for _ in range(2):
                with self.assertRaisesRegex(core.SettingsError, "did not finish"):
                    core.apply_saved_display()
            self.assertEqual(command.call_count, 2)
            self.assertEqual(command.call_args.args[:4], ("xrandr", "--output", "HDMI-1", "--off"))
            self.assertIn("59.97", command.call_args.args)
            self.assertFalse((core.runtime_root() / "display-cache.json").exists())

    def test_saved_mirror_preserves_scale(self):
        available = [self.display("HDMI-1"), self.display("DP-1")]
        saved = core.default_display(available, {"layout": "extend"})
        saved["layout"] = "mirror"
        for item in saved["outputs"]:
            item.update(scale=1.5, x=0)
        restored = core.saved_display(available, saved)
        self.assertEqual([item["scale"] for item in restored["outputs"]], [1.5, 1.5])

    def test_saved_native_mirror_uses_preferred_mode_on_a_new_connector(self):
        laptop = self.display("eDP-1")
        laptop["modes"]["1920x1200"] = ["60"]
        laptop["preferred"] = "1920x1200"
        old_monitor = self.display("DP-1")
        saved = core.default_display([laptop, old_monitor], {"layout": "extend"})
        saved.update(layout="mirror", mirror_external_native=True)
        monitor = self.display("DP-3")
        monitor["modes"]["2560x1440"] = ["144"]
        monitor["preferred"] = "2560x1440"

        plan = core.saved_display([laptop, monitor], saved)
        self.assertEqual(plan["mirror_size"], "2560x1440")
        self.assertEqual([(item["name"], item["mode"], item["primary"]) for item in plan["outputs"]],
                         [("eDP-1", "1920x1080", False), ("DP-3", "2560x1440", True)])
        args = core.display_args(plan)
        self.assertEqual(args[args.index("--scale-from") + 1], "2560x1440")
        self.assertNotIn("mirror_size", core.saved_display([laptop], saved))

    def test_fresh_x_session_reapplies_cached_layout_on_same_display(self):
        available = [self.display("HDMI-1")]
        saved = core.default_display(available, {"layout": "extend"})
        with (patch.dict(os.environ, dict(self.env, DISPLAY=":0")),
              patch.object(core, "outputs", return_value=available),
              patch.object(core, "command") as command):
            core.Preferences().update("display", saved)
            self.assertEqual(core.apply_saved_display(), 0)
            self.assertEqual(core.apply_saved_display(), 0)
            self.assertEqual(command.call_count, 1)
            self.assertEqual(core.apply_saved_display(fresh_session=True), 0)
            self.assertEqual(command.call_count, 2)
            self.assertEqual(core.apply_saved_display(), 0)
            self.assertEqual(command.call_count, 2)

    def test_saved_extend_is_independent_of_mirror_defaults(self):
        panel = self.display("eDP-1")
        external = dict(self.display("HDMI-2"), preferred="2560x1440", modes={"2560x1440": ["60"]})
        available = [panel, external]
        saved = core.default_display(available, {"layout": "extend"})
        with patch.dict(os.environ, BLIX_DISPLAY_LAYOUT="mirror", BLIX_PRIMARY_OUTPUT="eDP-1",
                        BLIX_EXTERNAL_OUTPUT="HDMI-2"):
            self.assertEqual(core.saved_display(available, saved), saved)

    def test_restore_preview_and_hotplug_use_same_profile(self):
        config = self.home / ".config/minarch"
        config.mkdir(parents=True)
        (config / "hardware.conf").write_text("mirror_source=eDP-1\nmirror_output=DP-2\n"
                                              "mirror_mode=1920x1080\nmirror_rate=60\n")
        self.command("python3", 'env | grep "^BLIX_" | sort\n')
        self.command("blix-settings-apply", 'env | grep "^BLIX_" | sort\n')
        env = dict(self.env, DISPLAY=":101")
        gui = run([ROOT / "bin/blix-settings"], env=env).stdout
        hotplug = run([ROOT / "bin/minarch-hardware-hotplug", "--once"], env=env).stdout
        self.assertIn("BLIX_EXTERNAL_OUTPUT=DP-2", gui)
        self.assertEqual(gui, hotplug)

    def test_scaled_mirror_round_trip(self):
        available = [self.display("DP-1"), dict(self.display("DP-2"), preferred="3840x2160",
                                                modes={"3840x2160": ["60"]})]
        plan = core.default_display(available, {"layout": "extend"})
        plan["layout"] = "mirror"
        first, second = plan["outputs"]
        first.update(scale=1)
        second.update(scale=2, x=0)
        self.assertEqual(core.mirror_geometry(plan["outputs"]), "1920x1080")
        self.assertEqual(core.saved_display(available, plan), plan)
        second.update(x=1920)
        self.assertIsNone(core.mirror_geometry(plan["outputs"]))


class SettingsInteraction(unittest.TestCase):
    def setUp(self):
        try:
            import ui
        except (ImportError, ValueError) as error:
            self.skipTest(f"GTK unavailable: {error}")
        self.ui = ui

    def test_close_drains_mute_and_nightlight_after_older_write(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Event
        gate = Event()
        calls = []
        with ThreadPoolExecutor(max_workers=1) as writes:
            window = Mock(closed=False, syncing=False, writes=writes, nightlight_timer=None,
                          nightlight_pending=(True, 75), radio_timer=None, slider_commands={},
                          pending_sliders={}, slider_versions={}, dialogs=[], radios={}, preview=None)
            window.apply_nightlight.side_effect = lambda *values: calls.append(values)
            writes.submit(lambda: (gate.wait(2), calls.append("older")))
            self.ui.Window.defer_slider(window, "source-mute", lambda: calls.append("obsolete"))
            self.ui.Window.defer_slider(window, "source-mute", lambda: calls.append("mute"))
            self.ui.Window.close_window(window)
            gate.set()
        self.assertEqual(calls, ["older", (True, 75), "mute"])

    def test_bluetooth_notifications_coalesce_and_one_query_at_a_time(self):
        window = Mock(closed=False, page="bluetooth", radio_timer=None, refreshing=set())
        with patch.object(self.ui.GLib, "timeout_add", return_value=1) as timer:
            for _ in range(100):
                self.ui.Window.radio_changed(window, "bluetooth")
            timer.assert_called_once()
            timer.call_args.args[1]()
            window.refresh.assert_called_once()
        radio = window.get_radio.return_value
        window.demo = window.preview = None
        window.dialogs = []
        window.revisions = {}
        window.refresh_bluetooth.side_effect = lambda device: self.ui.Window.refresh_bluetooth(window, device)
        for _ in range(10):
            self.ui.Window.refresh(window)
        radio.snapshot_async.assert_called_once()
        radio.snapshot_async.call_args.args[0]({"adapters": [], "devices": []})
        window.radio_changed.assert_called_once_with("bluetooth")

    def test_bluetooth_snapshot_uses_async_dbus_reply(self):
        try:
            import radios
        except (ImportError, ValueError) as error:
            self.skipTest(f"Radio bindings unavailable: {error}")
        radio = radios.Bluetooth.__new__(radios.Bluetooth)
        radio.bus = Mock()
        radio.closed = False
        radio.scanning = None
        done, failed = Mock(), Mock()
        radio.snapshot_async(done, failed)
        done.assert_not_called()
        request = radio.bus.call_async.call_args.args
        self.assertEqual(request[3], "GetManagedObjects")
        request[6]({"/adapter": {"org.bluez.Adapter1": {"Powered": True}}})
        self.assertTrue(done.call_args.args[0]["adapters"][0]["powered"])
        failed.assert_not_called()


class InputAndPowerSettings(Sandbox):
    def test_identical_mice_have_distinct_controls_and_saved_values(self):
        listing = "Mouse id=7 [slave pointer]\nMouse id=9 [slave pointer]"
        props = "  Device Product ID (1): 1, 2\n  libinput Accel Speed (2): 0.0"
        with patch.object(core, "command", side_effect=[listing, props, props]):
            first, second = core.input_devices()
        self.assertNotEqual(first["key"], second["key"])
        self.assertNotEqual(first["name"], second["name"])
        with (patch.dict(os.environ, self.env), patch.object(core, "set_input") as apply,
              patch.object(core, "input_devices", return_value=[first, second]) as devices):
            settings = core.Preferences()
            settings.update_input_device(first["legacy_key"], {"speed": 0.1})
            core.apply_input_preferences()
            apply.assert_not_called()
            devices.return_value = [first]
            core.apply_input_preferences()
            apply.assert_called_once_with(first, {"speed": 0.1})
            apply.reset_mock()
            devices.return_value = [first, second]
            settings.update_input_device(second["key"], {"speed": 0.5}, second["legacy_key"])
            core.apply_input_preferences()
            apply.assert_called_once_with(second, {"speed": 0.5})

    def test_updating_one_device_keeps_other_devices_saved(self):
        settings = self.home / "settings.json"
        first, second = core.Preferences(settings), core.Preferences(settings)
        first.update_input_device("mouse", {"speed": 0.5})
        second.update_input_device("touchpad", {"tapping": False})
        first.update_input_device("mouse", None)
        self.assertEqual(second.read()["input_devices"], {"touchpad": {"tapping": False}})

    def test_invalid_input_settings_are_rejected_before_writing_any_property(self):
        with patch.object(core, "command") as command:
            with self.assertRaises(core.SettingsError):
                core.set_input({"id": "1"}, {"speed": 0.5, "natural": "yes"})
            command.assert_not_called()

    def test_legacy_dpms_delay_is_clamped_when_reapplied(self):
        with patch.dict(os.environ, self.env), patch.object(core, "command") as command:
            core.Preferences().update("blank_seconds", 86400)
            core.apply_session_preferences()
            self.assertEqual(command.call_args.args, ("xset", "dpms", 0, 0, 65535))


class Screenshots(Sandbox):
    def setUp(self):
        super().setUp()
        self.clipboard = self.base / "clipboard"
        self.clipboard.write_bytes(b"previous contents")
        self.env["TEST_CLIPBOARD"] = str(self.clipboard)
        self.command("maim", '''
if [[ ${CANCEL:-0} != 0 ]]; then
  echo 'Selection was cancelled by keystroke or right-click.' >&2
  exit 1
fi
printf "\\211PNG\\r\\n\\032\\nexact-png-payload" > "${@: -1}"
''')
        self.command("xclip", 'cp -- "${@: -1}" "$TEST_CLIPBOARD"\n')
        self.command("xprop", 'echo "_NET_ACTIVE_WINDOW(WINDOW): window id # 0x123"\n')

    def test_success_exact_clipboard_and_unique_names(self):
        files = []
        for mode in [[], ["--full"], ["--window"]]:
            result = run([str(ROOT / "bin/screenshot-region"), *mode], env=self.env)
            file = Path(result.stdout.strip())
            self.assertTrue(file.exists())
            self.assertEqual(file.read_bytes(), self.clipboard.read_bytes())
            self.assertEqual(file.stat().st_mode & 0o777, 0o600)
            files.append(file)
        self.assertEqual(len(set(files)), 3)

    def test_cancel_preserves_clipboard(self):
        run([str(ROOT / "bin/screenshot-region")], env=dict(self.env, CANCEL="1"))
        self.assertEqual(self.clipboard.read_bytes(), b"previous contents")
        self.assertEqual(list((self.home / "Pictures/Screenshots").iterdir()), [])

    def test_empty_output_rejected(self):
        self.command("maim", 'touch "${@: -1}"\n')
        result = subprocess.run([str(ROOT / "bin/screenshot-region")], env=self.env, capture_output=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.clipboard.read_bytes(), b"previous contents")

    def test_shortcut_reports_capture_failure_but_not_cancellation(self):
        notifications = self.base / "notifications"
        self.env["TEST_NOTIFICATIONS"] = str(notifications)
        self.command("notify-send", 'printf "%s\\n" "$@" >> "$TEST_NOTIFICATIONS"\n')
        shortcut = [str(ROOT / "bin/minarch-notify-failure"), "Screenshot failed",
                    str(ROOT / "bin/screenshot-region")]
        run(shortcut, env=dict(self.env, CANCEL="1"))
        self.assertFalse(notifications.exists())
        self.command("maim", 'echo "could not read display" >&2\nexit 1\n')
        result = subprocess.run(shortcut, env=self.env, text=True, capture_output=True)
        self.assertEqual(result.returncode, 1)
        self.assertIn("could not read display", result.stderr)
        self.assertEqual(notifications.read_text().splitlines()[-2:],
                         ["Screenshot failed", "could not read display"])


class PowerMenu(Sandbox):
    def setUp(self):
        super().setUp()
        self.env["TEST_QUEUE"] = str(self.base / "queue")
        self.env["TEST_ACTIONS"] = str(self.base / "actions")
        self.command("dmenu", '''cat >/dev/null
[[ -s $TEST_QUEUE ]] || exit 1
head -1 "$TEST_QUEUE"
sed -i '1d' "$TEST_QUEUE"
''')
        for name in ["minarch-lock", "systemctl", "xdotool", "xset"]:
            self.command(name, 'printf "%s %s\\n" "$(basename "$0")" "$*" >> "$TEST_ACTIONS"\n')

    def select(self, *choices):
        (self.base / "queue").write_text("\n".join(choices) + ("\n" if choices else ""))
        run([str(ROOT / "bin/control-menu")], env=self.env)
        actions = self.base / "actions"
        return actions.read_text() if actions.exists() else ""

    def test_cancel_and_confirmation(self):
        self.assertEqual(self.select(), "")
        self.assertEqual(self.select("Reboot", "No"), "")
        self.assertEqual(self.select("Power Off"), "")
        self.assertIn("systemctl reboot", self.select("Reboot", "Yes"))

    def test_suspend_locks_before_request(self):
        self.assertEqual(self.select("Suspend").splitlines(), ["minarch-lock ", "systemctl suspend"])

    def test_logout_native_quit_binding(self):
        self.assertIn("xdotool key --clearmodifiers alt+shift+q", self.select("Log Out", "Yes"))


class HardwareSelection(Sandbox):
    def test_vendor_gpu_and_optional_backlight(self):
        sysroot = self.base / "sys"
        gpu = sysroot / "bus/pci/devices/device"
        gpu.mkdir(parents=True)
        (gpu / "class").write_text("0x030000\n")
        (gpu / "vendor").write_text("0x1002\n")
        cpuinfo = self.base / "cpuinfo"
        cpuinfo.write_text("vendor_id : AuthenticAMD\n")
        args = ["bash", "-c", 'source "$1"; hardware_packages "$2" "$3"', "test",
                str(ROOT / "install/hardware.sh"), str(sysroot), str(cpuinfo)]
        self.assertEqual(set(run(args, env=self.env).stdout.splitlines()), {"amd-ucode", "mesa"})
        backlight = sysroot / "class/backlight/panel"
        backlight.mkdir(parents=True)
        (backlight / "brightness").write_text("50\n")
        self.assertIn("brightnessctl", run(args, env=self.env).stdout)
        (gpu / "vendor").write_text("0x10de\n")
        self.command("pacman", "exit 0\n")
        self.assertNotIn("mesa", run(args, env=self.env).stdout)
        self.command("pacman", "exit 1\n")
        self.assertIn("mesa", run(args, env=self.env).stdout)
        cpuinfo.write_text("vendor_id : GenuineIntel\n")
        self.assertIn("intel-ucode", run(args, env=self.env).stdout)
        (gpu / "vendor").write_text("0x8086\n")
        (gpu / "device").write_text("0x3ea0\n")
        self.assertTrue({"intel-media-driver", "libva-utils"} <= set(run(args, env=self.env).stdout.splitlines()))
        (gpu / "device").write_text("0x1234\n")
        self.assertNotIn("intel-media-driver", run(args, env=self.env).stdout)


class GreeterSetup(Sandbox):
    def test_greeter_configuration_requires_login_and_starts_x(self):
        config = tomllib.loads((ROOT / "etc/greetd/minarch.toml").read_text())
        self.assertNotIn("initial_session", config)
        self.assertEqual(config["terminal"]["vt"], 1)
        self.assertEqual(config["default_session"]["user"], "greeter")
        self.assertIn("--cmd /usr/bin/startx", config["default_session"]["command"])

    def test_conflicting_display_manager_is_rejected(self):
        args = ["bash", "-euc", '''
source "$1/install/common.sh"
source "$1/install/system.sh"
check_greetd_conflicts
''', "test", str(ROOT)]
        self.command("systemctl", 'echo greetd.service\n')
        run(args, env=self.env)
        self.command("systemctl", 'echo lightdm.service\n')
        result = subprocess.run(args, env=self.env, text=True, capture_output=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Display manager already configured: lightdm.service", result.stderr)


class SessionStartup(Sandbox):
    def test_requires_real_lock_inhibitor(self):
        # Isolate .xinitrc itself too: skip host xinit hooks and sysfs battery
        # discovery by retaining only the post-discovery session setup portion.
        script = (ROOT / "config/session/xinitrc").read_text()
        script = "#!/usr/bin/env bash\n" + script[script.index('if [[ -z ${XDG_SESSION_ID:-}'):]
        session = self.base / "session"
        session.write_text(script)
        self.env["XDG_SESSION_ID"] = "test-session"
        self.env['XDG_CONFIG_HOME'] = str(self.home / 'custom config')
        self.env['XDG_DATA_HOME'] = str(self.home / 'custom data')
        self.env.pop('XDG_CACHE_HOME', None)
        imported = self.base / 'imported-env'
        self.env['TEST_IMPORTED'] = str(imported)
        self.command("systemctl", '''
if [[ $* == *MainPID* ]]; then echo 1234; fi
if [[ ${2:-} == import-environment ]]; then
  printf '%s\\n' "$*" "$XDG_CONFIG_HOME" "$XDG_DATA_HOME" "$XDG_CACHE_HOME" > "$TEST_IMPORTED"
fi
''')
        self.command("busctl", "echo '{\"data\":[[[\"sleep\",\"xss-lock\",\"lock\",\"delay\",1000,1234]]]}'\n")
        calls = self.base / "settings-calls"
        self.env["TEST_CALLS"] = str(calls)
        self.command("blix-settings-apply", 'echo "$*" >> "$TEST_CALLS"\n')
        self.command("oxwm", 'echo "wm-started"\n')
        self.assertIn("wm-started", run(["bash", str(session)], env=self.env).stdout)
        self.assertEqual(calls.read_text().splitlines(), ["apply-session"])
        imported_lines = imported.read_text().splitlines()
        self.assertTrue({'XDG_CONFIG_HOME', 'XDG_DATA_HOME', 'XDG_STATE_HOME', 'XDG_CACHE_HOME'}
                        <= set(imported_lines[0].split()))
        self.assertEqual(imported_lines[1:], [self.env['XDG_CONFIG_HOME'],
                         self.env['XDG_DATA_HOME'], str(self.home / '.cache')])
        self.command("busctl", "echo '{\"data\":[[]]}'\n")
        self.command("systemctl", 'if [[ $* == *MainPID* ]]; then echo 1234; elif [[ $* == *is-active* ]]; then exit 1; fi\n')
        result = subprocess.run(["bash", str(session)], env=self.env, text=True, capture_output=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertNotIn("wm-started", result.stdout)


class NightLight(Sandbox):
    def test_one_shot_temperature_and_reset(self):
        runtime = ROOT / "lib/blix-settings/main.py"
        calls = self.base / "gamma-calls"
        self.env["TEST_CALLS"] = str(calls)
        self.command("gammastep", 'printf "%s\\n" "$*" >> "$TEST_CALLS"\n')
        preferences = self.home / ".config/blix/settings.json"
        preferences.parent.mkdir(parents=True)
        for enabled in (True, False):
            preferences.write_text(json.dumps({"nightlight": {"enabled": enabled, "intensity": 50}}))
            run([sys.executable, str(runtime), "--runtime", "nightlight"],
                env=dict(self.env, PYTHONDONTWRITEBYTECODE="1"))
        self.assertEqual(calls.read_text().splitlines(), ["-m randr -P -O 4500", "-m randr -x"])


class RepositoryPolicy(unittest.TestCase):
    def test_manifest_and_firefox(self):
        packages = {line.split("#")[0].strip() for line in (ROOT / "install/packages").read_text().splitlines()}
        self.assertTrue({"openai-codex", "firefox-ublock-origin", "xsecurelock", "xss-lock",
                         "greetd", "greetd-tuigreet", "bluez", "bluez-utils"} <= packages)
        self.assertIn("git", packages)
        self.assertNotIn("lazygit", packages)
        banned = {"blueman", "cups", "avahi", "networkmanager", "wl-clipboard", "sddm", "gnome-keyring"}
        self.assertFalse(banned & packages)
        self.assertTrue({"picom", "fastfetch", "xorg-xkbcomp"} <= packages)
        policies = json.loads((ROOT / "etc/firefox/policies/policies.json").read_text())["policies"]
        self.assertEqual(policies["AIControls"]["Default"], {"Value": "blocked", "Locked": True})
        self.assertEqual(policies["EnableTrackingProtection"]["Category"], "strict")
        self.assertTrue(policies["Preferences"]["privacy.globalprivacycontrol.enabled"]["Value"])
        self.assertTrue(policies["DisableTelemetry"])
        self.assertTrue(policies["DisableFirefoxStudies"])
        self.assertFalse(policies["SearchSuggestEnabled"])
        self.assertFalse(policies["NetworkPrediction"])
        self.assertEqual(policies["HttpsOnlyMode"], "enabled")
        extensions = policies["ExtensionSettings"]
        self.assertEqual(set(extensions), {"enhancerforyoutube@maximerf.addons.mozilla.org"})
        for guid, settings in extensions.items():
            self.assertEqual(settings["installation_mode"], "normal_installed")
            self.assertEqual(settings["install_url"],
                             f"https://addons.mozilla.org/firefox/downloads/latest/{guid}/latest.xpi")
        # Hardening must retain Firefox's built-in security mechanisms.
        for key in ["DisableAppUpdate", "DisableSystemAddonUpdate", "DisableFormHistory",
                    "PasswordManagerEnabled", "OfferToSaveLogins", "AutofillAddressEnabled",
                    "AutofillCreditCardEnabled", "SanitizeOnShutdown", "Cookies"]:
            self.assertNotIn(key, policies)
        for key in ["xpinstall.signatures.required", "browser.safebrowsing.malware.enabled",
                    "browser.safebrowsing.phishing.enabled"]:
            self.assertNotIn(key, policies["Preferences"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
