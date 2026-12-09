from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import call, patch

from PIL import Image

import wifi_share


class ProcessExecutionTests(unittest.TestCase):
    def test_execute_sets_timeout_and_returns_stdout(self):
        completed = subprocess.CompletedProcess(
            args=["tool"],
            returncode=0,
            stdout="result\n",
            stderr="",
        )

        with patch.object(wifi_share.subprocess, "run", return_value=completed) as run:
            self.assertEqual(wifi_share.execute(["tool", "argument"]), "result\n")

        self.assertEqual(run.call_args.kwargs["timeout"], wifi_share.COMMAND_TIMEOUT_SECONDS)
        self.assertEqual(run.call_args.args[0], ["tool", "argument"])

    def test_execute_reports_missing_command(self):
        with patch.object(
            wifi_share.subprocess,
            "run",
            side_effect=FileNotFoundError,
        ):
            with self.assertRaisesRegex(
                wifi_share.ProcessError,
                "Required command not found: nmcli",
            ):
                wifi_share.execute(["nmcli", "connection", "show"])

    def test_execute_reports_timeout(self):
        timeout = subprocess.TimeoutExpired(cmd=["slow-tool"], timeout=30)

        with patch.object(wifi_share.subprocess, "run", side_effect=timeout):
            with self.assertRaisesRegex(
                wifi_share.ProcessError,
                "Command timed out after 30 seconds: slow-tool",
            ):
                wifi_share.execute(["slow-tool"])

    def test_execute_reports_other_os_errors(self):
        with patch.object(
            wifi_share.subprocess,
            "run",
            side_effect=PermissionError("denied"),
        ):
            with self.assertRaisesRegex(
                wifi_share.ProcessError,
                "Could not run protected-tool: denied",
            ):
                wifi_share.execute(["protected-tool"])


class QrPayloadTests(unittest.TestCase):
    def test_secured_network_payload_escapes_reserved_characters(self):
        payload = wifi_share.create_QR_string(
            ssid='Cafe: guest; "5G"',
            password=r"pass\word,one",
        )

        self.assertEqual(
            payload,
            r"WIFI:T:WPA;S:Cafe\: guest\; \"5G\";P:pass\\word\,one;;",
        )

    def test_open_network_payload_uses_nopass(self):
        self.assertEqual(
            wifi_share.create_QR_string(ssid="Public Wi-Fi"),
            "WIFI:T:nopass;S:Public Wi-Fi;;",
        )


class ImageRenderingTests(unittest.TestCase):
    def test_png_round_trip_uses_pillow(self):
        payload = wifi_share.create_QR_string(ssid="Synthetic Wi-Fi", password="test-only")
        qr = wifi_share.create_QR_object(payload)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "wifi.png"
            qr.make_image(fill_color="black", back_color="white").save(path)
            with Image.open(path) as image:
                image.load()
                self.assertEqual(image.format, "PNG")
                self.assertEqual(image.width, image.height)
                self.assertGreater(image.width, 0)
                self.assertEqual(image.getpixel((0, 0)), 255)


class ImageFilenameTests(unittest.TestCase):
    def test_filename_is_safe_on_all_supported_platforms(self):
        self.assertEqual(
            wifi_share.sanitize_filename("  Cafe:5G/guest?  "),
            "Cafe_5G_guest_",
        )
        self.assertEqual(wifi_share.sanitize_filename("CON"), "_CON")
        self.assertEqual(wifi_share.sanitize_filename("..."), "wifi")
        self.assertEqual(wifi_share.sanitize_filename("Rete italiana"), "Rete italiana")

    def test_default_filename_does_not_overwrite_existing_image(self):
        with tempfile.TemporaryDirectory() as directory:
            previous_directory = Path.cwd()
            try:
                os.chdir(directory)
                Path("Home.svg").touch()
                Path("Home (2).svg").touch()
                filename = wifi_share.default_image_filename("Home")
            finally:
                os.chdir(previous_directory)

        self.assertEqual(filename, "Home (3).svg")

    def test_long_ssid_is_bounded_for_common_filesystems(self):
        filename = wifi_share.sanitize_filename("a" * 300)

        self.assertEqual(len(filename), 180)


