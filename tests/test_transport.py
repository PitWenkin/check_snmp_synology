import os
from pathlib import Path
import subprocess
import tempfile
import unittest

PLUGIN = Path(__file__).resolve().parents[1] / "check_snmp_synology"


class SynologyTransportTests(unittest.TestCase):
    def run_check(self, version, failure="", protocols=(), extra=()):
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
disk=1.3.6.1.4.1.6574.2.1.1
raid=1.3.6.1.4.1.6574.3.1.1
storage=1.3.6.1.2.1.25.2.3.1
disk_index=0
raid_index=0
if [[ $VERSION == 3 ]]; then disk_index=2; raid_index=4; fi
if [[ $0 == *snmpwalk ]]; then
    case "${@: -1}" in
        "$disk.2")
            case $SCENARIO in
                empty-disk) exit 0 ;;
                denied-disk) echo " .$disk.2 = No Such Object available"; exit 0 ;;
            esac
            printf '.%s.2.%s = "Demo disk"\n' "$disk" "$disk_index" ;;
        "$raid.2")
            case $SCENARIO in
                empty-raid) exit 0 ;;
                denied-raid) printf '.%s.2.%s = No Such Instance\n' "$raid" "$raid_index"; exit 0 ;;
            esac
            printf '.%s.2.%s = "Volume 1"\n' "$raid" "$raid_index"
            if [[ $SCENARIO == overlap-* ]]; then printf '%s.2.40 = "Volume 2"\n' "$raid"; fi ;;
        "$storage")
            if [[ $SCENARIO == overlap-* ]]; then
                printf '.%s.3.4 = "/volume1"\n%s.3.40 = "/volume2"\n' "$storage" "$storage"
                printf '.%s.5.4 = 1000\n%s.5.40 = 2000\n.%s.6.40 = 1500\n' "$storage" "$storage" "$storage"
                if [[ $SCENARIO != overlap-missing ]]; then printf '%s.6.4 = 250\n' "$storage"; fi
                if [[ $SCENARIO == overlap-duplicate ]]; then printf '.%s.6.4 = 400\n' "$storage"; fi
                exit 0
            fi
            printf '.%s.3.40 = "/volume1"\n.%s.4.40 = 4096\n' "$storage" "$storage"
            printf '.%s.5.40 = 1000\n.%s.6.40 = 500\n' "$storage" "$storage" ;;
    esac
    exit 0
fi
while [[ $1 != example.invalid ]]; do shift; done
shift
i=0
for oid in "$@"; do
    ((++i))
    case $oid in
        1.3.6.1.4.1.6574.1.5.4.0) value=2 ;;
        "$disk.2.$disk_index") value='"Demo disk"' ;;
        "$disk.3.$disk_index") value='"Demo drive"' ;;
        "$disk.5.$disk_index") value=1; [[ $SCENARIO != disk-fault ]] || value=5 ;;
        "$disk.6.$disk_index") value=34 ;;
        "$raid.2.$raid_index") value='"Volume 1"' ;;
        "$raid.3.$raid_index")
            value=1
            [[ $SCENARIO != raid-fault ]] || value=11
            if [[ $SCENARIO == overlap-raid-duplicate ]]; then printf '%s = 1\n' "$oid"; fi ;;
        "$raid.2.40") value='"Volume 2"' ;;
        "$raid.3.40") value=1 ;;
        "$storage.3.53") value='"/usb1"' ;;
        "$storage.5.53")
            case $SCENARIO in
                usb-zero) value=0 ;;
                usb-malformed) value=invalid ;;
                usb-missing) continue ;;
                *) value=100 ;;
            esac ;;
        "$storage.6.53") value=30; [[ $SCENARIO != usb-usage ]] || value=invalid ;;
        *) value="" ;;
    esac
    if [[ -n $value ]]; then printf '.%s = %s\n' "$oid" "$value"; continue; fi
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
            bc = root / "bc"
            bc.write_text("#!/usr/bin/env bash\nread -r left operator right\n"
                          "if (( left >= right )); then echo 1; else echo 0; fi\n")
            bc.chmod(0o700)
            auth = ["-3", str(cfg)] if version == "3" else ["-2", "demo-community"]
            return subprocess.run(
                [str(PLUGIN), "-h", "example.invalid", *auth, *protocols, *extra],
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

    def test_hardware_rows_and_fault_status(self):
        healthy = self.run_check("3", extra=("-v",))
        self.assertEqual(healthy.returncode, 0, healthy.stdout)
        for value in ("Demo disk", "Volume 1", "50% used"):
            self.assertIn(value, healthy.stdout)
        for failure, label in (("disk-fault", "Crashed"), ("raid-fault", "Degrade")):
            with self.subTest(failure=failure):
                result = self.run_check("3", failure=failure)
                self.assertEqual(result.returncode, 2)
                self.assertIn(label, result.stdout)

    def test_successful_walk_without_rows_is_not_healthy(self):
        for table in ("disk", "raid"):
            for problem in ("empty", "denied"):
                with self.subTest(table=table, problem=problem):
                    result = self.run_check("3", failure=f"{problem}-{table}")
                    self.assertEqual(result.returncode, 2)
                    self.assertIn(f"no usable synology {table} table", result.stdout.lower())
        self.assertEqual(self.run_check("2", failure="empty-disk").returncode, 0)

    def test_usb_arithmetic_requires_valid_values(self):
        for version in ("2", "3"):
            healthy = self.run_check(version, extra=("-b", "1"))
            self.assertEqual(healthy.returncode, 0, healthy.stdout)
            self.assertIn("30/100", healthy.stdout)
            for failure in ("usb-zero", "usb-malformed", "usb-missing", "usb-usage"):
                with self.subTest(version=version, failure=failure):
                    result = self.run_check(version, failure=failure, extra=("-b", "1"))
                    self.assertEqual(result.returncode, 2)
                    self.assertIn("Invalid USB storage size or usage", result.stdout)
                    self.assertEqual(result.stderr, "")

    def test_overlapping_indices_resolve_the_exact_raid_and_storage_rows(self):
        result = self.run_check("3", failure="overlap-healthy", extra=("-v",))
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertIn('"Volume 1" status:Normal 25% used', result.stdout)
        self.assertIn('"Volume 2" status:Normal 75% used', result.stdout)

    def test_required_rows_reject_missing_or_duplicate_exact_oids(self):
        for scenario in ("overlap-missing", "overlap-duplicate", "overlap-raid-duplicate"):
            with self.subTest(scenario=scenario):
                result = self.run_check("3", failure=scenario)
                self.assertEqual(result.returncode, 2, result.stdout)
                self.assertIn("CRITICAL - Problem with SNMP request", result.stdout)
                self.assertEqual(result.stderr, "")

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
