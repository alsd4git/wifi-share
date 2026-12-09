# Releasing Wi-Fi Share

1. Check the CI matrix and test a release candidate on macOS, Windows, and Linux
   with NetworkManager. On each system, use a test network you control:
   - On a secured test network, run `wifi-share --image secured.png` without
     passing a password. Scan the result on a second device and confirm that it
     joins the network. On macOS, approve a Keychain prompt only for the test
     network if prompted.
   - Run `wifi-share --list --image picked.svg`, select that saved test
     profile, and verify the resulting QR code.
   - Repeat with an open test network. Check detection and QR generation without
     supplying a password. An explicit `--password ""` tests rendering but
     does not count as a successful native credential lookup.
   - Do not share generated QR codes, SSIDs, saved profile listings, or passwords.
2. Date the release in [CHANGELOG.md](CHANGELOG.md) and check that its version
   matches `pyproject.toml`. Merge the release preparation into `master`.
3. Configure the [PyPI pending Trusted Publisher](https://docs.pypi.org/trusted-publishers/creating-a-project-through-oidc/)
   for project `wifi-share`, GitHub owner `alsd4git`, repository `wifi-share`,
   workflow `release.yml`, and environment `pypi`. On GitHub, allow the
   intended release tag in that environment. Do not allow arbitrary branches.
4. Once the release has been approved, create and push the matching annotated
   tag from the reviewed commit on `master`. The tag workflow verifies the
   version and ancestry, builds and tests the distributions, creates the GitHub
   Release, and uploads the same artifacts to PyPI using OIDC.
5. Confirm the GitHub Release and PyPI links, compare artifact digests, and run
   `uvx --isolated --from wifi-share==0.1.0 wifi-share --help` for the first
   release. Only then change the README to recommend installation from PyPI.