class WindowsBackendTests(unittest.TestCase):
    def test_saved_networks_support_english_output(self):
        output = """\
Profiles on interface Wi-Fi:
    All User Profile     : Home Wi-Fi
    All User Profile     : Cafe:5G
"""

        with patch.object(wifi_share, "execute", return_value=output):
            self.assertEqual(
                wifi_share.windows_saved_networks(),
                ["Home Wi-Fi", "Cafe:5G"],
            )

    def test_saved_networks_support_italian_output(self):
        output = """\
Profili sull'interfaccia Wi-Fi:
    Tutti i profili utente     : Rete di casa
"""

        with patch.object(wifi_share, "execute", return_value=output):
            self.assertEqual(
                wifi_share.windows_saved_networks(),
                ["Rete di casa"],
            )

    def test_current_network_extracts_ssid(self):
        output = """\
    Name                   : Wi-Fi
    SSID                   : Home:5G
    BSSID                  : 00:11:22:33:44:55
"""

        with patch.object(wifi_share, "execute", return_value=output):
            self.assertEqual(wifi_share.windows_current_wifi_name(), "Home:5G")

    def test_password_supports_english_and_italian_output(self):
        samples = (
            ("    Key Content            : secret:one\n", "secret:one"),
            ("    Contenuto chiave       : segreta:due\n", "segreta:due"),
        )

        for output, expected in samples:
            with self.subTest(output=output):
                with patch.object(wifi_share, "execute", return_value=output):
                    self.assertEqual(
                        wifi_share.windows_password("Home Wi-Fi"),
                        expected,
                    )

    def test_open_network_has_no_password_in_english_and_italian(self):
        samples = (
            "    Authentication         : Open\n",
            "    Autenticazione         : Aperta\n",
        )

        for output in samples:
            with self.subTest(output=output):
                with patch.object(wifi_share, "execute", return_value=output):
                    self.assertEqual(wifi_share.windows_password("Public"), "")

    def test_disconnected_interface_has_no_current_ssid(self):
        output = """\
    Name                   : Wi-Fi
    State                  : disconnected
"""

        with patch.object(wifi_share, "execute", return_value=output):
            with self.assertRaises(wifi_share.ProcessError):
                wifi_share.windows_current_wifi_name()

    def test_missing_supported_label_raises_process_error(self):
        with patch.object(wifi_share, "execute", return_value="No profiles\n"):
            with self.assertRaises(wifi_share.ProcessError):
                wifi_share.windows_saved_networks()


