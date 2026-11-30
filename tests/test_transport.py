import os
from pathlib import Path
import subprocess
import tempfile
import unittest

PLUGIN = Path(__file__).resolve().parents[1] / "check_snmp_synology"


class SynologyTransportTests(unittest.TestCase):
    def run_check(self, version, failure="", protocols=()):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            cfg = root / "client"
            cfg.mkdir(mode=0o700)
            conf = cfg / "snmp.conf"
            conf.write_text('defSecurityName demo-user\ndefAuthPassphrase "demo-auth"\ndefPrivPassphrase "demo-priv"\n')
            conf.chmod(0o600)
            mock = r"""#!/usr/bin/env bash
if [[ $SCENARIO == transport ]]; then
    echo 'private diagnostic demo-auth demo-priv' >&2
    exit 1
fi
if [[ $VERSION == 3 ]]; then
    [[ " $* " == *" -v 3 -l authPriv -a $AUTH -x $PRIV "* ]] || exit 8
    [[ " $* " != *demo-* && "$SNMPCONFPATH" == "$CONFIG" ]] || exit 8
    grep -Fxq 'defAuthPassphrase "demo-auth"' "$SNMPCONFPATH/snmp.conf" || exit 8
    grep -Fxq 'defPrivPassphrase "demo-priv"' "$SNMPCONFPATH/snmp.conf" || exit 8
else
    [[ " $* " == *" -v 2c -c demo-community "* ]] || exit 8
fi
if [[ $0 == *snmpwalk ]]; then exit 0; fi
while [[ $1 != example.invalid ]]; do shift; done
shift
i=0
for oid in "$@"; do
    ((++i))
    case $i in
        1) value='"Demo NAS"' ;;
        2) value='"Demo serial"' ;;
        3) value='"Demo firmware"' ;;
        5) value=35 ;;
        9) value=2 ;;
        *) value=1 ;;
    esac
    if [[ $i == 5 && $SCENARIO == missing ]]; then value='No Such Instance currently exists at this OID'; fi
    if [[ $i == 5 && $SCENARIO == malformed ]]; then value=invalid; fi
    printf '.%s = %s\n' "$oid" "$value"
done
"""
            for name in ("snmpget", "snmpwalk"):
                cmd = root / name
                cmd.write_text(mock)
                cmd.chmod(0o700)
            auth = ["-3", str(cfg)] if version == "3" else ["-2", "demo-community"]
            return subprocess.run(
                [str(PLUGIN), "-h", "example.invalid", *auth, *protocols],
                env={**os.environ, "PATH": f"{root}:{os.defpath}", "SCENARIO": failure,
                     "VERSION": version, "CONFIG": str(cfg),
                     "AUTH": protocols[1] if protocols else "SHA",
                     "PRIV": protocols[3] if protocols else "AES"},
                capture_output=True, text=True, timeout=10,
            )

    def test_success_output_is_equal_for_v2c_and_authpriv(self):
        results = [self.run_check(version) for version in ("2", "3")]
        self.assertEqual([r.returncode for r in results], [0, 0])
        self.assertEqual(results[0].stdout, results[1].stdout)
        self.assertTrue(results[1].stdout.startswith("OK - Synology"))

    def test_protocol_overrides_are_forwarded(self):
        result = self.run_check("3", protocols=("-a", "SHA-256", "-x", "AES-256"))
        self.assertEqual(result.returncode, 0, result.stdout)

    def test_failures_do_not_leak_command_diagnostics(self):
        for scenario in ("transport", "missing", "malformed"):
            with self.subTest(scenario=scenario):
                result = self.run_check("3", failure=scenario)
                self.assertEqual(result.returncode, 2)
                self.assertEqual(result.stderr, "")
                self.assertNotIn("demo-auth", result.stdout)
                self.assertNotIn("demo-priv", result.stdout)


if __name__ == "__main__":
    unittest.main()
