# Signing, attestation and validation runbook

Nothing in this repository grants or simulates Microsoft approval, a hardware pass or a signature.
This runbook is what the people holding the certificate, the Partner Center account and the test
hardware execute. Scripts only gather evidence or refuse to proceed.

## Package flavors

| | Lab | Production |
|---|---|---|
| Build | `Build-Wdk.ps1` (default) | `Build-Wdk.ps1 -PackageFlavor Production` |
| Files | `JPUSD.Storport.Lab.{sys,inf,cat}` | `JPUSD.Storport.{sys,inf,cat}` |
| Hardware ID | `Root\JPUSDStorportLab` | `Root\JPUSDVirtualAdapter` |
| Lab data plane | opt-in at build time | forced off by the project |

A production package is inert (v2 ATTACH refused) until a validated production data plane replaces
the lab gate. Shipping it earlier would install an adapter that never exposes a disk.

## Steps and owners

1. **Build** (CI `windows-wdk.yml`): produces the unsigned production artifact
   `jpusd-wdk-production-unsigned-<sha>` after ApiValidator, DPVerifier and InfVerif.
2. **Static analysis**: CodeQL (`codeql-driver.yml`). Static Driver Verifier is retired from the pinned
   WDK; triage every alert before approval.
3. **Dynamic validation on a sacrificial VM or machine** (`windows/validation/`):
   `Enable-DriverVerifier.ps1 -ConfirmSacrificialMachine` → reboot → `Invoke-LabSmokeTest.ps1` →
   `Collect-ValidationEvidence.ps1`. Select Storport-specific verifier options in Driver Verifier
   Manager per Microsoft documentation. Triage every crash dump.
4. **HLK**: HLK controller + client(s), the storage-adapter and disk-device playlists for the target
   Windows builds; power-state, surprise-removal, flush/FUA, queue-depth and stress tests; archive the
   `.hlkx` result package. Physical-hardware matrix per `DRIVER_VERIFIER_HLK_POWERLOSS_PLAN.md`.
5. **Attestation CAB**: `Build-AttestationPackage.ps1 -PackageDirectory <dir> -EvCertThumbprint ...`
   (EV code-signing certificate, usually on a token). Submit in Partner Center
   (Hardware → Drivers → New submission). For WHQL/HLK-signed distribution submit the `.hlkx` instead.
6. **Returned package**: place Microsoft's `JPUSD.Storport.{sys,inf,cat}` in
   `windows/JPUSD.Storport/attested/`. Do not re-sign them.
7. **Approval record**: the independent release authority creates
   `docs/release-evidence/PRODUCTION_APPROVED.md` including `APPROVED=YES` and
   `DRIVER_SYS_SHA256=`, `DRIVER_INF_SHA256=`, `DRIVER_CAT_SHA256=` lines (see that folder's README).
8. **Release**: `release.yml` verifies publisher secrets, the evidence marker, the attested package
   (Microsoft signer and hashes equal to the evidence) and signs only the user-mode executables.

## Honest status

Steps 3–8 have not been performed. Steps 1–2 depend on CI results for the current head.