class MacBackendTests(unittest.TestCase):
    def test_wifi_device_is_selected_from_hardware_ports(self):
        output = """\
Hardware Port: Ethernet
Device: en1
Ethernet Address: 00:11:22:33:44:55

Hardware Port: Wi-Fi
Device: en0
Ethernet Address: 66:77:88:99:aa:bb
"""

        with patch.object(wifi_share, "execute", return_value=output):
            self.assertEqual(wifi_share.mac_wifi_device(), "en0")

    def test_saved_networks_skip_command_heading(self):
        output = """\
Preferred networks on en0:
    Home Wi-Fi
    Cafe:5G
"""

        with (
            patch.object(wifi_share, "mac_wifi_device", return_value="en0"),
            patch.object(wifi_share, "execute", return_value=output),
        ):
            self.assertEqual(
                wifi_share.mac_saved_networks(),
                ["Home Wi-Fi", "Cafe:5G"],
            )

    def test_current_network_uses_next_resolver_after_failure(self):
        with (
            patch.object(wifi_share, "mac_wifi_device", return_value="en0"),
            patch.object(
                wifi_share,
                "mac_current_wifi_name_networksetup",
                side_effect=wifi_share.ProcessError("redacted"),
            ) as networksetup,
            patch.object(
                wifi_share,
                "mac_current_wifi_name_ipconfig",
                return_value="Home Wi-Fi",
            ) as ipconfig,
            patch.object(wifi_share, "mac_current_wifi_name_system_profiler") as profiler,
            patch.object(wifi_share, "mac_current_wifi_name_corewlan") as corewlan,
        ):
            self.assertEqual(wifi_share.mac_current_wifi_name(), "Home Wi-Fi")

        networksetup.assert_called_once_with("en0")
        ipconfig.assert_called_once_with("en0")
        profiler.assert_not_called()
        corewlan.assert_not_called()

    def test_corewlan_is_the_last_resolver(self):
        failure = wifi_share.ProcessError("unavailable")
        with (
            patch.object(wifi_share, "mac_wifi_device", return_value="en0"),
            patch.object(
                wifi_share,
                "mac_current_wifi_name_networksetup",
                side_effect=failure,
            ),
            patch.object(
                wifi_share,
                "mac_current_wifi_name_ipconfig",
                side_effect=failure,
            ),
            patch.object(
                wifi_share,
                "mac_current_wifi_name_system_profiler",
                side_effect=failure,
            ),
            patch.object(
                wifi_share,
                "mac_current_wifi_name_corewlan",
                return_value="Home Wi-Fi",
            ) as corewlan,
        ):
            self.assertEqual(wifi_share.mac_current_wifi_name(), "Home Wi-Fi")

        corewlan.assert_called_once_with()

    def test_missing_ssid_explains_location_permission(self):
        failure = wifi_share.ProcessError("unavailable")
        with (
            patch.object(wifi_share, "mac_wifi_device", return_value="en0"),
            patch.object(
                wifi_share,
                "mac_current_wifi_name_networksetup",
                side_effect=failure,
            ),
            patch.object(
                wifi_share,
                "mac_current_wifi_name_ipconfig",
                side_effect=failure,
            ),
            patch.object(
                wifi_share,
                "mac_current_wifi_name_system_profiler",
                side_effect=failure,
            ),
            patch.object(
                wifi_share,
                "mac_current_wifi_name_corewlan",
                side_effect=failure,
            ),
        ):
            with self.assertRaisesRegex(
                wifi_share.ProcessError,
                "macOS may require Location Services permission",
            ):
                wifi_share.mac_current_wifi_name()

    def test_keychain_password_command_preserves_spaces(self):
        with patch.object(wifi_share, "execute", return_value="secret\n") as execute:
            self.assertEqual(wifi_share.mac_password("Home Wi-Fi"), "secret")

        execute.assert_called_once_with(
            [
                "security",
                "find-generic-password",
                "-D",
                "AirPort network password",
                "-a",
                "Home Wi-Fi",
                "-w",
            ]
        )


