# File locations (full-file replacements)

Every file under `files/` is a COMPLETE file. Copy it to the same relative path in your `jp-usd` checkout (repo root = the folder containing `README.md`), overwriting any existing file. Create folders that do not exist.

| Action | Path in repo |
|---|---|
| REPLACE | `.github/workflows/release.yml` |
| REPLACE | `.github/workflows/windows-wdk.yml` |
| REPLACE | `README.md` |
| NEW | `docs/ATTESTATION_AND_VALIDATION.md` |
| NEW | `docs/BLOCK_RAID.md` |
| REPLACE | `docs/IMPLEMENTATION_STATUS.md` |
| REPLACE | `docs/PRODUCTION_RELEASE_GATES.md` |
| REPLACE | `docs/release-evidence/README.md` |
| REPLACE | `driver/RELEASE_BLOCKERS.md` |
| NEW | `tests/blockraid_tests.c` |
| REPLACE | `tests/run_native_tests.sh` |
| NEW | `windows/Build-AttestationPackage.ps1` |
| REPLACE | `windows/Build-Wdk.ps1` |
| NEW | `windows/JPUSD.BlockRaid/JPUSD.BlockRaid.c` |
| NEW | `windows/JPUSD.BlockRaid/JPUSD.BlockRaid.h` |
| NEW | `windows/JPUSD.Storport/JPUSD.Storport.inf` |
| REPLACE | `windows/JPUSD.Storport/JPUSD.Storport.vcxproj` |
| REPLACE | `windows/Test-WdkEnvironment.ps1` |
| NEW | `windows/Verify-AttestedDriverPackage.ps1` |
| NEW | `windows/validation/Collect-ValidationEvidence.ps1` |
| NEW | `windows/validation/Enable-DriverVerifier.ps1` |
| NEW | `windows/validation/Invoke-LabSmokeTest.ps1` |

## Pushing and merging (I could not do this: the sandbox has no GitHub credentials)

Option A, from the zip files:
```
cd jp-usd
git checkout -b claude/block-raid-attestation-pipeline
# copy files/ contents over the repo, then:
git add -A && git commit -m "Add block RAID core, production Storport flavor, attestation tooling"
git push -u origin claude/block-raid-attestation-pipeline
```
Option B, from the patch: `git checkout -b claude/block-raid-attestation-pipeline && git am jp-usd-block-raid.patch`
Option C, from the bundle: `git fetch /path/to/jp-usd-block-raid.bundle claude/block-raid-attestation-pipeline:claude/block-raid-attestation-pipeline`

Then open a PR into `main`, wait for the `storage-engine-tests`, `Windows WDK driver build` and CodeQL runs to pass, and merge.

Do not touch any `.env` file; none is part of this change.