class LinuxBackendTests(unittest.TestCase):
    def test_connections_filter_wifi_and_unescape_names(self):
        output = """\
Home\\: primary:802-11-wireless
Wired connection:802-3-ethernet
Office\\\\guest:802-11-wireless
"""

        with patch.object(wifi_share, "execute", return_value=output):
            self.assertEqual(
                wifi_share.linux_wifi_connections(),
                ["Home: primary", r"Office\guest"],
            )

    def test_current_network_extracts_active_ssid(self):
        output = """\
no:Neighbour
yes:Home\\:5G
"""

        with patch.object(wifi_share, "execute", return_value=output):
            self.assertEqual(wifi_share.linux_current_wifi_name(), "Home:5G")

    def test_active_connection_is_read_directly_from_network_manager(self):
        output = "home-profile:802-11-wireless\n"

        with patch.object(wifi_share, "execute", return_value=output) as execute:
            self.assertEqual(
                wifi_share.linux_active_wifi_connection(),
                "home-profile",
            )

        execute.assert_called_once_with(
            [
                "nmcli",
                "-t",
                "-f",
                "NAME,TYPE",
                "connection",
                "show",
                "--active",
            ]
        )

    def test_multiple_active_wifi_connections_are_rejected(self):
        output = "first:802-11-wireless\nsecond:802-11-wireless\n"

        with patch.object(wifi_share, "execute", return_value=output):
            with self.assertRaisesRegex(
                wifi_share.ProcessError,
                "Multiple active Wi-Fi connections found",
            ):
                wifi_share.linux_active_wifi_connection()

    def test_saved_networks_keep_connection_mapping(self):
        with (
            patch.object(
                wifi_share,
                "linux_wifi_connections",
                return_value=["home-profile", "office-profile"],
            ),
            patch.object(
                wifi_share,
                "linux_wifi_name_for_connection",
                side_effect=["Home", "Office"],
            ) as wifi_name,
        ):
            self.assertEqual(
                wifi_share.linux_saved_networks(),
                (["Home", "Office"], ["home-profile", "office-profile"]),
            )

        self.assertEqual(
            wifi_name.call_args_list,
            [call("home-profile"), call("office-profile")],
        )

    def test_password_uses_show_secrets_for_connection_id(self):
        output = r"802-11-wireless-security.psk:secret\:with\\slashes" + "\n"

        with patch.object(wifi_share, "execute", return_value=output) as execute:
            self.assertEqual(
                wifi_share.linux_password("home-profile"),
                r"secret:with\slashes",
            )

        execute.assert_called_once_with(
            [
                "nmcli",
                "-t",
                "-f",
                "802-11-wireless-security.psk",
                "--show-secrets",
                "connection",
                "show",
                "id",
                "home-profile",
            ]
        )

    def test_current_wifi_uses_active_connection_without_ssid_search(self):
        with (
            patch.object(
                wifi_share,
                "linux_active_wifi_connection",
                return_value="active-profile",
            ),
            patch.object(
                wifi_share,
                "linux_wifi_name_for_connection",
                return_value="Home",
            ),
            patch.object(wifi_share, "linux_wifi_connections") as connections,
        ):
            self.assertEqual(
                wifi_share.get_current_wifi_name("Linux"),
                ("Home", "active-profile"),
            )

        connections.assert_not_called()

    def test_password_rejects_ambiguous_profiles_for_same_ssid(self):
        with (
            patch.object(
                wifi_share,
                "linux_wifi_connections",
                return_value=["first-profile", "second-profile"],
            ),
            patch.object(
                wifi_share,
                "linux_wifi_name_for_connection",
                side_effect=["Home", "Home"],
            ),
        ):
            with self.assertRaisesRegex(
                wifi_share.ProcessError,
                "Multiple saved Wi-Fi profiles match SSID: Home",
            ):
                wifi_share.get_password("Linux", "Home")

    def test_saved_network_picker_distinguishes_duplicate_ssids(self):
        with (
            patch.object(
                wifi_share,
                "get_saved_networks",
                return_value=(
                    ["Home", "Home"],
                    ["home-2g-profile", "home-5g-profile"],
                ),
            ),
            patch.object(
                wifi_share.questionary,
                "prompt",
                return_value={"network": 1},
            ) as prompt,
        ):
            self.assertEqual(
                wifi_share.choose_saved_wifi("Linux"),
                ("Home", "home-5g-profile"),
            )

        choices = prompt.call_args.args[0][0]["choices"]
        self.assertEqual(
            choices,
            [
                {"name": "Home (home-2g-profile)", "value": 0},
                {"name": "Home (home-5g-profile)", "value": 1},
            ],
        )


class MacCliTests(unittest.TestCase):
    def test_redacted_active_ssid_offers_saved_profiles_in_a_terminal(self):
        with (
            tempfile.TemporaryDirectory() as directory,
            patch.object(wifi_share, "verbose", False),
            patch.object(wifi_share.platform, "system", return_value="Darwin"),
            patch.object(wifi_share.sys.stdin, "isatty", return_value=True),
            patch.object(
                wifi_share,
                "get_current_wifi_name",
                side_effect=wifi_share.ProcessError("SSID redacted"),
            ),
            patch.object(
                wifi_share, "get_saved_networks", return_value=(["Synthetic network"], [])
            ),
            patch.object(wifi_share.questionary, "prompt", return_value={"network": 0}) as prompt,
            patch.object(wifi_share, "get_password", return_value="test-only-secret") as password,
            redirect_stderr(StringIO()) as stderr,
            redirect_stdout(StringIO()) as stdout,
        ):
            target = Path(directory) / "wifi.png"
            with patch.object(wifi_share.sys, "argv", ["wifi-share", "--image", str(target)]):
                wifi_share.main()
            self.assertTrue(target.is_file())

        self.assertEqual(prompt.call_args.args[0][0]["message"], "Choose a saved Wi-Fi network:")
        password.assert_called_once_with("Darwin", "Synthetic network", "")
        self.assertIn("macOS did not provide the name", stderr.getvalue())
        self.assertIn("from Keychain to make the QR code", stderr.getvalue())
        self.assertIn("choose Allow once", stderr.getvalue())
        self.assertNotIn("test-only-secret", stdout.getvalue() + stderr.getvalue())

    def test_explicit_password_skips_keychain_message_and_lookup(self):
        with (
            tempfile.TemporaryDirectory() as directory,
            patch.object(wifi_share, "verbose", False),
            patch.object(wifi_share.platform, "system", return_value="Darwin"),
            patch.object(wifi_share.sys.stdin, "isatty", return_value=True),
            patch.object(wifi_share, "get_password") as password,
            redirect_stderr(StringIO()) as stderr,
            redirect_stdout(StringIO()),
        ):
            target = Path(directory) / "wifi.svg"
            args = ["wifi-share", "--ssid", "Synthetic open network", "--password", "", "--image"]
            with patch.object(wifi_share.sys, "argv", [*args, str(target)]):
                wifi_share.main()
            self.assertTrue(target.is_file())

        password.assert_not_called()
        self.assertNotIn("Keychain", stderr.getvalue())

    def test_redacted_active_ssid_does_not_prompt_without_a_terminal(self):
        with (
            patch.object(wifi_share, "verbose", False),
            patch.object(wifi_share.platform, "system", return_value="Darwin"),
            patch.object(wifi_share.sys, "argv", ["wifi-share"]),
            patch.object(wifi_share.sys.stdin, "isatty", return_value=False),
            patch.object(
                wifi_share, "get_current_wifi_name", side_effect=wifi_share.ProcessError()
            ),
            patch.object(wifi_share, "choose_saved_wifi") as choose,
            patch.object(wifi_share, "get_password") as password,
            redirect_stderr(StringIO()) as stderr,
        ):
            with self.assertRaises(SystemExit) as failure:
                wifi_share.main()

        self.assertEqual(failure.exception.code, 1)
        self.assertIn("--ssid", stderr.getvalue())
        choose.assert_not_called()
        password.assert_not_called()

    def test_explicit_profile_reports_keychain_failure_without_disclosing_details(self):
        with (
            patch.object(wifi_share, "verbose", False),
            patch.object(wifi_share.platform, "system", return_value="Darwin"),
            patch.object(wifi_share.sys, "argv", ["wifi-share", "--ssid", "Synthetic network"]),
            patch.object(
                wifi_share,
                "get_password",
                side_effect=wifi_share.ProcessError("private diagnostic"),
            ) as password,
            redirect_stdout(StringIO()) as stdout,
            redirect_stderr(StringIO()) as stderr,
        ):
            with self.assertRaises(SystemExit) as failure:
                wifi_share.main()

        self.assertEqual(failure.exception.code, 1)
        password.assert_called_once_with("Darwin", "Synthetic network", "")
        self.assertIn("Keychain", stderr.getvalue())
        self.assertNotIn("private diagnostic", stdout.getvalue() + stderr.getvalue())


class BackendDispatchTests(unittest.TestCase):
    def test_saved_network_dispatches_to_each_supported_backend(self):
        with (
            patch.object(wifi_share, "windows_saved_networks", return_value=["Windows"]),
            patch.object(wifi_share, "mac_saved_networks", return_value=["macOS"]),
            patch.object(
                wifi_share,
                "linux_saved_networks",
                return_value=(["Linux"], ["linux-profile"]),
            ),
        ):
            self.assertEqual(
                wifi_share.get_saved_networks("Windows"),
                (["Windows"], []),
            )
            self.assertEqual(
                wifi_share.get_saved_networks("Darwin"),
                (["macOS"], []),
            )
            self.assertEqual(
                wifi_share.get_saved_networks("Linux"),
                (["Linux"], ["linux-profile"]),
            )

    def test_unknown_system_is_not_treated_as_linux(self):
        operations = (
            lambda: wifi_share.get_saved_networks("FreeBSD"),
            lambda: wifi_share.get_current_wifi_name("FreeBSD"),
            lambda: wifi_share.get_password("FreeBSD", "Home"),
        )

        for operation in operations:
            with self.subTest(operation=operation):
                with self.assertRaisesRegex(
                    wifi_share.ProcessError,
                    "Unsupported operating system: FreeBSD",
                ):
                    operation()


if __name__ == "__main__":
    unittest.main()
